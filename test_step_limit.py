# filename: test_step_limit.py
"""Юнит-тесты для лимита уточняющих шагов (ask_clarification) в ZoanEngine."""

from __future__ import annotations

import asyncio
import json

from bot_engine import ZoanEngine
from storage import (
    InMemoryApartmentRepository,
    InMemoryFaqRepository,
    InMemoryRecordRepository,
    InMemorySessionStore,
)
from tools import RentalTools


class AlwaysClarifyLLM:
    """Заглушка LLM, которая всегда возвращает ask_clarification."""

    async def complete(self, messages: list[dict[str, str]]) -> str:
        return json.dumps(
            {
                "action": "ask_clarification",
                "clarify_questions": ["Уточните даты заезда и выезда."],
                "reply": "Уточните, пожалуйста, даты заезда и выезда.",
            },
            ensure_ascii=False,
        )


def test_clarification_step_limit_triggers_manager_handover() -> None:
    async def scenario() -> None:
        tools = RentalTools(
            apartments_repo=InMemoryApartmentRepository(),
            faq_repo=InMemoryFaqRepository(),
            leads_repo=InMemoryRecordRepository(),
            escalations_repo=InMemoryRecordRepository(),
        )
        engine = ZoanEngine(
            llm=AlwaysClarifyLLM(),
            tools=tools,
            session_store=InMemorySessionStore(),
            max_clarification_steps=3,
        )

        # Первые 3 уточнения должны проходить как ask_clarification без передачи менеджеру
        for i in range(3):
            decision, handover = await engine.handle_message_with_handover("user1", f"сообщение {i}")
            assert decision.action == "ask_clarification"
            assert handover is None

        # 4-е уточнение превышает лимит (3) и передаёт чат менеджеру
        decision, handover = await engine.handle_message_with_handover("user1", "сообщение 4")
        assert decision.action == "escalate"
        assert decision.needs_human is True
        assert handover is not None
        assert handover.kind == "step_limit"

    asyncio.run(scenario())
