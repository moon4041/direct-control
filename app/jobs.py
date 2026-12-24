"""Фоновые задачи генерации.

Задача живёт в памяти сервера независимо от того, читает ли браузер поток
прямо сейчас. Это нужно, чтобы ответ НЕ замирал, когда вкладка уходит в фон
(браузер перестает читать соединение — а генерация продолжается), и чтобы
клиент мог переподключиться и получить пропущенные события по номеру.
"""

from __future__ import annotations

import asyncio
import time


class Job:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []  # (имя события, данные)
        self.done = False
        self.started = time.time()
        self.changed = asyncio.Event()

    def emit(self, event: str, data: dict) -> None:
        """Добавить событие в буфер и разбудить всех, кто его читает."""
        self.events.append((event, data))
        self.changed.set()

    def finish(self) -> None:
        """Генерация завершена (вызывается даже при ошибке).

        Если ответ оборвался без события "done" (например, модель упала),
        дописываем его — клиент всегда узнает, что генерация закончилась.
        """
        if self.done:
            return
        self.done = True
        if not self.events or self.events[-1][0] != "done":
            self.events.append(("done", {"model": ""}))
        self.changed.set()