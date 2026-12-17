# filename: bot_engine.py
"""Оркестратор диалога ZoanEngine: работа с Gemini или MockAgent."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from llm_clients import LLMClientProtocol
from mock_agent import MockAgent, format_apartment_label, format_apartments_reply, format_nights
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


HandoverKind = Literal["lead", "user_request", "step_limit", "model_error"]


@dataclass(slots=True)
class HandoverEvent:
    """Событие передачи диалога менеджеру с контекстом заявки или эскалации."""

    kind: HandoverKind
    user_id: str
    summary: str | None = None
    reason: str | None = None
    urgency: str | None = None
    lead_id: str | None = None
    ticket_id: str | None = None
    apartment_id: str | None = None
    apartment_title: str | None = None
    apartment_address: str | None = None
    district: str | None = None
    address: str | None = None
    check_in: str | None = None
    check_out: str | None = None
    guests: int | None = None
    budget_per_night: int | None = None
    phone: str | None = None
    name: str | None = None
    notes: str | None = None


@dataclass
class UserSession:
    messages: list[dict[str, str]] = field(default_factory=list)
    last_parameters: dict[str, Any] = field(default_factory=dict)
    clarification_count: int = 0
    updated_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "messages": self.messages,
            "last_parameters": self.last_parameters,
            "clarification_count": self.clarification_count,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserSession:
        raw_ts = data.get("updated_at")
        return cls(
            messages=list(data.get("messages") or []),
            last_parameters=dict(data.get("last_parameters") or {}),
            clarification_count=int(data.get("clarification_count") or 0),
            updated_at=float(raw_ts) if raw_ts is not None else None,
        )


class ZoanEngine:
    """Управляет циклом диалога: сообщение -> AgentDecision -> ToolResult -> финальный ответ."""

    def __init__(
        self,
        llm: LLMClientProtocol,
        tools: RentalTools,
        max_history: int = 20,
        max_tool_steps: int = 10,
        max_clarification_steps: int = 8,
        timezone_name: str = "Europe/Moscow",
        today_fn: Callable[[], date] | None = None,
        session_store: SessionStore | None = None,
        min_tool_confidence: float = 0.65,
        use_mock_agent: bool = False,
        fast_tool_reply: bool = False,
        session_ttl_seconds: int = 14400,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._max_history = max_history
        self._max_tool_steps = max_tool_steps
        self._max_clarification_steps = max_clarification_steps
        self._timezone_name = timezone_name
        self._today_fn = today_fn
        self._session_store: SessionStore = session_store or InMemorySessionStore()
        self._min_tool_confidence = min_tool_confidence
        self._use_mock_agent = use_mock_agent
        self._fast_tool_reply = fast_tool_reply
        self._session_ttl_seconds = session_ttl_seconds
        self._time_fn = time_fn or time.time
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
        if not raw:
            return UserSession(updated_at=self._time_fn())
        session = UserSession.from_dict(raw)
        if (
            self._session_ttl_seconds > 0
            and session.updated_at is not None
            and (self._time_fn() - session.updated_at) > self._session_ttl_seconds
        ):
            logger.info("Сессия пользователя %s истекла по TTL (%s сек), сбрасываем контекст", user_id, self._session_ttl_seconds)
            await maybe_await(self._session_store.delete(user_id))
            return UserSession(updated_at=self._time_fn())
        return session

    async def _save_session(self, user_id: int | str, session: UserSession) -> None:
        session.updated_at = self._time_fn()
        await maybe_await(self._session_store.save(user_id, session.to_dict()))

    async def handle_message(self, user_id: int | str, text: str) -> AgentDecision:
        decision, _ = await self.handle_message_with_handover(user_id, text)
        return decision

    async def handle_message_with_handover(
        self, user_id: int | str, text: str
    ) -> tuple[AgentDecision, HandoverEvent | None]:
        safe_text = self._sanitize_user_text(text)
        if not safe_text.strip():
            return (
                AgentDecision(
                    action="ask_clarification",
                    reply="Подскажите, пожалуйста, какая квартира или даты вас интересуют?",
                    clarify_questions=["Какая квартира или параметры подбора вас интересуют?"],
                    missing_parameters=["apartment_id", "check_in", "check_out"],
                    confidence=1.0,
                ),
                None,
            )

        async with self._get_lock(user_id):
            session = await self._load_session(user_id)
            session.messages.append({"role": "user", "content": safe_text})
            self._trim_history(session)
            seen_actions: set[tuple[str, str]] = set()
            pending_handover: HandoverEvent | None = None

            for _ in range(self._max_tool_steps):
                decision = await self._ask_llm(session)
                if decision is None:
                    escalation = AgentDecision(
                        action="escalate",
                        needs_human=True,
                        reason="Временная ошибка ИИ",
                        summary=f"Временная ошибка при обращении к ИИ для запроса: {safe_text[:150]}",
                        reply="Извините, произошла временная ошибка. Попробуйте повторить запрос чуть позже.",
                        clarify_questions=["Повторите, пожалуйста, ваш запрос."],
                        confidence=0.0,
                    )
                    handover = pending_handover or await self._build_handover_event(
                        "model_error",
                        user_id,
                        escalation,
                        session,
                    )
                    await self._save_session(user_id, session)
                    return escalation, handover

                session.last_parameters = self._merge_parameters(
                    session.last_parameters,
                    decision.model_dump(mode="json"),
                )
                decision = self._sanitize_decision_reply(decision)

                if decision.action == "escalate":
                    ticket_id: str | None = None
                    try:
                        esc_res = await self._tools.aexecute(decision, user_id=user_id)
                        ticket_id = esc_res.get("ticket_id")
                    except Exception:
                        logger.exception("Не удалось сохранить эскалацию для пользователя %s", user_id)
                    handover = pending_handover or await self._build_handover_event(
                        kind="user_request",
                        user_id=user_id,
                        decision=decision,
                        session=session,
                        ticket_id=ticket_id,
                    )
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision, handover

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
                    session.clarification_count += 1
                    if session.clarification_count > self._max_clarification_steps:
                        escalation = AgentDecision(
                            action="escalate",
                            needs_human=True,
                            reason="Превышен лимит уточнений",
                            summary=(
                                f"Превышен лимит уточняющих вопросов ({self._max_clarification_steps}) "
                                f"при обработке запроса: {safe_text[:150]}"
                            ),
                            reply=(
                                "Похоже, мне не удалось собрать все нужные детали автоматически. "
                                "Передаю ваш запрос менеджеру — он поможет вам в ближайшее время."
                            ),
                        )
                        handover = pending_handover or await self._build_handover_event(
                            "step_limit",
                            user_id,
                            escalation,
                            session,
                        )
                        session.messages.append({"role": "assistant", "content": self._compact_decision_json(escalation)})
                        self._trim_history(session)
                        await self._save_session(user_id, session)
                        return escalation, handover

                    session.messages.append({"role": "assistant", "content": self._compact_decision_json(decision)})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision, pending_handover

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

                if decision.action == "create_lead" and tool_result.get("ok"):
                    pending_handover = await self._build_handover_event(
                        kind="lead",
                        user_id=user_id,
                        decision=decision,
                        session=session,
                        lead_id=str(tool_result["lead_id"]) if tool_result.get("lead_id") else None,
                    )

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
                        return fast_decision, pending_handover

            escalation = AgentDecision(
                action="escalate",
                reply="Не удалось завершить обработку запроса автоматически. Передаю диалог оператору — он поможет вам в ближайшее время.",
                reason="Превышен лимит шагов",
                urgency="normal",
                summary=f"Превышен лимит шагов ({self._max_tool_steps}) при обработке запроса: {safe_text[:150]}",
                confidence=0.2,
                needs_human=True,
            )
            ticket_id = None
            try:
                esc_res = await self._tools.aexecute(escalation, user_id=user_id)
                ticket_id = esc_res.get("ticket_id")
            except Exception:
                logger.exception("Не удалось сохранить эскалацию при превышении лимита шагов для %s", user_id)
            handover = pending_handover or await self._build_handover_event(
                kind="step_limit",
                user_id=user_id,
                decision=escalation,
                session=session,
                ticket_id=ticket_id,
            )
            session.messages.append({"role": "assistant", "content": self._compact_decision_json(escalation)})
            self._trim_history(session)
            await self._save_session(user_id, session)
            return escalation, handover

    async def _build_handover_event(
        self,
        kind: HandoverKind,
        user_id: int | str,
        decision: AgentDecision,
        session: UserSession,
        lead_id: str | None = None,
        ticket_id: str | None = None,
    ) -> HandoverEvent:
        params = session.last_parameters
        apartment_id = decision.apartment_id or params.get("apartment_id")
        apartment_title: str | None = None
        apartment_address: str | None = None
        if apartment_id and self._tools.apartments_repo is not None:
            try:
                apt = await maybe_await(self._tools.apartments_repo.get_by_id(str(apartment_id)))
                if apt:
                    apartment_title = apt.get("title")
                    apartment_address = apt.get("address")
            except Exception:
                logger.warning("Не удалось получить детали квартиры %s для уведомления менеджера", apartment_id)

        raw_in = decision.check_in.isoformat() if decision.check_in else params.get("check_in")
        raw_out = decision.check_out.isoformat() if decision.check_out else params.get("check_out")
        return HandoverEvent(
            kind=kind,
            user_id=str(user_id),
            summary=decision.summary,
            reason=decision.reason,
            urgency=decision.urgency,
            lead_id=lead_id,
            ticket_id=ticket_id,
            apartment_id=str(apartment_id) if apartment_id else None,
            apartment_title=apartment_title,
            apartment_address=apartment_address,
            district=decision.district or params.get("district"),
            address=decision.address or params.get("address"),
            check_in=str(raw_in) if raw_in else None,
            check_out=str(raw_out) if raw_out else None,
            guests=decision.guests if decision.guests is not None else params.get("guests"),
            budget_per_night=(
                decision.budget_per_night
                if decision.budget_per_night is not None
                else params.get("budget_per_night")
            ),
            phone=decision.phone or params.get("phone"),
            name=decision.name or params.get("name"),
            notes=decision.notes or params.get("notes"),
        )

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
            if action in ("create_lead", "calculate_price") and data.get("error") in (
                "apartment_unavailable_for_dates",
                "booking_date_conflict",
            ):
                apt_label = format_apartment_label(data.get("apartment_id")) or str(data.get("title") or "Квартира")
                booked_until = data.get("booked_until")
                free_note = f" — она освободится {booked_until}" if booked_until else ""
                return AgentDecision(
                    action="ask_clarification",
                    reply=(
                        f"К сожалению, {apt_label} уже занята на выбранные даты{free_note}. "
                        "Выберите другие даты (например, с даты освобождения) или другую квартиру."
                    ),
                    clarify_questions=["Проверить другие даты или другую квартиру?"],
                    confidence=0.95,
                )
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
            title = data.get("title") or data.get("apartment_id")
            if data.get("reason"):
                return AgentDecision(
                    action="ask_clarification",
                    reply=(
                        f"К сожалению, квартира {title} не подходит на выбранные параметры: {data['reason']}. "
                        "Могу подобрать другой вариант или передать заявку менеджеру."
                    ),
                    clarify_questions=["Подобрать другой вариант или оставить заявку менеджеру?"],
                    confidence=0.95,
                )
            booked_until = data.get("booked_until")
            free_note = f" — она освободится {booked_until}" if booked_until else ""
            suggest_dates = (
                f"«Проверь с {booked_until}»"
                if booked_until
                else "«Проверь на 20–24 июня»"
            )
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"К сожалению, квартира {title} занята на выбранные даты{free_note}. "
                    f"Могу проверить другие даты или передать заявку менеджеру — например, напишите: "
                    f"{suggest_dates} или «Оставь заявку менеджеру»."
                ),
                clarify_questions=["Проверить другие даты или оставить заявку менеджеру?"],
                confidence=0.95,
            )
        if action == "calculate_price":
            nights_text = format_nights(int(data.get("nights") or 0))
            guests_val = data.get("guests")
            guests_text = f" для {guests_val} гостей" if guests_val else ""
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"Для {data.get('title') or data.get('apartment_id')} на {nights_text}{guests_text} "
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
