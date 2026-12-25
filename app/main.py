"""AI Chat — сайт-чат с локальной моделью LM Studio и управлением компьютером.

Запуск (доступ с телефона по Wi-Fi):  python -m uvicorn app.main:app --host 0.0.0.0 --port 8010
Запуск (только локально):            python -m uvicorn app.main:app --host 127.0.0.1 --port 8010

Сайт: вводишь сообщение -> оно уходит локальной модели LM Studio (127.0.0.1:1235)
-> ответ печатается в реальном времени. В интернет наружу сайт не ходит вообще,
кроме как к LM Studio на этом же компьютере.

Безопасность:
- все маршруты объявлены явно, /admin и прочие пути -> сухой 404;
- строгая валидация входа, лимит тела запроса, rate-limit по IP;
- security-заголовки включая строгий CSP;
- нет eval/exec, нет пользовательских URL; debug=False.

Возможности:
- SQLite-база (data.db): пользователи, сообщения, личные данные;
- история чатов (сессии) с заголовками и выбором модели (LM Studio /v1/models);
- управление компьютером: инструменты ПК доступны всем пользователям;
- /api/stats и кнопка «Остановить все процессы» (/api/stop);
- геолокация по IP и статистика (скорость, токены, частые запросы);
- счётчик токенов под каждым ответом и живая скорость ток/с;
- кнопка «Копировать» под ответами ИИ и экспорт чата в файл (на клиенте).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from . import chats, computer, db, geo, jobs
from .lmstudio import ensure_model, list_models, stream_chat
from .security import (
    BodySizeLimitMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    normalize_ip,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("ai-chat")

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}  # config.json is optional; defaults are used
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


CONFIG = load_config()
LMS_BASE_URL = str(CONFIG.get("lms_base_url", "http://127.0.0.1:1235/v1"))
PREFERRED_MODEL = str(CONFIG.get("model_name", ""))
BASE_SYSTEM_PROMPT = str(
    CONFIG.get("system_prompt", "You are a personal AI assistant. Reply briefly and to the point.")
)

# Описание инструмента сохранения личных данных в профиль пользователя.
PROFILE_TOOL_PROMPT = (
    "If the user shares personal facts about themselves (name, age, city, "
    "country, interests, etc.), save them with the save_user_info tool, "
    "one fact per call, in this format:\n"
    '<tool>\n{"tool": "save_user_info", "args": {"key": "name", "value": "value"}}\n</tool>\n'
    "Saved facts are automatically prepended to every conversation."
)

# Агентский цикл: сколько раз модель может вызывать инструменты за один ответ
MAX_TOOL_ROUNDS = 4
MAX_TOOLS_PER_ROUND = 5
# Автопродолжение: если ответ обрезался по лимиту токенов (finish_reason
# == "length"), сервер сам продолжает генерацию — писать «продолжить» вручную
# не нужно
MAX_AUTO_CONTINUATIONS = 6

MAX_MESSAGE_CHARS = 8000


_TOOL_OPEN = "<tool>"
_TOOL_CLOSE = "</tool>"


class _ToolStreamFilter:
    """Пропускает наружу только текст ВНЕ блоков <tool>...</tool>.

    Стрим приходит кусками, поэтому тег может разорваться между кусками:
    неопознанный "хвост", являющийся префиксом открывающего тега, удерживаем
    и решаем в следующем куске.
    """

    def __init__(self) -> None:
        self._buf = ""
        self._in_block = False
        self._blocks: list[tuple[str, dict]] = []

    @staticmethod
    def _held_suffix_len(text: str, tag: str) -> int:
        """Сколько последних символов text являются префиксом тега tag."""
        for k in range(min(len(text), len(tag) - 1), 0, -1):
            if tag.startswith(text[-k:]):
                return k
        return 0

    def feed(self, text: str) -> str:
        """Входной кусок -> видимый текст (без tool-блогов)."""
        if not text:
            return ""
        self._buf += text
        out: list[str] = []
        while self._buf:
            if self._in_block:
                i = self._buf.find(_TOOL_CLOSE)
                if i == -1:
                    break  # ждём продолжение
                self._blocks.append(self._buf[:i])
                self._buf = self._buf[i + len(_TOOL_CLOSE):]
                self._in_block = False
            else:
                i = self._buf.find(_TOOL_OPEN)
                if i == -1:
                    hold = self._held_suffix_len(self._buf, _TOOL_OPEN)
                    keep = len(self._buf) - hold
                    out.append(self._buf[:keep])
                    self._buf = self._buf[keep:]
                    break
                out.append(self._buf[:i])
                self._buf = self._buf[i + len(_TOOL_OPEN):]
                self._in_block = True
        return "".join(out)

    def flush(self) -> str:
        """Конец стрима: незакрытый хвост отдаём как обычный текст."""
        if self._in_block:
            # модель не закрыла </tool> — считаем это обычным текстом
            out = _TOOL_OPEN + self._buf
            self._buf = ""
            self._in_block = False
            return out
        out = self._buf
        self._buf = ""
        return out

    def blocks(self) -> list[tuple[str, dict]]:
        """Разобранные блоки (имя, аргументы). Нераспарсенное отбрасывается."""
        parsed: list[tuple[str, dict]] = []
        for raw in self._blocks:
            try:
                data = json.loads(raw.strip())
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(data, dict) and isinstance(data.get("tool"), str):
                args = data.get("args")
                parsed.append((data["tool"], args if isinstance(args, dict) else {}))
        self._blocks = []
        return parsed


app = FastAPI(
    title="AI Chat",
    docs_url=None,   # /docs выключен: структура наружу не показывается
    redoc_url=None,
    openapi_url=None,
    debug=False,
)

# --- middleware (порядок: сначала самые внешние проверки) ---
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(RateLimitMiddleware, max_requests=60, period_seconds=60.0)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(Exception)
async def generic_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Любая необработанная ошибка -> общий ответ без деталей. Трейс — в лог."""
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


