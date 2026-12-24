"""Хранилище диалогов в памяти.

История чатов живёт только в оперативной памяти сервера (перезапуск = чистая
память — это осознанное решение: ноль файлов, ноль БД, ноль дыр через диск).

- каждый браузер получает свой chat_id;
- история обрезается до последних MAX_MESSAGES сообщений (чтобы контекст не
  разрастался бесконечно и не упирался в лимит модели);
- чаты без activity дольше TTL автоматически удаляются (память не течёт).
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List

MAX_MESSAGES = 40          # сколько сообщений храним на диалог
TTL_SECONDS = 6 * 3600     # чистим неактивные диалоги через 6 часов

_lock = threading.Lock()
_chats: Dict[str, List[dict]] = {}
_last_seen: Dict[str, float] = {}


def _gc(now: float) -> None:
    for cid in list(_chats.keys()):
        if now - _last_seen.get(cid, 0) > TTL_SECONDS:
            _chats.pop(cid, None)
            _last_seen.pop(cid, None)


def touch(chat_id: str) -> None:
    """Фиксирует активность; создаёт диалог при первом обращении."""
    now = time.time()
    with _lock:
        _gc(now)
        _chats.setdefault(chat_id, [])
        _last_seen[chat_id] = now


def get_history(chat_id: str) -> List[dict]:
    with _lock:
        return list(_chats.get(chat_id, []))


def append(chat_id: str, role: str, content: str) -> None:
    now = time.time()
    with _lock:
        history = _chats.setdefault(chat_id, [])
        history.append({"role": role, "content": content})
        if len(history) > MAX_MESSAGES:
            del history[: len(history) - MAX_MESSAGES]
        _last_seen[chat_id] = now


def clear(chat_id: str) -> None:
    with _lock:
        _chats.pop(chat_id, None)
        _last_seen.pop(chat_id, None)