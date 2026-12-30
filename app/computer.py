"""Computer-control tools for the AI chat.

The model cannot call functions directly (LM Studio models may lack
tool-templates), so the agreement is simple: the model writes lines like

    <tool>{"tool": "open_app", "args": {"name": "notepad"}}</tool>

and the server (main.py) catches them, executes them, and returns the
results back to the model.

Safety:
- file tools never leave the user's home folder;
- run_command blocks the most dangerous patterns (disk formatting,
  deleting a drive root, etc.), everything else is allowed;
- every tool has input/output limits;
- tool code does not accept external URLs except download_file/open_url.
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

MAX_FILE_READ_BYTES = 2 * 1024 * 1024      # read no more than 2 MB
MAX_CHARS_OUT = 8000                        # how much text we return to the model
MAX_CONTENT_IN = 1024 * 1024                # write no more than 1 MB
DOWNLOAD_TIMEOUT = 300                      # seconds per download
MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024      # 500 MB cap
COMMAND_TIMEOUT = 60                        # seconds per command


# ---------------------------------------------------------------- utilities

def _resolve_under_home(raw: str) -> Path:
    """Path -> absolute Path inside the home folder. Otherwise -> error."""
    if not raw or not isinstance(raw, str):
        raise ValueError("need a path to a file or folder")
    p = Path(raw.strip()).expanduser()
    if not p.is_absolute():
        p = HOME / p
    p = Path(os.path.normpath(str(p)))
    home = Path(os.path.normpath(str(HOME)))
    try:
        p.relative_to(home)
    except ValueError:
        raise ValueError(f"path is outside the home folder: {p}")
    return p


def _clip(text: str, limit: int = MAX_CHARS_OUT) -> str:
    text = text.strip()
    if len(text) > limit:
        return text[:limit] + f"\n... (truncated, {len(text)} characters total)"
    return text


# ---------------------------------------------------------------- apps

# Aliases (including Russian ones) -> something launchable / process name.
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

# Processes that must not be touched (otherwise the system falls over).
PROTECTED_PROCESSES = {
    "system", "idle", "registry", "csrss", "smss", "wininit", "winlogon",
    "services", "lsass", "dwm", "fontdrvhost", "searchhost", "searchindexer",
    "runtimebroker", "textinputhost", "svchost", "conhost", "sihost",
    "logonui", "secureSystem", "memory compression", "localsecurityauthority",
}


def _resolve_app(name: str) -> str:
    key = re.sub(r"\s+", " ", str(name).strip().lower())
    if not key:
        raise ValueError("specify an app name")
    if key in APP_ALIASES:
        return APP_ALIASES[key]
    # strip .exe and try to find it in PATH
    candidate = key if key.endswith(".exe") else key + ".exe"
    if shutil.which(candidate) or shutil.which(key):
        return candidate
    raise ValueError(f"app '{name}' not found. Try a different name.")


def _run_detached(target: str) -> None:
    """Launch a program without waiting for it to finish."""
    if target.startswith("ms-settings:"):
        subprocess.Popen(["cmd.exe", "/c", "start", "", target])
        return
    try:
        subprocess.Popen([target])
    except OSError:
        # not found directly - try via cmd start (honors PATH/registrations)
        proc = subprocess.Popen(["cmd.exe", "/c", "start", "", target])
        time.sleep(0.5)
        if proc.poll() not in (None, 0):
            raise ValueError(f"failed to launch '{target}'")


def tool_open_app(name: str) -> str:
    target = _resolve_app(name)
    _run_detached(target)
    return f"ok: launching app '{name}' ({target})"


def tool_close_app(name: str) -> str:
    key = re.sub(r"\s+", " ", str(name).strip().lower())
    if not key:
        raise ValueError("specify an app name")
    proc_name = APP_ALIASES.get(key, key)
    if proc_name.startswith("ms-settings:"):
        # «settings» — это URI, а не процесс; закрываем приложение Settings
        proc_name = "SystemSettings"
    proc_name = proc_name.removesuffix(".exe")
    if proc_name.lower() in PROTECTED_PROCESSES:
        raise ValueError(f"'{proc_name}' is a system process, leaving it alone")
    if not re.fullmatch(r"[\w .()-]+", proc_name):
        raise ValueError("strange process name")
    ps = (
        f"$p = Get-Process -Name '{proc_name}' -ErrorAction SilentlyContinue; "
        f"if ($p) {{ $p | Stop-Process -Force -ErrorAction SilentlyContinue; "
        f"'ok: closed processes: ' + ($p | Measure-Object).Count }} "
        f"else {{ 'not_found' }}"
    )
    out = _powershell(ps)
    if out == "not_found":
        raise ValueError(f"process '{proc_name}' is not running")
    return f"ok: {out}"


def tool_open_url(url: str) -> str:
    url = str(url).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("need a full http/https address")
    os.startfile(url)  # noqa: S606 — opens in the default browser
    return f"ok: opening {url}"


# ---------------------------------------------------------------- screenshots

def tool_screenshot(**_: object) -> str:
    from PIL import ImageGrab

    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    fname = time.strftime("screen_%Y%m%d_%H%M%S.png")
    path = SCREENSHOT_DIR / fname
    img = ImageGrab.grab(all_screens=True)
    img.save(path, "PNG")
    url = f"/static/screens/{fname}"
    return f"ok: screenshot saved. For the user: {url} (file: {path})"


# ---------------------------------------------------------------- files

def tool_list_files(path: str = ".") -> str:
    p = _resolve_under_home(path or ".")
    if not p.exists():
        raise ValueError(f"folder not found: {p}")
    if not p.is_dir():
        raise ValueError("this is not a folder")
    lines: list[str] = []
    entries = sorted(p.iterdir(), key=lambda e: (e.is_file(), e.name.lower()))
    for e in entries[:200]:
        try:
            size = f"{e.stat().st_size // 1024} KB" if e.is_file() else ""
        except OSError:
            size = ""
        lines.append(("[Folder] " if e.is_dir() else "[File] ") + e.name + (f" ({size})" if size else ""))
    if len(entries) > 200:
        lines.append(f"... and {len(entries) - 200} more")
    return "\n".join(lines) if lines else "(folder is empty)"


def tool_read_file(path: str) -> str:
    p = _resolve_under_home(path)
    if not p.is_file():
        raise ValueError(f"file not found: {p}")
    if p.stat().st_size > MAX_FILE_READ_BYTES:
        raise ValueError("file is larger than 2 MB - too big")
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
        raise ValueError("content is larger than 1 MB")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"ok: wrote {len(content)} characters to {p}"


def tool_download_file(url: str, filename: str = "") -> str:
    import httpx

    url = str(url).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("need an http/https address")
    if not filename:
        filename = os.path.basename(parsed.path) or "downloaded_file"
    filename = re.sub(r'[\\/:*?"<>|]', "_", filename)[:120]
    dest_dir = HOME / "Downloads"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / filename
    with httpx.Client(timeout=DOWNLOAD_TIMEOUT, follow_redirects=True) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise ValueError(f"server responded {resp.status_code}")
            total = 0
            with open(dest, "wb") as f:
                for chunk in resp.iter_bytes(65536):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        f.close()
                        dest.unlink(missing_ok=True)
                        raise ValueError("file is larger than 500 MB")
                    f.write(chunk)
    return f"ok: downloaded {total // 1024} KB -> {dest}"


# ---------------------------------------------------------------- documents

def tool_create_document(kind: str, filename: str, title: str = "",
                         items: list | None = None) -> str:
    kind = str(kind).strip().lower()
    if kind not in ("docx", "pptx", "xlsx"):
        raise ValueError("kind must be docx, pptx or xlsx")
    if not filename:
        ext = {"docx": "docx", "pptx": "pptx", "xlsx": "xlsx"}[kind]
        filename = time.strftime(f"Document_%Y%m%d_%H%M%S.{ext}")
    filename = re.sub(r'[\\/:*?"<>|]', "_", str(filename))[:150]
    if not filename.lower().endswith("." + kind):
        filename += "." + kind
    items = [str(i) for i in (items or []) if str(i).strip()][:50]
    title = str(title or "").strip()
    dest = _resolve_under_home(filename)
    dest.parent.mkdir(exist_ok=True)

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
        slide.shapes.title.text = title or "Presentation"
        if slide.placeholders and len(slide.placeholders) > 1:
            slide.placeholders[1].text = "Made with AI chat"
        for item in items:
            s = prs.slides.add_slide(prs.slide_layouts[1])
            s.shapes.title.text = item[:100]
            body = s.placeholders[1].text_frame
            body.text = "Bullet point"
            for run in body.paragraphs[0].runs:
                run.font.size = Pt(20)
        prs.save(dest)

    else:  # xlsx
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = (title[:28] or "Sheet1")
        if title:
            ws.append([title])
            ws.append([])
        if items:
            ws.append(items)
            for row in ws.iter_rows(min_row=1):
                for cell in row:
                    cell.font = cell.font.copy(bold=(cell.row <= (1 if not title else 3)))
        wb.save(dest)

    return f"ok: created {kind} -> {dest}"


# ---------------------------------------------------------------- commands

_DANGEROUS_PATTERNS = [
    # Блокируем именно команду форматирования диска: "format C:", "format /q d:",
    # "format.com", "Format-Volume". Слово "format" в других контекстах
    # (например, Get-Date -Format) больше не блокируется.
    (re.compile(r"\bformat(?:\.com|\.exe)?\s+(?:[a-z]:|/)", re.I), "disk formatting"),
    (re.compile(r"\bformat-(?:volume|partition)\b", re.I), "disk formatting"),
    (re.compile(r"remove-item[^|;&\n]*['\"]?[a-z]:\\(?:\*|['\"]?\s*$)", re.I), "deleting a drive root"),
    (re.compile(r"\bdel(?:ete)?\s+['\"]?[a-z]:\\?(?:\s|$)", re.I), "deleting a drive root (del)"),
    (re.compile(r"\brd\b[^|;&\n]*['\"]?[a-z]:\\?(?:\s|$)", re.I), "deleting a drive root (rd)"),
]


# Registry of active PowerShell processes: needed so the "Stop all processes"
# button can kill a running command, not just cancel generation.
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
    return _clip(out.strip() or "(empty)")


def stop_all_processes() -> int:
    """Kill all running PowerShell commands. Returns how many were stopped.

    NOTE: apps opened via open_app (_run_detached) are not touched - they
    live on their own and are not a "bot process".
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
        raise ValueError("empty command")
    if len(command) > 4000:
        raise ValueError("command is too long")
    for pattern, why in _DANGEROUS_PATTERNS:
        if pattern.search(command):
            raise ValueError(f"blocked: {why}. Remove this from the command.")
    return _powershell(command)


