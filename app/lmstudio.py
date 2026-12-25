"""Клиент локального LM Studio + автозапуск его сервера.

Сайт не общается с интернетом — только с LM Studio на этом же компьютере
(127.0.0.1:1235). Если сервер LM Studio выключен, пробуем поднять его командой
`lms server start` (один раз, с повторной попыткой запроса).

Модель выбирается так:
- если model_name задан в config.json — используем его;
- иначе берём первую загруженную/доступную chat-модель (эмоиджинги отсекаем).
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
from typing import AsyncIterator, List, Optional

import httpx

log = logging.getLogger("ai-chat.lmstudio")


def _find_lms() -> str:
    """Путь к lms: конфиг lms_exe, иначе поиск в PATH, иначе дефолт "lms"."""
    try:
        from .main import CONFIG
        exe = str(CONFIG.get("lms_exe", "")).strip()
        if exe:
            return exe
    except Exception:
        pass
    return shutil.which("lms") or "lms"


LMS_EXE = _find_lms()

_client: Optional[httpx.AsyncClient] = None


def get_client(base_url: str) -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(300.0, connect=5.0))
    return _client


async def _try_start_lms_server() -> None:
    """Поднимает сервер LM Studio, если он упал. Никогда не бросает исключений."""
    try:
        proc = await asyncio.create_subprocess_exec(
            LMS_EXE, "server", "start",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        out = (stderr or b"").decode("utf-8", "replace")
        log.info("lms server start -> rc=%s %s", proc.returncode, out.strip()[:200])
    except Exception:
        log.exception("Не удалось запустить lms server")


async def list_models(base_url: str) -> List[str]:
    """Список id моделей. Бросает исключение, если сервер недоступен."""
    client = get_client(base_url)
    resp = await client.get("/models")
    resp.raise_for_status()
    data = resp.json().get("data", [])
    ids = [m.get("id", "") for m in data if isinstance(m, dict)]
    # Отсекаем эмбеддинг-модели (они не подходят для чата)
    return [i for i in ids if i and "embedding" not in i.lower()]


async def ensure_model(base_url: str, preferred: str) -> str:
    """Определяет рабочую модель. При недоступном сервере — один рестарт и повтор."""
    for attempt in (1, 2):
        try:
            models = await list_models(base_url)
            if not models:
                raise RuntimeError("LM Studio returned no chat models")
            if preferred and preferred in models:
                return preferred
            return models[0]
        except Exception as exc:
            log.warning("LM Studio недоступен (попытка %s): %s", attempt, exc)
            if attempt == 2:
                raise
            await _try_start_lms_server()
            await asyncio.sleep(3)
    raise RuntimeError("LM Studio unavailable")  # недостижимо, но пусть будет


async def _unload_all_models() -> None:
    """Выгружает все загруженные модели из LM Studio (освобождает память).
    Никогда не бросает исключений."""
    try:
        proc = await asyncio.create_subprocess_exec(
            LMS_EXE, "unload", "--all",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
        out = (stderr or b"").decode("utf-8", "replace")
        log.info("lms unload --all -> rc=%s %s", proc.returncode, out.strip()[:200])
    except Exception:
        log.exception("Не удалось выгрузить модели из LM Studio")


_MEM_MARKERS = (
    "insufficient system resources",
    "Failed to load model",
    "не хватает памяти",
)


async def stream_chat(
    base_url: str,
    model: str,
    messages: List[dict],
    usage_out: Optional[dict] = None,
    temperature: float = 0.7,
    max_tokens: int = 0,
    finish_out: Optional[dict] = None,
) -> AsyncIterator[str]:
    """Стримит ответ модели кусками.

    Если LM Studio не смог загрузить модель из-за нехватки памяти —
    выгружает другие загруженные модели и делает одну повторную попытку.
    """
    try:
        async for piece in _stream_once(
            base_url, model, messages, usage_out, temperature, max_tokens, finish_out
        ):
            yield piece
    except RuntimeError as exc:
        text = str(exc)
        if any(m in text for m in _MEM_MARKERS):
            log.warning("Модель %s не влезла в память — выгружаю остальные и пробую ещё раз", model)
            await _unload_all_models()
            async for piece in _stream_once(
                base_url, model, messages, usage_out, temperature, max_tokens, finish_out
            ):
                yield piece
        else:
            raise


async def _stream_once(
    base_url: str,
    model: str,
    messages: List[dict],
    usage_out: Optional[dict] = None,
    temperature: float = 0.7,
    max_tokens: int = 0,
    finish_out: Optional[dict] = None,
) -> AsyncIterator[str]:
    """Одна попытка стрима: SSE от LM Studio -> строки текста.

    Если передан словарь usage_out, в конце кладёт туда токены (prompt/completion),
    если LM Studio вернул usage (stream_options: include_usage).
    """
    client = get_client(base_url)
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": temperature,
        "stream_options": {"include_usage": True},
    }
    if max_tokens and max_tokens > 0:
        payload["max_tokens"] = max_tokens
    async with client.stream(
        "POST", "/chat/completions", json=payload
    ) as resp:
        if resp.status_code != 200:
            body = await resp.aread()
            text = body.decode("utf-8", "replace")
            if "insufficient system resources" in text or "Failed to load model" in text:
                raise RuntimeError(
                    f"LM Studio could not load model '{model}': insufficient system memory"
                )
            raise RuntimeError(f"LM Studio returned {resp.status_code}: {text[:300]}")
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data: "):
                continue
            data = line[6:]
            if data.strip() == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            # финальный chunk с usage (choices может быть пустым)
            usage = chunk.get("usage")
            if isinstance(usage, dict) and usage_out is not None:
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    if isinstance(usage.get(key), int):
                        usage_out[key] = usage[key]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            # фиксируем причину остановки: "length" = ответ обрезался
            # по лимиту токенов — вызывающий код может продолжить генерацию
            fr = choices[0].get("finish_reason")
            if fr and finish_out is not None:
                finish_out["reason"] = fr
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if piece:
                yield piece