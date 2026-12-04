"""Движок диалога ZoanEngine: управление контекстом, запросы к LLM и цикл toolcall."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from pydantic import ValidationError

from prompt import SYSTEM_PROMPT
from schemas import ZoanDecision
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
        # Если целевой провайдер его не поддерживает, этот параметр можно убрать.
        response = await self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=self._temperature,
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content or ""


@dataclass
class UserSession:
    messages: list[dict[str, str]] = field(default_factory=list)
    last_parameters: dict[str, Any] = field(default_factory=dict)


class ZoanEngine:
    def __init__(
        self,
        llm: ChatCompletionsProtocol,
        tools: RentalTools,
        max_history: int = 20,
        max_tool_steps: int = 3,
    ) -> None:
        self._llm = llm
        self._tools = tools
        # Ограничиваем историю и число шагов toolcall на одно сообщение: это сдерживает
        # расход токенов и защищает от бесконечного цикла вызовов инструментов.
        self._max_history = max_history
        self._max_tool_steps = max_tool_steps
        # TODO(team): при масштабировании на несколько воркеров вынести сессии в Redis/БД.
        self._sessions: dict[int | str, UserSession] = {}

    def reset_session(self, user_id: int | str) -> None:
        self._sessions.pop(user_id, None)

    async def handle_message(self, user_id: int | str, text: str) -> ZoanDecision:
        """Обрабатывает входящее сообщение пользователя до финального ответа (answer/clarify/escalate)."""
        session = self._sessions.setdefault(user_id, UserSession())
        session.messages.append({"role": "user", "content": text})
        self._trim_history(session)

        for _ in range(self._max_tool_steps):
            decision = await self._ask_llm(session)
            if decision is None:
                return ZoanDecision(
                    action="answer",
                    reply="Извините, произошла временная ошибка. Попробуйте повторить запрос чуть позже.",
                    confidence=0.0,
                )

            # Сохраняем последний снимок параметров для отладки и возможного UI/логирования.
            session.last_parameters = decision.extracted_parameters.model_dump()

            # При эскалации сразу регистрируем тикет в RentalTools и отдаём ответ пользователю.
            if decision.action == "escalate" and decision.tool is not None:
                try:
                    self._tools.execute(decision.tool, user_id=user_id)
                except Exception:
                    # Ошибка записи лога эскалации не должна срывать ответ пользователю.
                    logger.exception("Failed to record escalation for user %s", user_id)
                session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                return decision

            # Если инструмент не требуется (answer или clarify), цикл завершается.
            if decision.action != "toolcall" or decision.tool is None:
                session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
                return decision

            # Фиксируем решение toolcall в истории, чтобы модель помнила, что именно она запросила.
            session.messages.append({"role": "assistant", "content": decision.model_dump_json()})
            try:
                tool_result = self._tools.execute(decision.tool, user_id=user_id)
            except (ValidationError, KeyError, ValueError) as exc:
                # Технические детали ошибки пишем только в лог, а в LLM отдаём
                # нейтральный код ошибки, чтобы стектрейс не утек пользователю.
                logger.warning("Tool execution error (%s): %s", decision.tool.name, exc)
                tool_result = {"ok": False, "error": "invalid_tool_arguments"}
            except Exception:
                logger.exception("Unexpected tool failure (%s)", decision.tool.name)
                tool_result = {"ok": False, "error": "internal_tool_error"}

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

        return ZoanDecision(
            action="answer",
            reply="Не удалось завершить обработку запроса. Пожалуйста, уточните детали или попросите соединить с оператором.",
            confidence=0.2,
        )

    async def _ask_llm(self, session: UserSession) -> ZoanDecision | None:
        # Передаём текущую дату динамически в system prompt, чтобы модель корректно
        # вычисляла ближайшие будущие даты («10 июня», «завтра» и т. п.).
        today_hint = f"\n\nТекущая дата: {date.today().isoformat()}."
        messages = [{"role": "system", "content": SYSTEM_PROMPT + today_hint}, *session.messages]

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
    def _parse_decision(raw: str) -> ZoanDecision | None:
        # Запасное извлечение JSON на случай, если модель обернула ответ в ```json ... ```
        # или добавила короткую фразу до/после объекта.
        cleaned = raw.strip()
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
            return ZoanDecision.model_validate(data)
        except (json.JSONDecodeError, ValidationError) as exc:
            logger.debug("Decision parse error: %s", exc)
            return None

    def _trim_history(self, session: UserSession) -> None:
        """Обрезает старые сообщения, удерживая размер контекста в пределах max_history."""
        if len(session.messages) > self._max_history:
            session.messages = session.messages[-self._max_history :]