def tool_system_info(**_: object) -> str:
    total, used, free = shutil.disk_usage(HOME)
    return (
        f"OS: {platform.system()} {platform.release()}; "
        f"CPU cores: {os.cpu_count()}; "
        f"drive C: {free // (1024**3)} GB free out of {total // (1024**3)} GB; "
        f"user: {HOME.name}"
    )


# ---------------------------------------------------------------- registry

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
    """Run a tool by name. Never raises - errors are returned as a string."""
    entry = TOOLS.get(str(name))
    if entry is None:
        return f"ERROR: unknown tool '{name}'"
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
        return f"ERROR: {e}"
    except subprocess.TimeoutExpired:
        return f"ERROR: command did not finish within {COMMAND_TIMEOUT} seconds"
    except Exception as e:  # noqa: BLE001 — the model must see the error text
        return f"ERROR: {type(e).__name__}: {e}"
    if not isinstance(result, str):
        result = str(result)
    return _clip(result)


TOOL_PROMPT = """

## Computer control

You can perform actions on the user's computer. To call a tool, add a line
on its own like this:

<tool>{"tool": "TOOL_NAME", "args": {...}}</tool>

Rules:
- exactly this format: the <tool> tag, JSON inside, then </tool>;
- you can include several <tool> tags in one reply (up to 5 at a time);
- after execution you will receive the results in the next message and can
  continue: verify, do something else, or give the final answer;
- do not call tools when the user is just chatting;
- do not invent tools outside the list;
- only the user sees the screenshot (you are a text model).

Tools:
- open_app {"name": "name"} - open an app (notepad, calculator, browser,
  telegram, word, excel, powerpoint, cmd, explorer, discord, steam,
  spotify, vscode, task manager, settings...)
- close_app {"name": "name"} - close an app
- open_url {"url": "https://..."} - open a website in the browser
- screenshot {} - take a screenshot of the screen
- list_files {"path": "."} - show folder contents (home folder by default)
- read_file {"path": "path"} - read a text file
- write_file {"path": "path", "content": "text"} - create/write a file
- create_document {"kind": "docx|pptx|xlsx", "filename": "name", "title": "...",
  "items": ["item1", "item2"]} - create a document, presentation or spreadsheet
- download_file {"url": "https://...", "filename": "name"} - download a file
  into the Downloads folder
- run_command {"command": "command"} - run a PowerShell command
  (cannot: format a disk, delete a drive root)
- system_info {} - system information
""".strip()