from __future__ import annotations

import json
import unittest

from pydantic import ValidationError

from bot_engine import ZoanEngine
from prompt import SYSTEM_PROMPT
from schemas import ZoanDecision
from tools import RentalTools


class FakeLLM:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        if not self._responses:
            raise RuntimeError("No more fake responses")
        return self._responses.pop(0)


class TestPromptAndSchemas(unittest.TestCase):
    def test_system_prompt_contains_required_sections(self) -> None:
        for marker in (
            "Ты — Zoan",
            "Обращайся к пользователю на «вы»",
            "search_apartments",
            "check_availability",
            "calculate_price",
            "search_faq",
            "create_lead",
            "escalate",
            "БЕЗОПАСНОСТЬ И PROMPT INJECTION",
        ):
            self.assertIn(marker, SYSTEM_PROMPT)

    def test_rejects_unknown_tool(self) -> None:
        with self.assertRaises(ValidationError):
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "reply": "",
                    "tool": {"name": "drop_database", "arguments": {}},
                }
            )

    def test_rejects_extra_tool_arguments(self) -> None:
        with self.assertRaises(ValidationError):
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "reply": "",
                    "tool": {
                        "name": "search_apartments",
                        "arguments": {"city": "Москва", "sql_inject": "1=1"},
                    },
                }
            )

    def test_rejects_invalid_dates(self) -> None:
        with self.assertRaises(ValidationError):
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "reply": "",
                    "tool": {
                        "name": "check_availability",
                        "arguments": {
                            "apartment_id": "apt-vlk-01",
                            "check_in": "2026-12-15",
                            "check_out": "2026-12-12",
                        },
                    },
                }
            )

    def test_coerces_null_lists_and_reply(self) -> None:
        decision = ZoanDecision.model_validate(
            {
                "action": "answer",
                "reply": None,
                "clarify_questions": None,
                "tool": None,
                "extracted_parameters": {
                    "city": "Москва",
                    "districts": None,
                    "amenities": None,
                },
            }
        )
        self.assertEqual(decision.reply, "")
        self.assertEqual(decision.clarify_questions, [])
        self.assertEqual(decision.extracted_parameters.amenities, [])


class TestTools(unittest.TestCase):
    def test_search_with_amenity_aliases_and_availability(self) -> None:
        tools = RentalTools()
        search_res = tools.execute(
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "tool": {
                        "name": "search_apartments",
                        "arguments": {"city": "Владикавказ", "amenities": ["вайфай", "кухня"]},
                    },
                }
            ).tool,  # type: ignore[arg-type]
            user_id=1,
        )
        self.assertTrue(search_res["ok"])
        self.assertEqual(search_res["count"], 2)

        # apt-vlk-01 занята 2026-12-10..2026-12-13; выезд 2026-12-10 допустим
        avail_edge = tools.execute(
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "tool": {
                        "name": "check_availability",
                        "arguments": {
                            "apartment_id": "apt-vlk-01",
                            "check_in": "2026-12-08",
                            "check_out": "2026-12-10",
                        },
                    },
                }
            ).tool,  # type: ignore[arg-type]
            user_id=1,
        )
        self.assertTrue(avail_edge["available"])

        avail_busy = tools.execute(
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "tool": {
                        "name": "check_availability",
                        "arguments": {
                            "apartment_id": "apt-vlk-01",
                            "check_in": "2026-12-11",
                            "check_out": "2026-12-12",
                        },
                    },
                }
            ).tool,  # type: ignore[arg-type]
            user_id=1,
        )
        self.assertFalse(avail_busy["available"])

    def test_price_and_lead_tools(self) -> None:
        tools = RentalTools()
        price_res = tools.execute(
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "tool": {
                        "name": "calculate_price",
                        "arguments": {
                            "apartment_id": "apt-vlk-01",
                            "check_in": "2026-12-15",
                            "check_out": "2026-12-18",
                            "guests": 2,
                            "promo_code": "ZOAN10",
                        },
                    },
                }
            ).tool,  # type: ignore[arg-type]
            user_id=1,
        )
        self.assertTrue(price_res["ok"])
        self.assertEqual(price_res["nights"], 3)
        self.assertEqual(price_res["total_price"], int(3 * 4200 * 0.9))

        lead_res = tools.execute(
            ZoanDecision.model_validate(
                {
                    "action": "toolcall",
                    "tool": {
                        "name": "create_lead",
                        "arguments": {"summary": "Москва, 2 гостя, до 8000 ₽/ночь"},
                    },
                }
            ).tool,  # type: ignore[arg-type]
            user_id=999,
        )
        self.assertTrue(lead_res["ok"])
        self.assertEqual(tools.leads[0]["user_id"], "999")


class TestZoanEngine(unittest.IsolatedAsyncioTestCase):
    async def test_multiturn_clarify_then_toolcall_then_answer(self) -> None:
        clarify_json = json.dumps(
            {
                "action": "clarify",
                "reply": "В каком городе ищете квартиру и на какие даты?",
                "clarify_questions": [
                    "В каком городе или районе ищете квартиру?",
                    "На какие даты планируете заезд и выезд?",
                ],
                "tool": None,
                "confidence": 0.6,
                "needs_human": False,
            },
            ensure_ascii=False,
        )
        toolcall_json = json.dumps(
            {
                "action": "toolcall",
                "reply": "",
                "clarify_questions": [],
                "tool": {"name": "search_apartments", "arguments": {"city": "Владикавказ"}},
                "extracted_parameters": {"city": "Владикавказ"},
                "confidence": 0.95,
                "needs_human": False,
            },
            ensure_ascii=False,
        )
        final_answer_json = json.dumps(
            {
                "action": "answer",
                "reply": "Нашла 2 варианта во Владикавказе. Какой проверить на ваши даты?",
                "clarify_questions": [],
                "tool": None,
                "extracted_parameters": {"city": "Владикавказ"},
                "confidence": 0.95,
                "needs_human": False,
            },
            ensure_ascii=False,
        )

        llm = FakeLLM([clarify_json, toolcall_json, final_answer_json])
        tools = RentalTools()
        engine = ZoanEngine(llm=llm, tools=tools)

        d1 = await engine.handle_message(42, "хочу снять квартиру")
        self.assertEqual(d1.action, "clarify")

        d2 = await engine.handle_message(42, "во Владикавказе")
        self.assertEqual(d2.action, "answer")
        self.assertIn("Владикавказе", d2.reply)
        self.assertIn("[TOOL_RESULT name=search_apartments]", llm.calls[2][-1]["content"])

    async def test_retry_on_malformed_json(self) -> None:
        valid_json = json.dumps(
            {
                "action": "answer",
                "reply": "Подскажите, пожалуйста, на какие даты нужна квартира?",
                "tool": None,
                "confidence": 0.8,
                "needs_human": False,
            },
            ensure_ascii=False,
        )
        llm = FakeLLM(["невалидный ответ без json", valid_json])
        engine = ZoanEngine(llm=llm, tools=RentalTools())

        decision = await engine.handle_message(10, "нужна квартира")
        self.assertEqual(decision.action, "answer")
        self.assertEqual(len(llm.calls), 2)

    async def test_escalate_records_ticket(self) -> None:
        escalate_json = json.dumps(
            {
                "action": "escalate",
                "reply": "Понимаю, это срочно. Передаю запрос оператору.",
                "clarify_questions": [],
                "tool": {
                    "name": "escalate",
                    "arguments": {"reason": "Нет горячей воды", "urgency": "high"},
                },
                "confidence": 0.99,
                "needs_human": True,
            },
            ensure_ascii=False,
        )
        llm = FakeLLM([escalate_json])
        tools = RentalTools()
        engine = ZoanEngine(llm=llm, tools=tools)

        decision = await engine.handle_message(77, "В квартире нет горячей воды")
        self.assertEqual(decision.action, "escalate")
        self.assertTrue(decision.needs_human)
        self.assertEqual(len(tools.escalations), 1)
        self.assertEqual(tools.escalations[0]["user_id"], "77")


if __name__ == "__main__":
    unittest.main()
