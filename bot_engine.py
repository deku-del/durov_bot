# filename: bot_engine.py
"""Оркестратор диалога ZoanEngine: работа с Gemini или MockAgent."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from llm_clients import LLMClientProtocol
from mock_agent import MockAgent, format_apartments_reply, format_nights
from prompt import SYSTEM_PROMPT
from schemas import CONTEXT_PARAMETER_KEYS, TOOL_ACTIONS, AgentDecision
from storage import InMemorySessionStore, SessionStore, maybe_await
from tools import RentalTools

logger = logging.getLogger(__name__)


def current_date_in_timezone(timezone_name: str = "Europe/Moscow") -> date:
    """Возвращает текущую дату в часовом поясе пользователя с безопасным fallback."""
    try:
        return datetime.now(ZoneInfo(timezone_name)).date()
    except ZoneInfoNotFoundError:
        if timezone_name == "Europe/Moscow":
            return datetime.now(timezone(timedelta(hours=3))).date()
        return datetime.now(timezone.utc).date()


@dataclass
class UserSession:
    messages: list[dict[str, str]] = field(default_factory=list)
    last_parameters: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "messages": self.messages,
            "last_parameters": self.last_parameters,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserSession:
        return cls(
            messages=list(data.get("messages") or []),
            last_parameters=dict(data.get("last_parameters") or {}),
        )


class ZoanEngine:
    """Управляет циклом диалога: сообщение -> AgentDecision -> ToolResult -> финальный ответ."""

    def __init__(
        self,
        llm: LLMClientProtocol,
        tools: RentalTools,
        max_history: int = 20,
        max_tool_steps: int = 10,
        timezone_name: str = "Europe/Moscow",
        today_fn: Callable[[], date] | None = None,
        session_store: SessionStore | None = None,
        min_tool_confidence: float = 0.65,
        use_mock_agent: bool = False,
        fast_tool_reply: bool = False,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._max_history = max_history
        self._max_tool_steps = max_tool_steps
        self._timezone_name = timezone_name
        self._today_fn = today_fn
        self._session_store: SessionStore = session_store or InMemorySessionStore()
        self._min_tool_confidence = min_tool_confidence
        self._use_mock_agent = use_mock_agent
        self._fast_tool_reply = fast_tool_reply
        self._user_locks: dict[str, asyncio.Lock] = {}
        self._mock_agent = MockAgent(today_fn=self._today_fn) if use_mock_agent else None

    def _get_lock(self, user_id: int | str) -> asyncio.Lock:
        key = str(user_id)
        lock = self._user_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._user_locks[key] = lock
        return lock

    async def areset_session(self, user_id: int | str) -> None:
        async with self._get_lock(user_id):
            await maybe_await(self._session_store.delete(user_id))

    async def _load_session(self, user_id: int | str) -> UserSession:
        raw = await maybe_await(self._session_store.get(user_id))
        return UserSession.from_dict(raw) if raw else UserSession()

    async def _save_session(self, user_id: int | str, session: UserSession) -> None:
        await maybe_await(self._session_store.save(user_id, session.to_dict()))

    async def handle_message(self, user_id: int | str, text: str) -> AgentDecision:
        safe_text = self._sanitize_user_text(text)
        if not safe_text.strip():
            return AgentDecision(
                action="ask_clarification",
                reply="Подскажите, пожалуйста, какая квартира или даты вас интересуют?",
                clarify_questions=["Какая квартира или параметры подбора вас интересуют?"],
                missing_parameters=["apartment_id", "check_in", "check_out"],
                confidence=1.0,
            )

        async with self._get_lock(user_id):
            session = await self._load_session(user_id)
            session.messages.append({"role": "user", "content": safe_text})
            self._trim_history(session)
            seen_actions: set[tuple[str, str]] = set()

            for _ in range(self._max_tool_steps):
                decision = await self._ask_llm(session)
                if decision is None:
                    await self._save_session(user_id, session)
                    return AgentDecision(
                        action="ask_clarification",
                        reply="Извините, произошла временная ошибка. Попробуйте повторить запрос чуть позже.",
                        clarify_questions=["Повторите, пожалуйста, ваш запрос."],
                        confidence=0.0,
                    )

                session.last_parameters = self._merge_parameters(
                    session.last_parameters,
                    decision.model_dump(mode="json"),
                )
                decision = self._sanitize_decision_reply(decision)

                if decision.action == "escalate":
                    try:
                        await self._tools.aexecute(decision, user_id=user_id)
                    except Exception:
                        logger.exception("Не удалось сохранить эскалацию для пользователя %s", user_id)
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision

                if decision.action in TOOL_ACTIONS and decision.confidence < self._min_tool_confidence:
                    questions = decision.clarify_questions or [
                        "Уточните, пожалуйста, номер квартиры, даты заезда и выезда или количество гостей."
                    ]
                    decision = decision.model_copy(
                        update={
                            "action": "ask_clarification",
                            "clarify_questions": questions,
                            "reply": decision.reply.strip() or " ".join(questions),
                        }
                    )

                if decision.action == "ask_clarification":
                    session.messages.append({"role": "assistant", "content": self._compact_decision_json(decision)})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision

                action_key = (
                    decision.action,
                    json.dumps(decision.action_payload(), sort_keys=True, ensure_ascii=False),
                )
                if action_key in seen_actions:
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    session.messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"[TOOL_RESULT action={decision.action}]\n"
                                '{"ok": false, "error": "duplicate_action", '
                                '"hint": "Это действие уже выполнялось с теми же параметрами. Верни ask_clarification с итоговым ответом пользователю."}'
                            ),
                        }
                    )
                    self._trim_history(session)
                    continue
                seen_actions.add(action_key)

                session.messages.append({"role": "assistant", "content": self._compact_decision_json(decision)})
                try:
                    tool_result = await self._tools.aexecute(decision, user_id=user_id)
                except (ValidationError, KeyError, ValueError) as exc:
                    logger.warning("Ошибка параметров действия (%s): %s", decision.action, exc)
                    tool_result = {"ok": False, "error": "invalid_action_parameters"}
                except Exception:
                    logger.exception("Сбой выполнения действия (%s)", decision.action)
                    tool_result = {"ok": False, "error": "internal_tool_error"}

                session.messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[TOOL_RESULT action={decision.action}]\n"
                            f"{json.dumps(tool_result, ensure_ascii=False, default=str)}"
                        ),
                    }
                )
                self._trim_history(session)

                # В быстром режиме для LLM формируем ответ по шаблону сразу, без второго вызова API.
                # Для MockAgent не прерываем цикл, чтобы работала цепочка check_availability -> calculate_price.
                if self._fast_tool_reply and not self._use_mock_agent:
                    fast_decision = self._format_fast_tool_reply(decision.action, tool_result)
                    if fast_decision is not None:
                        session.messages.append({"role": "assistant", "content": self._compact_decision_json(fast_decision)})
                        self._trim_history(session)
                        await self._save_session(user_id, session)
                        return fast_decision

            escalation = AgentDecision(
                action="escalate",
                reply="Не удалось завершить обработку запроса автоматически. Передаю диалог оператору — он поможет вам в ближайшее время.",
                reason="Превышен лимит шагов",
                urgency="normal",
                summary=f"Превышен лимит шагов ({self._max_tool_steps}) при обработке запроса: {safe_text[:150]}",
                confidence=0.2,
                needs_human=True,
            )
            try:
                await self._tools.aexecute(escalation, user_id=user_id)
            except Exception:
                logger.exception("Не удалось сохранить эскалацию при превышении лимита шагов для %s", user_id)
            session.messages.append({"role": "assistant", "content": self._compact_decision_json(escalation)})
            self._trim_history(session)
            await self._save_session(user_id, session)
            return escalation

    async def _ask_llm(self, session: UserSession) -> AgentDecision | None:
        if self._use_mock_agent:
            return await self._get_decision_from_mock(session)

        today = self._today_fn() if self._today_fn else current_date_in_timezone(self._timezone_name)
        service_lines = [
            "# СЛУЖЕБНЫЙ КОНТЕКСТ",
            f"Текущая дата: {today.isoformat()}.",
            f"Часовой пояс пользователя: {self._timezone_name}.",
        ]
        if session.last_parameters:
            active_params = {
                k: v for k, v in session.last_parameters.items() if v is not None and v != []
            }
            if active_params:
                service_lines.append(
                    "[ТЕКУЩИЕ ПАРАМЕТРЫ ДИАЛОГА]\n"
                    + json.dumps(active_params, ensure_ascii=False)
                )

        system_content = SYSTEM_PROMPT + "\n\n" + "\n".join(service_lines)
        messages = [{"role": "system", "content": system_content}, *session.messages]

        try:
            raw = await self._llm.complete(messages)
        except Exception:
            logger.exception("Ошибка запроса к LLM")
            return None

        parsed = self._parse_decision(raw)
        if parsed is not None:
            return parsed

        logger.warning("Невалидный JSON от LLM, выполняем один повторный запрос")
        try:
            retry_messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "[SYSTEM_RETRY] Предыдущий ответ не прошёл валидацию JSON. Верни строго валидный плоский JSON по схеме AgentDecision без markdown и лишнего текста.",
                },
            ]
            raw_retry = await self._llm.complete(retry_messages)
            return self._parse_decision(raw_retry)
        except Exception:
            logger.exception("Повторный запрос к LLM завершился ошибкой")
            return None

    async def _get_decision_from_mock(self, session: UserSession) -> AgentDecision | None:
        assert self._mock_agent is not None
        context: dict[str, Any] = {"last_parameters": session.last_parameters}

        if session.messages and session.messages[-1]["role"] == "user":
            content = session.messages[-1]["content"]
            if content.startswith("[TOOL_RESULT"):
                match = re.search(r"\[TOOL_RESULT action=(\w+)\]\n(.+)", content, re.DOTALL)
                if match:
                    context["last_tool_result"] = {
                        "name": match.group(1),
                        "data": json.loads(match.group(2)),
                    }

        last_user_text = ""
        for msg in reversed(session.messages):
            if msg["role"] == "user" and not msg["content"].startswith("[TOOL_RESULT"):
                last_user_text = msg["content"]
                break

        for msg in reversed(session.messages):
            if msg["role"] == "assistant":
                try:
                    context["last_assistant_decision"] = json.loads(msg["content"])
                except ValueError:
                    pass
                break

        try:
            return self._mock_agent.decide(last_user_text, context)
        except Exception as exc:
            logger.error("Ошибка MockAgent: %s", exc)
            return None

    @staticmethod
    def _compact_decision_json(decision: AgentDecision) -> str:
        """Сжимает JSON решения для истории, убирая пустые null/[] поля."""
        compact = {
            k: v
            for k, v in decision.model_dump(mode="json").items()
            if v is not None and v != []
        }
        return json.dumps(compact, ensure_ascii=False)

    @staticmethod
    def _format_fast_tool_reply(action: str, data: dict[str, Any]) -> AgentDecision | None:
        """Мгновенно формирует ответ по шаблону из ToolResult (экономит второй вызов LLM)."""
        if not data.get("ok"):
            return None
        if action == "check_availability":
            if "apartments" in data:
                return format_apartments_reply(data)
            if data.get("available"):
                addr_text = f" (адрес: {data['address']})" if data.get("address") else ""
                return AgentDecision(
                    action="ask_clarification",
                    reply=(
                        f"Отличные новости! Квартира {data.get('title') or data.get('apartment_id')}{addr_text} свободна "
                        f"с {data.get('check_in')} по {data.get('check_out')}. "
                        "Хотите рассчитать полную стоимость? Например, напишите: «Рассчитай стоимость для 2 гостей»."
                    ),
                    clarify_questions=["Рассчитать полную стоимость проживания?"],
                    confidence=0.95,
                )
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"К сожалению, квартира {data.get('title') or data.get('apartment_id')} занята на выбранные даты. "
                    "Могу проверить другие даты или передать заявку менеджеру — например, напишите: "
                    "«Проверь на 20–24 июня» или «Оставь заявку менеджеру»."
                ),
                clarify_questions=["Проверить другие даты или оставить заявку менеджеру?"],
                confidence=0.95,
            )
        if action == "calculate_price":
            nights_text = format_nights(int(data.get("nights") or 0))
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"Для {data.get('title') or data.get('apartment_id')} на {nights_text} "
                    f"стоимость составляет {data.get('total_price')} ₽ "
                    f"(уборка {data.get('cleaning_fee', 0)} ₽). Залог: {data.get('deposit', 0)} ₽ (возвращается при выезде). "
                    "Если всё подходит, напишите: «Оставь заявку менеджеру» и при желании укажите телефон."
                ),
                clarify_questions=["Оставить заявку менеджеру?"],
                confidence=0.95,
            )
        if action == "search_faq" and data.get("found"):
            return AgentDecision(
                action="ask_clarification",
                reply=str(data.get("answer") or "Уточните детали у менеджера."),
                clarify_questions=["Есть ли ещё вопросы по проживанию?"],
                confidence=0.92,
            )
        if action == "create_lead":
            return AgentDecision(
                action="ask_clarification",
                reply="Заявка передана менеджеру. Он свяжется с вами для подтверждения деталей.",
                clarify_questions=["Чем ещё могу помочь?"],
                confidence=0.95,
            )
        return None

    @staticmethod
    def _merge_parameters(prev: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
        merged = dict(prev)
        for key in CONTEXT_PARAMETER_KEYS:
            value = incoming.get(key)
            if isinstance(value, list):
                if value:
                    merged[key] = value
            elif value is not None:
                merged[key] = value
        return merged

    @staticmethod
    def _sanitize_decision_reply(decision: AgentDecision) -> AgentDecision:
        leaked_tokens = (
            "internal_tool_error",
            "invalid_action_parameters",
            "apartment_unavailable_for_dates",
            "apartment_not_found",
            "check_in_in_the_past",
            "too_many_guests",
            "Traceback (most recent call last)",
        )
        if decision.reply and any(tok in decision.reply for tok in leaked_tokens):
            return decision.model_copy(
                update={
                    "reply": (
                        "Не удалось выполнить действие с текущими параметрами. "
                        "Попробуйте уточнить даты или параметры, либо я передам вопрос оператору."
                    )
                }
            )
        return decision

    @staticmethod
    def _sanitize_user_text(text: str) -> str:
        return re.sub(r"\[TOOL_RESULT", "[USER_TOOL_RESULT", text, flags=re.IGNORECASE)

    @staticmethod
    def _parse_decision(raw: str) -> AgentDecision | None:
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(cleaned):
            if ch != "{":
                continue
            try:
                data, _ = decoder.raw_decode(cleaned, idx)
                if isinstance(data, dict):
                    return AgentDecision.model_validate(data)
            except (json.JSONDecodeError, ValidationError):
                continue
        return None

    def _trim_history(self, session: UserSession) -> None:
        if len(session.messages) > self._max_history:
            session.messages = session.messages[-self._max_history :]
        while session.messages and (
            session.messages[0]["role"] != "user"
            or session.messages[0]["content"].startswith("[TOOL_RESULT")
        ):
            session.messages.pop(0)
