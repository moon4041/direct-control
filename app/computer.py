"""Инструменты управления компьютером для ИИ-чата.

Модель не умеет вызывать функции напрямую (у LM Studio-модели может не быть
tool-шаблонов), поэтому договорённость простая: модель пишет в ответе строки вида

    <tool>{"tool": "open_app", "args": {"name": "notepad"}}</tool>

а сервер (main.py) вылавливает их, выполняет и возвращает результаты модели.

Безопасность:
- файловые инструменты не выходят за пределы домашней папки пользователя;
- run_command блокирует самые опасные паттерны (форматирование диска, удаление
  корня диска и т.п.), но всё остальное разрешено;
- у каждого инструмента есть лимиты на ввод/вывод;
- код инструмента не принимает URL-адреса наружу, кроме download_file/open_url.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
SCREENSHOT_DIR = Path(__file__).resolve().parent / "static" / "screens"

MAX_FILE_READ_BYTES = 2 * 1024 * 1024      # читаем не больше 2 МБ
MAX_CHARS_OUT = 8000                        # сколько текста отдаём модели
MAX_CONTENT_IN = 1024 * 1024                # записываем не больше 1 МБ
DOWNLOAD_TIMEOUT = 300                      # секунд на скачивание
MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024      # 500 МБ потолок
COMMAND_TIMEOUT = 60                        # секунд на команду


# ---------------------------------------------------------------- утилиты

def _resolve_under_home(raw: str) -> Path:
    """Путь -> абсолютный Path внутри домашней папки. Иначе — ошибка."""
    if not raw or not isinstance(raw, str):
        raise ValueError("нужен путь к файлу или папке")
    p = Path(raw.strip()).expanduser()
    if not p.is_absolute():
        p = HOME / p
    p = Path(os.path.normpath(str(p)))
    home = Path(os.path.normpath(str(HOME)))
    try:
        p.relative_to(home)
    except ValueError:
        raise ValueError(f"путь вне домашней папки: {p}")
    return p


def _clip(text: str, limit: int = MAX_CHARS_OUT) -> str:
    text = text.strip()
    if len(text) > limit:
        return text[:limit] + f"\n… (обрезано, всего {len(text)} символов)"
    return text


# ---------------------------------------------------------------- приложения

# Псевдонимы (включая русские) -> то, что можно запустить / имя процесса.
APP_ALIASES = {
    "notepad": "notepad.exe", "блокнот": "notepad.exe",
    "calculator": "calc.exe", "калькулятор": "calc.exe",
    "paint": "mspaint.exe", "пейнт": "mspaint.exe",
    "cmd": "cmd.exe", "командная строка": "cmd.exe", "терминал": "cmd.exe",
    "powershell": "powershell.exe",
    "explorer": "explorer.exe", "проводник": "explorer.exe",
    "task manager": "taskmgr.exe", "диспетчер задач": "taskmgr.exe",
    "edge": "msedge.exe", "бразуер": "msedge.exe", "браузер": "msedge.exe",
    "chrome": "chrome.exe", "хром": "chrome.exe",
    "word": "winword.exe", "ворд": "winword.exe",
    "excel": "excel.exe", "эксель": "excel.exe",
    "powerpoint": "powerpoint.exe", "презентация": "powerpoint.exe", "преза": "powerpoint.exe",
    "telegram": "telegram.exe", "телега": "telegram.exe", "телеграм": "telegram.exe",
    "vscode": "code.exe", "код": "code.exe",
    "spotify": "spotify.exe", "спотифай": "spotify.exe",
    "discord": "discord.exe", "дискорд": "discord.exe",
    "steam": "steam.exe", "стим": "steam.exe",
    "settings": "ms-settings:", "параметры": "ms-settings:",
}

# Процессы, которые трогать нельзя (иначе система ляжет).
PROTECTED_PROCESSES = {
    "system", "idle", "registry", "csrss", "smss", "wininit", "winlogon",
    "services", "lsass", "dwm", "fontdrvhost", "searchhost", "searchindexer",
    "runtimebroker", "textinputhost", "svchost", "conhost", "sihost",
    "logonui", "secureSystem", "memory compression", "localsecurityauthority",
}


def _resolve_app(name: str) -> str:
    key = re.sub(r"\s+", " ", str(name).strip().lower())
    if not key:
        raise ValueError("укажи название приложения")
    if key in APP_ALIASES:
        return APP_ALIASES[key]
    # чистим .exe и пробруем найти в PATH
    candidate = key if key.endswith(".exe") else key + ".exe"
    if shutil.which(candidate) or shutil.which(key):
        return candidate
    raise ValueError(f"не нашёл приложение «{name}». Попробуй другое название.")


def _run_detached(target: str) -> None:
    """Запускает программу, не дожидаясь завершения."""
    if target.startswith("ms-settings:"):
        subprocess.Popen(["cmd.exe", "/c", "start", "", target])
        return
    try:
        subprocess.Popen([target])
    except OSError:
        # не нашлось напрямую — пробуем через cmd start (учтёт PATH/регистрацию)
        proc = subprocess.Popen(["cmd.exe", "/c", "start", "", "", target])
        time.sleep(0.5)
        if proc.poll() not in (None, 0):
            raise ValueError(f"не удалось запустить «{target}»")


def tool_open_app(name: str) -> str:
    target = _resolve_app(name)
    _run_detached(target)
    return f"ok: приложение «{name}» ({target}) запускается"


def tool_close_app(name: str) -> str:
    key = re.sub(r"\s+", " ", str(name).strip().lower())
    if not key:
        raise ValueError("укажи название приложения")
    proc_name = APP_ALIASES.get(key, key)
    proc_name = proc_name.removesuffix(".exe")
    if proc_name.lower() in PROTECTED_PROCESSES:
        raise ValueError(f"«{proc_name}» — системный процесс, его не трогаем")
    if not re.fullmatch(r"[\w .()-]+", proc_name):
        raise ValueError("странное имя процесса")
    ps = (
        f"$p = Get-Process -Name '{proc_name}' -ErrorAction SilentlyContinue; "
        f"if ($p) {{ $p | Stop-Process -Force -ErrorAction SilentlyContinue; "
        f"'ok: закрыто процессов: ' + ($p | Measure-Object).Count }} "
        f"else {{ 'not_found' }}"
    )
    out = _powershell(ps)
    if out == "not_found":
        raise ValueError(f"процесс «{proc_name}» не запущен")
    return f"ok: {out}"


def tool_open_url(url: str) -> str:
    url = str(url).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("нужен полный http/https-адрес")
    os.startfile(url)  # noqa: S606 — откроется браузером по умолчанию
    return f"ok: открываю {url}"


# ---------------------------------------------------------------- скриншоты

def tool_screenshot(**_: object) -> str:
    from PIL import ImageGrab

    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    fname = time.strftime("screen_%Y%m%d_%H%M%S.png")
    path = SCREENSHOT_DIR / fname
    img = ImageGrab.grab(all_screens=True)
    img.save(path, "PNG")
    url = f"/static/screens/{fname}"
    return f"ok: скриншот сохранён. Для пользователя: {url} (файл: {path})"


# ---------------------------------------------------------------- файлы

def tool_list_files(path: str = ".") -> str:
    p = _resolve_under_home(path or ".")
    if not p.exists():
        raise ValueError(f"папка не найдена: {p}")
    if not p.is_dir():
        raise ValueError("это не папка")
    lines: list[str] = []
    entries = sorted(p.iterdir(), key=lambda e: (e.is_file(), e.name.lower()))
    for e in entries[:200]:
        try:
            size = f"{e.stat().st_size // 1024} КБ" if e.is_file() else ""
        except OSError:
            size = ""
        lines.append(("[Папка] " if e.is_dir() else "[Файл] ") + e.name + (f" ({size})" if size else ""))
    if len(entries) > 200:
        lines.append(f"… и ещё {len(entries) - 200}")
    return "\n".join(lines) if lines else "(папка пуста)"


def tool_read_file(path: str) -> str:
    p = _resolve_under_home(path)
    if not p.is_file():
        raise ValueError(f"файл не найден: {p}")
    if p.stat().st_size > MAX_FILE_READ_BYTES:
        raise ValueError("файл больше 2 МБ — слишком большой")
    data = p.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1251", errors="replace")
    return _clip(text, 20000)


def tool_write_file(path: str, content: str) -> str:
    p = _resolve_under_home(path)
    if not isinstance(content, str):
        content = str(content)
    if len(content.encode("utf-8")) > MAX_CONTENT_IN:
        raise ValueError("контент больше 1 МБ")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"ok: записано {len(content)} символов в {p}"


def tool_download_file(url: str, filename: str = "") -> str:
    import httpx

    url = str(url).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("нужен http/https-адрес")
    if not filename:
        filename = os.path.basename(parsed.path) or "downloaded_file"
    filename = re.sub(r'[\\/:*?"<>|]', "_", filename)[:120]
    dest_dir = HOME / "Downloads"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / filename
    with httpx.Client(timeout=DOWNLOAD_TIMEOUT, follow_redirects=True) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise ValueError(f"сервер ответил {resp.status_code}")
            total = 0
            with open(dest, "wb") as f:
                for chunk in resp.iter_bytes(65536):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        f.close()
                        dest.unlink(missing_ok=True)
                        raise ValueError("файл больше 500 МБ")
                    f.write(chunk)
    return f"ok: скачано {total // 1024} КБ -> {dest}"


# ---------------------------------------------------------------- документы

def tool_create_document(kind: str, filename: str, title: str = "",
                         items: list | None = None) -> str:
    kind = str(kind).strip().lower()
    if kind not in ("docx", "pptx", "xlsx"):
        raise ValueError("kind должен быть docx, pptx или xlsx")
    if not filename:
        ext = {"docx": "docx", "pptx": "pptx", "xlsx": "xlsx"}[kind]
        filename = time.strftime(f"Документ_%Y%m%d_%H%M%S.{ext}")
    filename = re.sub(r'[\\/:*?"<>|]', "_", str(filename))[:150]
    if not filename.lower().endswith("." + kind):
        filename += "." + kind
    items = [str(i) for i in (items or []) if str(i).strip()][:50]
    title = str(title or "").strip()
    dest = _resolve_under_home(filename)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if kind == "docx":
        import docx
        doc = docx.Document()
        if title:
            doc.add_heading(title, 0)
        for item in items:
            doc.add_paragraph(item)
        if not items and not title:
            doc.add_paragraph("")
        doc.save(dest)

    elif kind == "pptx":
        from pptx import Presentation
        from pptx.util import Inches, Pt
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        slide.shapes.title.text = title or "Презентация"
        if slide.placeholders and len(slide.placeholders) > 1:
            slide.placeholders[1].text = "Сделано через ИИ-чат"
        for item in items:
            s = prs.slides.add_slide(prs.slide_layouts[1])
            s.shapes.title.text = item[:100]
            body = s.placeholders[1].text_frame
            body.text = "Пункт раскрытия"
            for run in body.paragraphs[0].runs:
                run.font.size = Pt(20)
        prs.save(dest)

    else:  # xlsx
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = (title[:28] or "Лист1")
        if title:
            ws.append([title])
            ws.append([])
        if items:
            ws.append(items)
            for row in ws.iter_rows(min_row=1):
                for cell in row:
                    cell.font = cell.font.copy(bold=(cell.row <= (1 if not title else 3)))
        wb.save(dest)

    return f"ok: создан {kind} -> {dest}"


# ---------------------------------------------------------------- команды

_DANGEROUS_PATTERNS = [
    (re.compile(r"\bformat(-volume|-partition)?\b", re.I), "форматирование диска"),
    (re.compile(r"remove-item[^|;&\n]*['\"]?[a-z]:\\(?:\*|['\"]?\s*$)", re.I), "удаление корня диска"),
    (re.compile(r"\bdel(?:ete)?\s+['\"]?[a-z]:\\(?:\s|$)", re.I), "удаление корня диска (del)"),
    (re.compile(r"\brd\b[^|;&\n]*['\"]?[a-z]:\\(?:\s|$)", re.I), "удаление корня диска (rd)"),
]


# Реестр активных PowerShell-процессов: нужен, чтобы кнопка «Остановить все
# процессы» могла убить запущенную команду, а не только отменить генерацию.
_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS: set = set()


def _powershell(command: str, timeout: int = COMMAND_TIMEOUT) -> str:
    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace",
    )
    with _PROCS_LOCK:
        _ACTIVE_PROCS.add(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise
    finally:
        with _PROCS_LOCK:
            _ACTIVE_PROCS.discard(proc)
    out = (out or "") + (("\n" + err) if err else "")
    return _clip(out.strip() or "(пусто)")


def stop_all_processes() -> int:
    """Убивает все запущенные команды PowerShell. Возвращает число остановленных.

    ВНИМАНИЕ: приложения, открытые через open_app (_run_detached), не трогаем —
    они живут самостоятельно и не являются «процессом бота».
    """
    with _PROCS_LOCK:
        procs = list(_ACTIVE_PROCS)
    killed = 0
    for p in procs:
        if p.poll() is None:
            try:
                p.kill()
                killed += 1
            except OSError:
                pass
    return killed


def tool_run_command(command: str) -> str:
    command = str(command).strip()
    if not command:
        raise ValueError("пустая команда")
    if len(command) > 4000:
        raise ValueError("команда слишком длинная")
    for pattern, why in _DANGEROUS_PATTERNS:
        if pattern.search(command):
            raise ValueError(f"заблокировано: {why}. Убери это из команды.")
    return _powershell(command)


def tool_system_info(**_: object) -> str:
    total, used, free = shutil.disk_usage(HOME)
    return (
        f"ОС: {platform.system()} {platform.release()}; "
        f"CPU ядер: {os.cpu_count()}; "
        f"диск C: свободно {free // (1024**3)} ГБ из {total // (1024**3)} ГБ; "
        f"пользователь: {HOME.name}"
    )


# ---------------------------------------------------------------- реестр

TOOLS = {
    "open_app": {"fn": tool_open_app, "str_args": ("name",)},
    "close_app": {"fn": tool_close_app, "str_args": ("name",)},
    "open_url": {"fn": tool_open_url, "str_args": ("url",)},
    "screenshot": {"fn": tool_screenshot},
    "list_files": {"fn": tool_list_files, "str_args": ("path",)},
    "read_file": {"fn": tool_read_file, "str_args": ("path",)},
    "write_file": {"fn": tool_write_file, "str_args": ("path", "content")},
    "create_document": {"fn": tool_create_document, "str_args": ("kind", "filename", "title")},
    "download_file": {"fn": tool_download_file, "str_args": ("url", "filename")},
    "run_command": {"fn": tool_run_command, "str_args": ("command",)},
    "system_info": {"fn": tool_system_info},
}


def run_tool(name: str, args: dict) -> str:
    """Выполняет инструмент по имени. Никогда не бросает — ошибка возвращается строкой."""
    entry = TOOLS.get(str(name))
    if entry is None:
        return f"ОШИБКА: неизвестный инструмент «{name}»"
    if not isinstance(args, dict):
        args = {}
    kwargs = {}
    for key in entry.get("str_args", ()):
        if key in args:
            kwargs[key] = args[key]
    for key, value in args.items():
        if key not in kwargs and key in ("items",):
            kwargs[key] = value
    try:
        result = entry["fn"](**kwargs)
    except ValueError as e:
        return f"ОШИБКА: {e}"
    except subprocess.TimeoutExpired:
        return f"ОШИБКА: команда не завершилась за {COMMAND_TIMEOUT} секунд"
    except Exception as e:  # noqa: BLE001 — модель должна увидеть текст ошибки
        return f"ОШИБКА: {type(e).__name__}: {e}"
    if not isinstance(result, str):
        result = str(result)
    return _clip(result)


TOOL_PROMPT = """

