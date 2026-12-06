"""Движок диалога ZoanEngine: управление контекстом, запросы к LLM и цикл toolcall."""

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
from schemas import ZoanDecision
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
        # Низкая temperature уменьшает вариативность и снижает риск невалидного JSON.
        self._temperature = temperature

    async def complete(self, messages: list[dict[str, str]]) -> str:
        # Принудительный json_object режим защищает от лишнего текста вокруг JSON.
        # Если провайдер его не поддерживает (BadRequestError), делаем fallback без него.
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
    last_search_results: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "messages": self.messages,
            "last_parameters": self.last_parameters,
            "last_search_results": self.last_search_results,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserSession:
        return cls(
            messages=list(data.get("messages") or []),
            last_parameters=dict(data.get("last_parameters") or {}),
            last_search_results=list(data.get("last_search_results") or []),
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
        allow_search_apartments: bool = True,
    ) -> None:
        self._llm = llm
        self._tools = tools
        # Ограничиваем историю и число шагов toolcall на одно сообщение: это сдерживает
        # расход токенов и защищает от бесконечного цикла вызовов инструментов.
        self._max_history = max_history
        self._max_tool_steps = max_tool_steps
        self._timezone_name = timezone_name
        self._today_fn = today_fn
        self._session_store: SessionStore = session_store or InMemorySessionStore()
        self._min_tool_confidence = min_tool_confidence
        self._allow_search_apartments = allow_search_apartments
        # Лок на уровне user_id защищает от гонки, если пользователь прислал два
        # сообщения подряд до завершения ответа на первое.
        self._user_locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, user_id: int | str) -> asyncio.Lock:
        key = str(user_id)
        lock = self._user_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._user_locks[key] = lock
        return lock

    def reset_session(self, user_id: int | str) -> None:
        """Синхронный сброс сессии (для совместимости с простыми sync-вызовами)."""
        res = self._session_store.delete(user_id)
        if res is not None:
            raise TypeError("Use await areset_session() with async SessionStore")

    async def areset_session(self, user_id: int | str) -> None:
        """Асинхронный сброс сессии пользователя (поддерживает и sync, и async БД)."""
        async with self._get_lock(user_id):
            await maybe_await(self._session_store.delete(user_id))

    async def _load_session(self, user_id: int | str) -> UserSession:
        raw = await maybe_await(self._session_store.get(user_id))
        return UserSession.from_dict(raw) if raw else UserSession()

    async def _save_session(self, user_id: int | str, session: UserSession) -> None:
        await maybe_await(self._session_store.save(user_id, session.to_dict()))

    async def handle_message(self, user_id: int | str, text: str) -> ZoanDecision:
        """Обрабатывает входящее сообщение пользователя до финального ответа (answer/clarify/escalate)."""
        safe_text = self._sanitize_user_text(text)
        if not safe_text.strip():
            return ZoanDecision(
                action="ask_clarification",
                reply="Напишите, пожалуйста, в каком городе вы ищете квартиру и на какие даты.",
                clarify_questions=["В каком городе или районе ищете квартиру?"],
                confidence=1.0,
            )

        async with self._get_lock(user_id):
            session = await self._load_session(user_id)
            session.messages.append({"role": "user", "content": safe_text})
            self._trim_history(session)
            seen_tool_calls: set[tuple[str, str]] = set()

            for _ in range(self._max_tool_steps):
                decision = await self._ask_llm(session)
                if decision is None:
                    await self._save_session(user_id, session)
                    return ZoanDecision(
                        action="answer",
                        reply="Извините, произошла временная ошибка. Попробуйте повторить запрос чуть позже.",
                        confidence=0.0,
                    )

                # Аккуратно объединяем параметры диалога, чтобы уточнение вроде «а можно до 7000?»
                # обновляло только бюджет, не затирая ранее указанные город, даты и гостей.
                prev_params = dict(session.last_parameters)
                session.last_parameters = self._merge_parameters(
                    prev_params,
                    decision.extracted_parameters.model_dump(),
                )
                # Если изменились параметры поиска (даты, город, гости, бюджет, удобства),
                # старый список вариантов устарел и ссылки «первый/второй вариант» запрещены.
                if self._search_params_changed(prev_params, session.last_parameters):
                    session.last_search_results = []
                decision = self._sanitize_decision_reply(decision)

                # При эскалации сразу регистрируем тикет в RentalTools и отдаём ответ пользователю.
                if decision.action == "escalate" and decision.tool is not None:
                    try:
                        await self._tools.aexecute(decision.tool, user_id=user_id)
                    except Exception:
                        # Ошибка записи тикета не должна срывать ответ пользователю.
                        logger.exception("Failed to record escalation for user %s", user_id)
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision

                # Порог уверенности: при confidence < 0.65 не выполняем toolcall наугад,
                # а переводим шаг в уточняющий вопрос пользователю.
                if (
                    decision.action == "toolcall"
                    and decision.confidence < self._min_tool_confidence
                ):
                    questions = decision.clarify_questions or [
                        "Уточните, пожалуйста, город, даты заезда и выезда или номер варианта."
                    ]
                    decision = decision.model_copy(
                        update={
                            "action": "ask_clarification",
                            "tool": None,
                            "clarify_questions": questions,
                            "reply": decision.reply.strip() or " ".join(questions),
                        }
                    )

                # Если инструмент не требуется (answer или ask_clarification), цикл завершается.
                if decision.action != "toolcall" or decision.tool is None:
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    self._trim_history(session)
                    await self._save_session(user_id, session)
                    return decision

                # Защита от повторного вызова того же инструмента с теми же аргументами.
                call_key = (
                    decision.tool.name,
                    json.dumps(decision.tool.arguments, sort_keys=True, ensure_ascii=False),
                )
                if call_key in seen_tool_calls:
                    session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                    session.messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"[TOOL_RESULT name={decision.tool.name}]\n"
                                '{"ok": false, "error": "duplicate_tool_call", '
                                '"hint": "Инструмент уже вызывался с этими аргументами. Сформируй answer или ask_clarification."}'
                            ),
                        }
                    )
                    self._trim_history(session)
                    continue
                seen_tool_calls.add(call_key)

                # Фиксируем решение toolcall в истории, чтобы модель помнила, что именно она запросила.
                session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                if decision.tool.name == "search_apartments" and not self._allow_search_apartments:
                    logger.warning("Blocked search_apartments call: extension is disabled")
                    tool_result: dict[str, Any] = {
                        "ok": False,
                        "error": "search_apartments_unavailable",
                        "hint": "Инструмент search_apartments недоступен. Используй ask_clarification или create_lead.",
                    }
                else:
                    try:
                        tool_result = await self._tools.aexecute(decision.tool, user_id=user_id)
                    except (ValidationError, KeyError, ValueError) as exc:
                        # Технические детали ошибки пишем только в лог, а в LLM отдаём
                        # нейтральный код ошибки, чтобы стектрейс не утек пользователю.
                        logger.warning("Tool execution error (%s): %s", decision.tool.name, exc)
                        tool_result = {"ok": False, "error": "invalid_tool_arguments"}
                    except Exception:
                        logger.exception("Unexpected tool failure (%s)", decision.tool.name)
                        tool_result = {"ok": False, "error": "internal_tool_error"}

                # Сохраняем последний результат поиска, чтобы ссылки вроде «второй вариант»
                # однозначно сопоставлялись с ID даже при обрезке старых сообщений.
                if decision.tool.name == "search_apartments" and tool_result.get("ok"):
                    session.last_search_results = list(tool_result.get("apartments") or [])[:5]

                # Передаём результат инструмента как user-сообщение со специальным тегом,
                # чтобы оставаться совместимыми с любым OpenAI-совместимым API без native tool_calls.
                session.messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[TOOL_RESULT name={decision.tool.name}]\n"
                            f"{json.dumps(tool_result, ensure_ascii=False)}"
                        ),
                    }
                )
                self._trim_history(session)

            await self._save_session(user_id, session)
            return ZoanDecision(
                action="answer",
                reply="Не удалось завершить обработку запроса. Пожалуйста, уточните детали или попросите соединить с оператором.",
                confidence=0.2,
            )

    async def _ask_llm(self, session: UserSession) -> ZoanDecision | None:
        # Передаём текущую дату, часовой пояс и последние найденные варианты в служебном
        # контексте: это убирает ошибки с относительными датами и ссылками «второй вариант».
        today = self._today_fn() if self._today_fn else current_date_in_timezone(self._timezone_name)
        service_lines = [
            "# СЛУЖЕБНЫЙ КОНТЕКСТ",
            f"Текущая дата: {today.isoformat()}.",
            f"Часовой пояс пользователя: {self._timezone_name}.",
            "search_apartments: available"
            if self._allow_search_apartments
            else "search_apartments: unavailable",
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
        if session.last_search_results:
            options = [
                f"{idx}. id={item.get('id')} | {item.get('title')} | "
                f"{item.get('district')} | {item.get('price_per_night')} ₽/ночь"
                for idx, item in enumerate(session.last_search_results, start=1)
            ]
            service_lines.append("[ПОСЛЕДНИЙ РЕЗУЛЬТАТ ПОИСКА]\n" + "\n".join(options))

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

        # Делаем ровно один retry с явной просьбой исправить JSON, чтобы не тратить лишние
        # токены, если модель случайно добавила текст или нарушила схему.
        logger.warning("Invalid JSON from LLM, retrying once")
        try:
            retry_messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "Верни строго валидный JSON по схеме без markdown и лишнего текста.",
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
        prev_city = (prev.get("city") or "").strip().lower()
        new_city = (incoming.get("city") or "").strip().lower()
        # Если пользователь сменил город, сбрасываем старый район и выбранную квартиру.
        if new_city and prev_city and new_city != prev_city:
            merged["districts"] = []
            merged["apartment_id"] = None

        for key, value in incoming.items():
            if isinstance(value, list):
                if value:
                    merged[key] = value
            elif value is not None:
                merged[key] = value
        return merged

    @staticmethod
    def _search_params_changed(prev: dict[str, Any], current: dict[str, Any]) -> bool:
        search_keys = (
            "city",
            "districts",
            "check_in",
            "check_out",
            "guests",
            "rooms_min",
            "rooms_max",
            "price_max_per_night",
            "budget_per_night",
            "amenities",
        )
        return any(prev.get(k) != current.get(k) for k in search_keys)

    @staticmethod
    def _sanitize_decision_reply(decision: ZoanDecision) -> ZoanDecision:
        # Не допускаем утечки внутренних кодов ошибок или стектрейсов пользователю.
        leaked_tokens = (
            "internal_tool_error",
            "invalid_tool_arguments",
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
                        "Попробуйте изменить даты или условия поиска, либо я передам вопрос оператору."
                    )
                }
            )
        return decision

    @staticmethod
    def _sanitize_user_text(text: str) -> str:
        # Экранируем служебный тег инструмента, чтобы пользователь не мог подделать
        # [TOOL_RESULT ...] через обычное сообщение в Telegram.
        return re.sub(r"\[TOOL_RESULT", "[USER_TOOL_RESULT", text, flags=re.IGNORECASE)

    @staticmethod
    def _parse_decision(raw: str) -> ZoanDecision | None:
        # Запасное извлечение JSON на случай markdown-обёртки ```json ... ``` или текста рядом.
        # raw_decode парсит ровно один валидный JSON-объект, не захватывая лишние скобки.
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(cleaned):
            if ch != "{":
                continue
            try:
                data, _ = decoder.raw_decode(cleaned, idx)
                if isinstance(data, dict):
                    return ZoanDecision.model_validate(data)
            except (json.JSONDecodeError, ValidationError):
                continue
        return None

    def _trim_history(self, session: UserSession) -> None:
        """Обрезает старые сообщения, удерживая размер контекста в пределах max_history."""
        if len(session.messages) > self._max_history:
            session.messages = session.messages[-self._max_history :]
        # История должна начинаться с пользовательского запроса (не с осиротевшего
        # ответа ассистента или служебного [TOOL_RESULT ...]).
        while session.messages and (
            session.messages[0]["role"] != "user"
            or session.messages[0]["content"].startswith("[TOOL_RESULT")
        ):
            session.messages.pop(0)
