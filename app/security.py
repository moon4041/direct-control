"""Слой защиты приложения.

1. SecurityHeadersMiddleware — security-заголовки: CSP (скрипты/стили только
   «наши»), X-Frame-Options DENY (clickjacking), nosniff, referrer-policy и т.д.

2. RateLimitMiddleware — токен-бакет по IP (30 запросов/мин по умолчанию).

3. BodySizeLimitMiddleware — тела запросов больше ~16 КБ отклоняются
   (сообщение чата длинным быть не обязано).

4. Нет /admin и не будет: все маршруты объявлены явно, неизвестный путь ->
   сухой 404. debug=False, стек-трейсы наружу не утекают.
"""

from __future__ import annotations

import ipaddress
import time
from collections import defaultdict, deque
from typing import Awaitable, Callable, Deque, Dict

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

MAX_BODY_BYTES = 16 * 1024  # 16 КБ на тело запроса


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request, call_next: Callable[[object], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        headers = response.headers
        headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data:; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )
        headers["X-Content-Type-Options"] = "nosniff"
        headers["X-Frame-Options"] = "DENY"
        headers["Referrer-Policy"] = "same-origin"
        headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        headers["Cross-Origin-Opener-Policy"] = "same-origin"
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Отклоняет запросы с телом больше MAX_BODY_BYTES (защита от resource-атак)."""

    async def dispatch(
        self, request, call_next: Callable[[object], Awaitable[Response]]
    ) -> Response:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > MAX_BODY_BYTES:
                    return JSONResponse(
                        {"detail": "Тело запроса слишком большое"},
                        status_code=413,
                    )
            except ValueError:
                return JSONResponse({"detail": "Некорректный Content-Length"}, status_code=400)
        return await call_next(request)


def normalize_ip(request) -> str:
    """Нормализованный IP клиента. X-Forwarded-For сознательно НЕ доверяем."""
    host = request.client.host if request.client else "unknown"
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Токен-бакет: rate запросов на один IP."""

    def __init__(
        self,
        app: ASGIApp,
        max_requests: int = 30,
        period_seconds: float = 60.0,
    ) -> None:
        super().__init__(app)
        self.max_requests = max_requests
        self.period = period_seconds
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._last_gc = time.monotonic()

    async def dispatch(
        self, request, call_next: Callable[[object], Awaitable[Response]]
    ) -> Response:
        # Статику не ограничиваем: она кэшируется браузером и не опасна
        if request.url.path.startswith("/static/") or request.url.path in ("/", "/favicon.ico"):
            return await call_next(request)

        now = time.monotonic()
        if now - self._last_gc > 60.0:
            self._last_gc = now
            cutoff = now - self.period
            for ip in list(self._buckets.keys()):
                bucket = self._buckets[ip]
                while bucket and bucket[0] < cutoff:
                    bucket.popleft()
                if not bucket:
                    del self._buckets[ip]

        ip = normalize_ip(request)
        bucket = self._buckets[ip]
        while bucket and bucket[0] < now - self.period:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return JSONResponse(
                {"detail": "Слишком много запросов. Подожди минуту."},
                status_code=429,
            )
        bucket.append(now)
        return await call_next(request)