# ---------- модели входа ----------

_DEVICE_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")


def _clean_device_id(v: str) -> str:
    """ID устройства от клиента: только hex, иначе игнорируем."""
    v = (v or "").strip().lower()
    return v if _DEVICE_ID_RE.fullmatch(v) else ""


class ChatRequest(BaseModel):
    message: str
    device_id: str = ""
    chat_id: str = ""
    model: str = ""
    temperature: float = 0.7
    max_tokens: int = 0
    system_prompt: str = ""
    lang: str = ""

    @field_validator("temperature")
    @classmethod
    def check_temperature(cls, v: float) -> float:
        if not 0.0 <= v <= 2.0:
            raise ValueError("temperature out of range")
        return v

    @field_validator("max_tokens")
    @classmethod
    def check_max_tokens(cls, v: int) -> int:
        if v < 0 or v > 32768:
            raise ValueError("max_tokens out of range")
        return v

    @field_validator("system_prompt")
    @classmethod
    def check_system_prompt(cls, v: str) -> str:
        v = v or ""
        if len(v) > 4000:
            raise ValueError("system prompt too long")
        return v

    @field_validator("lang")
    @classmethod
    def check_lang(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("", "en", "ru"):
            raise ValueError("invalid lang")
        return v

    @field_validator("message")
    @classmethod
    def check_message(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("empty message")
        if len(v) > MAX_MESSAGE_CHARS:
            raise ValueError("message too long")
        return v

    @field_validator("model")
    @classmethod
    def check_model(cls, v: str) -> str:
        # имя модели уходит в JSON LM Studio; ограничиваем длину и символы
        v = (v or "").strip()
        if len(v) > 120 or any(ord(c) < 32 for c in v):
            raise ValueError("invalid model")
        return v


class NewChatRequest(BaseModel):
    device_id: str = ""


class AccountRequest(BaseModel):
    name: str
    password: str
    migrate_from: str = ""

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not 2 <= len(v) <= 32:
            raise ValueError("name length")
        if not re.fullmatch(r"[\wа-яёА-ЯЁ][\wа-яёА-ЯЁ .-]{1,31}", v, re.UNICODE):
            raise ValueError("name chars")
        return v

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        if not 4 <= len(v) <= 128:
            raise ValueError("password length")
        return v


# ---------- маршруты ----------

@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/favicon.ico")
async def favicon():
    # Пустой 204, чтобы браузер не стучался и не получил 404
    return Response(status_code=204)


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@app.post("/api/chat/new")
async def api_chat_new(req: NewChatRequest):
    """Создать новую сессию чата: возвращается свежий chat_id."""
    uid = _clean_device_id(req.device_id) or "user"
    cid = secrets.token_hex(8)
    chats.clear(cid)
    await asyncio.to_thread(db.ensure_chat, uid, cid)
    return {"detail": "ok", "chat_id": cid}


@app.post("/api/account/register")
async def api_account_register(req: AccountRequest):
    """Создать аккаунт и вернуть device_id, под которым теперь живут данные."""
    migrate_from = _clean_device_id(req.migrate_from)
    uid = await asyncio.to_thread(db.register_account, req.name, req.password)
    if uid is None:
        raise HTTPException(status_code=409, detail="Account with this name already exists")
    if migrate_from and migrate_from != uid:
        await asyncio.to_thread(db.migrate_uid, migrate_from, uid)
    return {"ok": True, "device_id": uid}


@app.post("/api/account/login")
async def api_account_login(req: AccountRequest):
    """Войти в аккаунт: проверить пару имя/пароль и привязать локальные данные."""
    migrate_from = _clean_device_id(req.migrate_from)
    uid = await asyncio.to_thread(db.login_account, req.name, req.password)
    if uid is None:
        raise HTTPException(status_code=401, detail="Invalid name or password")
    if migrate_from and migrate_from != uid:
        await asyncio.to_thread(db.migrate_uid, migrate_from, uid)
    return {"ok": True, "device_id": uid}


@app.get("/api/models")
async def api_models():
    """Список chat-моделей из LM Studio (кэш 30 секунд)."""
    global _models_cache_ts, _models_cache_ids
    if _models_cache_ids and time.time() - _models_cache_ts < 30:
        return {"models": _models_cache_ids}
    try:
        ids = await asyncio.wait_for(list_models(LMS_BASE_URL), timeout=10)
        if ids:
            _models_cache_ts = time.time()
            _models_cache_ids = ids
            return {"models": ids}
    except Exception:
        log.warning("Не удалось получить список моделей LM Studio")
    if _models_cache_ids:
        return {"models": _models_cache_ids}
    return {"models": [PREFERRED_MODEL] if PREFERRED_MODEL else []}


# кэш списка моделей, чтобы не дёргать LM Studio на каждый клик
_models_cache_ts = 0.0
_models_cache_ids: list[str] = []


@app.get("/api/chats")
async def api_chats(device_id: str = Query("")):
    """Список чатов пользователя (для сайдбара)."""
    uid = _clean_device_id(device_id) or "user"
    return {"chats": await asyncio.to_thread(db.list_chats, uid)}


@app.get("/api/chats/{chat_id}/messages")
async def api_chat_messages(chat_id: str, device_id: str = Query("")):
    """Полная история одного чата."""
    uid = _clean_device_id(device_id) or "user"
    cid = _clean_device_id(chat_id)
    if not cid:
        return JSONResponse({"detail": "Invalid chat id"}, status_code=400)
    if not await asyncio.to_thread(db.chat_belongs, uid, cid):
        return JSONResponse({"detail": "Chat not found"}, status_code=404)
    return {"messages": await asyncio.to_thread(db.get_chat_messages, cid)}


@app.delete("/api/chats/{chat_id}")
async def api_chat_delete(chat_id: str, device_id: str = Query("")):
    """Удалить чат вместе с сообщениями."""
    uid = _clean_device_id(device_id) or "user"
    cid = _clean_device_id(chat_id)
    if not cid:
        return JSONResponse({"detail": "Invalid chat id"}, status_code=400)
    ok = await asyncio.to_thread(db.delete_chat, uid, cid)
    chats.clear(cid)
    return {"ok": ok}


@app.get("/api/stats")
async def api_stats():
    """Статистика сайта: сообщения, скорость, токены, частые запросы, посетители."""
    return await asyncio.to_thread(db.stats)


@app.post("/api/stop")
async def api_stop():
    """Остановить все процессы бота: текущую генерацию ответа и команды PowerShell.

    Открытые приложения не трогает.
    """
    stopped_gen = False
    task = current_task
    if task is not None and not task.done():
        task.cancel()
        stopped_gen = True
    killed = await asyncio.to_thread(computer.stop_all_processes)
    if not stopped_gen and not killed:
        return {
            "ok": True,
            "stopped_generation": False,
            "killed_commands": 0,
            "message": "Nothing is running right now",
        }
    return {
        "ok": True,
        "stopped_generation": stopped_gen,
        "killed_commands": killed,
    }


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# Текущая (последняя) задача генерации. Хранится, даже когда клиент отключился,
# чтобы вкладка могла вернуться и дочитать ответ с того места, где остановилась.
current_job: Optional[jobs.Job] = None
# Активная задача генерации (для кнопки «Остановить все процессы»)
current_task: Optional[asyncio.Task] = None


async def drain(job: jobs.Job, start: int):
    """Отдать клиенту события задачи, начиная с номера start.

    Работает и для «живого» стрима, и для восстановления после обрыва:
    если событий пока нет — ждём появления или шлём keepalive, чтобы
    соединение не умерло по таймауту.
    """
    idx = start
    while True:
        while idx < len(job.events):
            name, data = job.events[idx]
            yield f"id: {idx}\n{sse(name, data)}"
            idx += 1
        if job.done:
            return
        job.changed.clear()
        if idx < len(job.events):  # на случай гонки: событие успело появиться
            continue
        try:
            await asyncio.wait_for(job.changed.wait(), timeout=20)
        except asyncio.TimeoutError:
            yield ": keepalive\n\n"


@app.post("/api/chat")
async def api_chat(req: ChatRequest, request: Request):
    uid = _clean_device_id(req.device_id) or "user"
    # ID сессии: если фронтенд прислал chat_id — используем его; иначе откат
    # к ID устройства (стабильный контекст для старых клиентов).
    chat_id = _clean_device_id(req.chat_id) or uid
    ip = normalize_ip(request)
    geo_str = await geo.lookup(ip)

    chats.touch(chat_id)
    # Если в памяти нет истории (перезапуск сервера / переключение чата),
    # восстанавливаем контекст из базы данных.
    if not chats.get_history(chat_id):
        rows = await asyncio.to_thread(db.get_chat_messages, chat_id)
        for r in rows[-chats.MAX_MESSAGES:]:
            if r.get("role") in ("user", "assistant") and r.get("text"):
                chats.append(chat_id, r["role"], r["text"])
    chats.append(chat_id, "user", req.message)
    history = chats.get_history(chat_id)

    # Запись пользователя и сообщения независимы — параллельно
    await asyncio.gather(
        asyncio.to_thread(db.ensure_chat, uid, chat_id),
        asyncio.to_thread(db.upsert_user, uid, ip, geo_str),
        asyncio.to_thread(
            db.save_message, uid, "user", req.message,
            None, None, None, None, ip, geo_str, chat_id,
        ),
        # Обновляем «хвост» чата и ставим заголовок по первому сообщению
        asyncio.to_thread(db.touch_chat, chat_id, req.message[:60]),
    )

    # Системный промпт собирается заново: база + инструменты
    custom_prompt = req.system_prompt.strip()
    sys_parts = [custom_prompt if custom_prompt else BASE_SYSTEM_PROMPT]
    profile = await asyncio.to_thread(db.get_profile, uid)
    if profile:
        facts = "\n".join(f"- {k}: {v}" for k, v in profile.items())
        sys_parts.append("Known facts about the user:\n" + facts)
    sys_parts.append(PROFILE_TOOL_PROMPT)
    sys_parts.append(computer.TOOL_PROMPT)
    if req.lang == "ru":
        sys_parts.append("Always answer in Russian, whatever language the question is in.")
    else:
        sys_parts.append(
            "Always answer in English, whatever language the question is in, "
            "unless the user explicitly asks for another language."
        )

    # В модель уйдёт системный промпт + история, но без «хвостов» от ошибок
    messages = [{"role": "system", "content": "\n\n".join(sys_parts)}] + history[-chats.MAX_MESSAGES:]

    async def run_agent():
        # События копятся в задаче (job), а не в HTTP-соединении: генерация
        # не остановится, даже если браузер перестал читать поток (фон вкладки).
        emit = job.emit
        # Модель выбирает пользователь (req.model); если её нет в LM Studio —
        # ensure_model вернёт первую доступную.
        try:
            model = await ensure_model(LMS_BASE_URL, req.model or PREFERRED_MODEL)
        except Exception:
            emit("error", {"detail": (
                "The local LM Studio server is unavailable. "
                "Open LM Studio (Developer -> Start Server) or restart the site."
            )})
            return

        # ---- агентский цикл: стримим ответ; если в нём есть <tool>...</tool>,
        # выполняем инструменты, возвращаем результаты модели и стримим дальше ----
        t_start = time.time()
        tokens_in = 0
        tokens_out = 0
        model_messages = list(messages)
        raw_answer = ""
        stop_state["t0"] = t_start
        round_no = 0
        continues = 0
        total_rounds = 0
        while total_rounds < MAX_TOOL_ROUNDS + 1 + MAX_AUTO_CONTINUATIONS:
            total_rounds += 1
            filt = _ToolStreamFilter()
            answer_parts: list[str] = []
            stream_failed = False
            round_usage: dict = {}
            finish_info: dict = {}
            try:
                async for piece in stream_chat(
                    LMS_BASE_URL, model, model_messages, usage_out=round_usage,
                    temperature=req.temperature, max_tokens=req.max_tokens,
                    finish_out=finish_info,
                ):
                    answer_parts.append(piece)
                    visible = filt.feed(piece)
                    if visible:
                        emit("delta", {"text": visible})
                tail = filt.flush()
                if tail:
                    emit("delta", {"text": tail})
            except Exception as exc:
                log.exception("Ошибка стрима от LM Studio")
                stream_failed = True
                detail = str(exc)
                if (
                    "не хватает памяти" in detail
                    or "insufficient system resources" in detail
                    or "insufficient system memory" in detail
                ):
                    detail = (
                        "LM Studio could not load the model - not enough memory. "
                        "Pick a smaller model or unload some models in LM Studio."
                    )
                else:
                    detail = "The model interrupted the response. Please try again."
                emit("error", {"detail": detail})

            raw_answer = "".join(answer_parts).strip()
            tokens_in += round_usage.get("prompt_tokens") or 0
            tokens_out += round_usage.get("completion_tokens") or 0
            # фиксируем промежуточное состояние: если задачу прервут кнопкой ⏹,
            # уже написанная часть не потеряется
            stop_state["raw"] = raw_answer
            stop_state["tokens_in"] = tokens_in
            stop_state["tokens_out"] = tokens_out
            if stream_failed:
                if answer_parts:
                    chats.append(chat_id, "assistant", raw_answer)
                    await asyncio.to_thread(
                        db.save_message, uid, "assistant", raw_answer,
                        (time.time() - t_start) * 1000,
                        tokens_in or None, tokens_out or None, None, ip, geo_str,
                        chat_id,
                    )
                return

            blocks = filt.blocks()
            if blocks and round_no < MAX_TOOL_ROUNDS:
                round_no += 1
            elif (
                finish_info.get("reason") == "length"
                and continues < MAX_AUTO_CONTINUATIONS
                and raw_answer
            ):
                # ответ оборвался на лимите токенов — продолжаем без просьбы
                # пользователя
                continues += 1
                model_messages = model_messages + [
                    {"role": "assistant", "content": raw_answer},
                    {"role": "user", "content": (
                        "Your previous response was cut off because it hit the "
                        "token limit. Continue exactly where you left off — "
                        "do NOT repeat what you already wrote."
                    )},
                ]
                continue
            else:
                break  # инструментов нет — ответ финальный; лимиты достигнуты

            # выполняем инструменты по очереди, показывая прогресс в чате
            results: list[str] = []
            for name, args in blocks[:MAX_TOOLS_PER_ROUND]:
                summary = json.dumps(args, ensure_ascii=False)
                if len(summary) > 200:
                    summary = summary[:200] + "…"
                emit("tool", {"tool": name, "args": summary})
                if name == "save_user_info":
                    ok = await asyncio.to_thread(
                        db.save_profile, uid,
                        str(args.get("key", "")).strip(),
                        str(args.get("value", "")).strip(),
                    )
                    result = "ok: data saved" if ok else "ERROR: empty key or value"
                else:
                    result = await asyncio.to_thread(computer.run_tool, name, args)
                payload = {"tool": name, "result": result[:1500]}
                if result.startswith("ok: screenshot") and "/static/" in result:
                    payload["image"] = result.split("For the user: ")[-1].split(" ")[0]
                emit("tool_result", payload)
                results.append(f"[{name}] {result}")

            # кладём в контекст сырой ответ модели и результаты инструментов
            model_messages = model_messages + [
                {"role": "assistant", "content": raw_answer},
                {"role": "user", "content": (
                    "Tool results:\n" + "\n".join(results) +
                    "\n\nContinue your answer (or perform the next actions)."
                )},
            ]

        answer = raw_answer
        if answer:
            chats.append(chat_id, "assistant", answer)

        # ---- токены и скорость ответа ----
        elapsed = max(time.time() - t_start, 0.001)
        if not tokens_out and answer:
            # fallback: LM Studio не вернул usage — грубая оценка ~4 символа/токен
            tokens_out = max(len(answer) // 4, 1)
        tps = round(tokens_out / elapsed, 1) if tokens_out else None
        emit("usage", {
            "tokens_in": tokens_in or None,
            "tokens_out": tokens_out or None,
            "tps": tps,
            "elapsed_ms": int(elapsed * 1000),
        })
        await asyncio.to_thread(
            db.save_message, uid, "assistant", answer,
            elapsed * 1000, tokens_in or None, tokens_out or None, tps, ip, geo_str,
            chat_id,
        )
        emit("done", {"model": model})

    global current_job, current_task
    job = jobs.Job()
    current_job = job
    # Промежуточное состояние ответа — для сохранения «на середине» при остановке
    stop_state: dict = {"raw": "", "tokens_in": 0, "tokens_out": 0, "t0": time.time()}
    task = asyncio.create_task(run_agent())

    def _on_done(t: asyncio.Task) -> None:
        job.finish()  # даже при ошибке
        if t.cancelled():
            # Остановлено кнопкой «Остановить все процессы»: сохраняем
            # уже сгенерированную часть ответа, чтобы она не потерялась
            partial = stop_state["raw"].strip()
            if partial:
                chats.append(chat_id, "assistant", partial)
                asyncio.ensure_future(asyncio.to_thread(
                    db.save_message, uid, "assistant", partial,
                    (time.time() - stop_state["t0"]) * 1000,
                    None, None, None, ip, geo_str, chat_id,
                ))

    task.add_done_callback(_on_done)
    current_task = task

    return StreamingResponse(
        drain(job, 0),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/chat/stream")
async def api_chat_stream(
    request: Request,
    from_idx: int = Query(0, alias="from", ge=0, le=10_000_000),
):
    """Восстановление стрима после обрыва: дочитать события задачи с номера from.

    Вызывается браузером, когда вкладка «проснулась» и соединение умерло.
    """
    job = current_job
    if job is None:
        return JSONResponse({"detail": "No active request"}, status_code=404)
    return StreamingResponse(
        drain(job, from_idx),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )