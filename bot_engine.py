"""Оркестратор диалога ZoanEngine под плоский контракт AgentDecision (6 действий)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openai import BadRequestError
from pydantic import ValidationError

from prompt import SYSTEM_PROMPT
from schemas import CONTEXT_PARAMETER_KEYS, TOOL_ACTIONS, AgentDecision
from storage import InMemorySessionStore, SessionStore, maybe_await
from tools import RentalTools

logger = logging.getLogger(__name__)


class ChatCompletionsProtocol(Protocol):
    async def complete(self, messages: list[dict[str, str]]) -> str: ...


class OpenAICompatibleClient:
    """Тонкая обёртка над AsyncOpenAI для простого переключения между провайдерами."""

    def __init__(self, client: Any, model: str, temperature: float = 0.2) -> None:
        self._client = client
        self._model = model
        self._temperature = temperature

    async def complete(self, messages: list[dict[str, str]]) -> str:
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=self._temperature,
                response_format={"type": "json_object"},
            )
        except BadRequestError:
            logger.info("Provider rejected response_format=json_object, retrying without it")
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=self._temperature,
            )

        if not response.choices:
            return ""
        return response.choices[0].message.content or ""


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
    def __init__(
        self,
        llm: ChatCompletionsProtocol,
        tools: RentalTools,
        max_history: int = 20,
        max_tool_steps: int = 3,
        timezone_name: str = "Europe/Moscow",
        today_fn: Callable[[], date] | None = None,
        session_store: SessionStore | None = None,
        min_tool_confidence: float = 0.65,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._max_history = max_history
        self._max_tool_steps = max_tool_steps
        self._timezone_name = timezone_name
        self._today_fn = today_fn
        self._session_store: SessionStore = session_store or InMemorySessionStore()
        self._min_tool_confidence = min_tool_confidence
        self._user_locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, user_id: int | str) -> asyncio.Lock:
        key = str(user_id)
        lock = self._user_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._user_locks[key] = lock
        return lock

    def reset_session(self, user_id: int | str) -> None:
        res = self._session_store.delete(user_id)
        if res is not None:
            raise TypeError("Use await areset_session() with async SessionStore")

    async def areset_session(self, user_id: int | str) -> None:
        async with self._get_lock(user_id):
            await maybe_await(self._session_store.delete(user_id))

    async def _load_session(self, user_id: int | str) -> UserSession:
        raw = await maybe_await(self._session_store.get(user_id))
        return UserSession.from_dict(raw) if raw else UserSession()

    async def _save_session(self, user_id: int | str, session: UserSession) -> None:
        await maybe_await(self._session_store.save(user_id, session.to_dict()))

    async def handle_message(self, user_id: int | str, text: str) -> AgentDecision:
        """Обрабатывает сообщение пользователя через цикл AgentDecision -> ToolResult -> ответ."""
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

                # Эскалация: регистрируем тикет и завершаем шаг.
                if decision.action == "escalate":
                    try:
                        await self._tools.aexecute(decision, user_id=user_id)
                    except Exception:
                        logger.exception("Failed to record escalation for user %s", user_id)
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision

                # Порог уверенности: при confidence < 0.65 не вызываем действие наугад.
                if (
                    decision.action in TOOL_ACTIONS
                    and decision.confidence < self._min_tool_confidence
                ):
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

                # Текстовый ответ / уточнение: завершаем ход.
                if decision.action == "ask_clarification":
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision

                # Защита от повторного вызова того же действия с теми же параметрами.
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

                session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                try:
                    tool_result = await self._tools.aexecute(decision, user_id=user_id)
                except (ValidationError, KeyError, ValueError) as exc:
                    logger.warning("Action execution error (%s): %s", decision.action, exc)
                    tool_result = {"ok": False, "error": "invalid_action_parameters"}
                except Exception:
                    logger.exception("Unexpected action failure (%s)", decision.action)
                    tool_result = {"ok": False, "error": "internal_tool_error"}

                session.messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[TOOL_RESULT action={decision.action}]\n"
                            f"{json.dumps(tool_result, ensure_ascii=False)}"
                        ),
                    }
                )
                self._trim_history(session)

            await self._save_session(user_id, session)
            return AgentDecision(
                action="ask_clarification",
                reply="Не удалось завершить обработку запроса. Пожалуйста, уточните детали или попросите соединить с оператором.",
                clarify_questions=["Уточните, пожалуйста, ваш запрос или попросите позвать оператора."],
                confidence=0.2,
            )

    async def _ask_llm(self, session: UserSession) -> AgentDecision | None:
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
            logger.exception("LLM request failed")
            return None

        parsed = self._parse_decision(raw)
        if parsed is not None:
            return parsed

        logger.warning("Invalid JSON from LLM, retrying once")
        try:
            retry_messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "Верни строго валидный плоский JSON по схеме AgentDecision без markdown и лишнего текста.",
                },
            ]
            raw_retry = await self._llm.complete(retry_messages)
            return self._parse_decision(raw_retry)
        except Exception:
            logger.exception("LLM retry failed")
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
