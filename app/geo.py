"""Геолокация по IP. Работает на сервере (браузеру внешние запросы запрещает CSP).

СЛЕЖЕНИЕ ОТКЛЮЧЕНО (ENABLED = False): сайт больше не отправляет IP наружу
и не определяет город/страну. Чтобы включить обратно — поставь ENABLED = True.

Если включено: приватные/локальные адреса -> «Локальная сеть», без запросов
наружу. Публичные -> lookup через ip-api.com (бесплатно, без ключа), таймаут 3 c,
кэш в памяти на сутки. Любая ошибка -> «неизвестно», чат не роняет.
"""

from __future__ import annotations

import ipaddress
import logging
import time
from typing import Tuple

import httpx

log = logging.getLogger("ai-chat.geo")

# Главный рубильник слежки: False — внешние запросы не уходят вообще
ENABLED = False

_CACHE_TTL = 86400  # сутки
_cache: dict = {}  # ip -> (timestamp, result)

PRIVATE_HINT = "Локальная сеть"
UNKNOWN = "неизвестно"
UNAVAILABLE = "недоступно"  # сервис геолокации не ответил (нет интернета и т.п.)


def _is_local(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved


async def lookup(ip: str) -> str:
    """IP -> человекочитаемое местоположение. Никогда не бросает исключений."""
    if not ENABLED:
        return ""  # слежка отключена: ни запросов наружу, ни записи геолокации
    if not ip or _is_local(ip):
        return PRIVATE_HINT

    now = time.time()
    hit = _cache.get(ip)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]

    # Кэш не растёт бесконечно: при раздувании чистим его целиком
    if len(_cache) > 500:
        _cache.clear()

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                f"http://ip-api.com/json/{ip}",
                params={"fields": "status,country,city,org"},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        log.warning("Геолокация недоступна для %s", ip)
        return UNAVAILABLE

    if data.get("status") != "success":
        result = UNKNOWN
    else:
        parts = [p for p in (data.get("city", ""), data.get("country", "")) if p]
        result = ", ".join(parts) if parts else UNKNOWN
        org = data.get("org") or ""
        if org:
            result += f" ({org})"

    _cache[ip] = (now, result)
    return result