# filename: debounce.py
"""Дебаунс входящих сообщений пользователя перед отправкой запроса к ИИ."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar

logger = logging.getLogger(__name__)

TContext = TypeVar("TContext")


class MessageDebouncer(Generic[TContext]):
    """Буферизует подряд идущие сообщения пользователя и вызывает обработчик после паузы."""

    def __init__(
        self,
        delay_seconds: float,
        on_flush: Callable[[str, str, TContext], Awaitable[None]],
    ) -> None:
        self._delay_seconds = max(0.0, delay_seconds)
        self._on_flush = on_flush
        self._buffers: dict[str, list[str]] = {}
        self._contexts: dict[str, TContext] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    @property
    def delay_seconds(self) -> float:
        return self._delay_seconds

    async def add_message(self, client_id: str, text: str, context: TContext) -> None:
        """Добавляет сообщение в буфер и (пере)запускает таймер отправки."""
        if self._delay_seconds <= 0:
            await self._on_flush(client_id, text, context)
            return

        self._buffers.setdefault(client_id, []).append(text)
        self._contexts[client_id] = context

        existing_task = self._tasks.pop(client_id, None)
        if existing_task is not None and not existing_task.done():
            existing_task.cancel()

        self._tasks[client_id] = asyncio.create_task(
            self._delayed_flush(client_id),
            name=f"debounce-{client_id}",
        )

    async def _delayed_flush(self, client_id: str) -> None:
        try:
            await asyncio.sleep(self._delay_seconds)
        except asyncio.CancelledError:
            return

        texts = self._buffers.pop(client_id, [])
        context = self._contexts.pop(client_id, None)
        self._tasks.pop(client_id, None)

        if not texts or context is None:
            return

        combined_text = "\n".join(texts)
        try:
            await self._on_flush(client_id, combined_text, context)
        except Exception:
            logger.exception("Ошибка при обработке объединённых сообщений для client_id=%s", client_id)

    def cancel(self, client_id: str) -> None:
        """Отменяет отложенную отправку и очищает буфер для указанного клиента."""
        self._buffers.pop(client_id, None)
        self._contexts.pop(client_id, None)
        task = self._tasks.pop(client_id, None)
        if task is not None and not task.done():
            task.cancel()

    async def close(self) -> None:
        """Отменяет все активные таймеры при завершении работы."""
        tasks = list(self._tasks.values())
        self._tasks.clear()
        self._buffers.clear()
        self._contexts.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