## Управление компьютером

Ты можешь выполнять действия на компьютере пользователя. Чтобы вызвать
инструмент, добавь в ответ ОТДЕЛЬНОЙ строкой:

<tool>{"tool": "ИМЯ_ИНСТРУМЕНТА", "args": {...}}</tool>

Правила:
- ровно такой формат: тег <tool>, внутри JSON, потом </tool>;
- можно несколько тегов <tool> в одном ответе (максимум 5 за раз);
- после выполнения ты получишь результаты в следующем сообщении и сможешь
  продолжить: проверить, сделать ещё что-то или дать финальный ответ;
- не вызывай инструменты, если пользователь просто болтает;
- не выдумывай инструменты вне списка;
- скриншот видит только пользователь (ты — текстовая модель).

Инструменты:
- open_app {"name": "название"} — открыть приложение (блокнот, калькулятор,
  браузер, телеграм, word, excel, powerpoint, cmd, проводник, discord, steam,
  spotify, vscode, диспетчер задач, параметры...)
- close_app {"name": "название"} — закрыть приложение
- open_url {"url": "https://..."} — открыть сайт в браузере
- screenshot {} — сделать скриншот экрана
- list_files {"path": "."} — показать содержимое папки (по умолчанию домашняя)
- read_file {"path": "путь"} — прочитать текстовый файл
- write_file {"path": "путь", "content": "текст"} — создать/записать файл
- create_document {"kind": "docx|pptx|xlsx", "filename": "имя", "title": "...",
  "items": ["пункт1", "пункт2"]} — создать документ, презентацию или таблицу
- download_file {"url": "https://...", "filename": "имя"} — скачать файл в Загрузки
- run_command {"command": "команда"} — выполнить команду PowerShell
  (нельзя: форматировать диск, удалять корень диска)
- system_info {} — сведения о системе
""".strip()