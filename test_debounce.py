# filename: test_debounce.py
"""Юнит-тесты для MessageDebouncer."""

from __future__ import annotations

import asyncio

from debounce import MessageDebouncer


def test_debounce_batches_consecutive_messages() -> None:
    async def scenario() -> None:
        flushed: list[tuple[str, str, str]] = []

        async def on_flush(client_id: str, text: str, ctx: str) -> None:
            flushed.append((client_id, text, ctx))

        debouncer: MessageDebouncer[str] = MessageDebouncer(delay_seconds=0.05, on_flush=on_flush)
        await debouncer.add_message("user1", "Привет", "msg1")
        await debouncer.add_message("user1", "Ищу квартиру", "msg2")
        await debouncer.add_message("user1", "на 2 дня", "msg3")

        assert flushed == []
        await asyncio.sleep(0.08)

        assert flushed == [("user1", "Привет\nИщу квартиру\nна 2 дня", "msg3")]
        await debouncer.close()

    asyncio.run(scenario())


def test_debounce_separates_different_users() -> None:
    async def scenario() -> None:
        flushed: list[tuple[str, str, str]] = []

        async def on_flush(client_id: str, text: str, ctx: str) -> None:
            flushed.append((client_id, text, ctx))

        debouncer: MessageDebouncer[str] = MessageDebouncer(delay_seconds=0.05, on_flush=on_flush)
        await debouncer.add_message("user1", "Привет", "u1_1")
        await debouncer.add_message("user2", "Здравствуйте", "u2_1")
        await debouncer.add_message("user1", "Сколько стоит?", "u1_2")

        await asyncio.sleep(0.08)

        assert set(flushed) == {
            ("user1", "Привет\nСколько стоит?", "u1_2"),
            ("user2", "Здравствуйте", "u2_1"),
        }
        await debouncer.close()

    asyncio.run(scenario())


def test_debounce_zero_delay_flushes_immediately() -> None:
    async def scenario() -> None:
        flushed: list[tuple[str, str, str]] = []

        async def on_flush(client_id: str, text: str, ctx: str) -> None:
            flushed.append((client_id, text, ctx))

        debouncer: MessageDebouncer[str] = MessageDebouncer(delay_seconds=0.0, on_flush=on_flush)
        await debouncer.add_message("user1", "Привет", "msg1")
        assert flushed == [("user1", "Привет", "msg1")]
        await debouncer.close()

    asyncio.run(scenario())


def test_debounce_cancel_drops_pending_messages() -> None:
    async def scenario() -> None:
        flushed: list[tuple[str, str, str]] = []

        async def on_flush(client_id: str, text: str, ctx: str) -> None:
            flushed.append((client_id, text, ctx))

        debouncer: MessageDebouncer[str] = MessageDebouncer(delay_seconds=0.05, on_flush=on_flush)
        await debouncer.add_message("user1", "Привет", "msg1")
        debouncer.cancel("user1")

        await asyncio.sleep(0.08)
        assert flushed == []
        await debouncer.close()

    asyncio.run(scenario())
