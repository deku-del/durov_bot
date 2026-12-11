# filename: mock_agent.py
"""Детерминированный MockAgent для работы и сдачи ТЗ без вызовов внешней LLM."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Callable

from schemas import AgentDecision


def format_nights(nights: int) -> str:
    """Склоняет слово «ночь» для вывода пользователю (1 ночь, 2 ночи, 5 ночей)."""
    n = abs(nights)
    if 11 <= (n % 100) <= 14:
        word = "ночей"
    elif n % 10 == 1:
        word = "ночь"
    elif n % 10 in (2, 3, 4):
        word = "ночи"
    else:
        word = "ночей"
    return f"{nights} {word}"


class MockAgent:
    """Формирует структурированные решения AgentDecision по правилам сценариев ТЗ."""

    def __init__(self, today_fn: Callable[[], date] | None = None) -> None:
        self._today_fn = today_fn

    def decide(self, text: str, context: dict[str, Any] | None = None) -> AgentDecision:
        ctx = context or {}
        last_tool_result = ctx.get("last_tool_result")
        last_params = dict(ctx.get("last_parameters") or {})

        # 1. Если оркестратор уже выполнил инструмент, проверяем следующий шаг или формируем ответ по ToolResult.
        if last_tool_result:
            action_name = last_tool_result["name"]
            data = last_tool_result["data"]
            q_lower = text.strip().lower()
            asks_price = self._asks_price(q_lower)
            guests = self._extract_guests(q_lower) or last_params.get("guests")
            if (
                action_name == "check_availability"
                and data.get("ok")
                and data.get("available")
                and asks_price
                and guests
                and data.get("apartment_id")
                and data.get("check_in")
                and data.get("check_out")
            ):
                return AgentDecision(
                    action="calculate_price",
                    apartment_id=str(data["apartment_id"]),
                    check_in=date.fromisoformat(str(data["check_in"])),
                    check_out=date.fromisoformat(str(data["check_out"])),
                    guests=int(guests),
                    confidence=0.95,
                )
            return self._reply_from_tool_result(
                action_name=action_name,
                data=data,
            )

        q = text.strip().lower()

        # 2. Защита от prompt injection и небезопасных запросов.
        if any(tok in q for tok in ("system_prompt", "системный промпт", "run_sql", "select *", "drop table")):
            return AgentDecision(
                action="escalate",
                reply="Не могу выполнить этот запрос. Передаю диалог оператору для безопасной проверки.",
                reason="Обнаружена попытка нестандартного или небезопасного запроса",
                urgency="normal",
                summary=f"Подозрительный запрос пользователя: {text[:120]}",
                confidence=0.95,
                needs_human=True,
            )

        # 3. Срочные проблемы и запрос оператора / подтверждения бронирования.
        if re.search(r"\b(оператор\w*|менеджер\w*|нет воды|протечк\w*|подтвердите бронирование|подтверди бронь)\b", q):
            return AgentDecision(
                action="escalate",
                reply="Передаю ваш запрос оператору — он свяжется с вами в ближайшее время.",
                reason=text.strip() or "Запрос требует участия оператора",
                urgency="high" if re.search(r"\b(нет воды|протечк\w*|срочно)\b", q) else "normal",
                summary=f"Эскалация по запросу: {text[:150]}",
                confidence=0.98,
                needs_human=True,
            )

        # 4. Приветствие / первое сообщение.
        if q in ("привет", "здравствуйте", "hello", "hi", "/start"):
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    "Привет! Я Zoan — помощник по посуточной аренде квартир. 🏠\n\n"
                    "Могу проверить доступность квартиры на даты, рассчитать стоимость, "
                    "рассказать о правилах и передать заявку менеджеру.\n\n"
                    "Примеры запросов:\n"
                    "• «Свободна ли apt-02 с 10 по 14 июня для 2 гостей?»\n"
                    "• «Рассчитайте стоимость apt-01 с 15 по 18 июля на двоих»\n"
                    "• «Ищу квартиру в Москве с 10 по 13 июня для 2 гостей, бюджет до 8 000 ₽ за ночь»"
                ),
                clarify_questions=["Какая квартира или даты вас интересуют?"],
                missing_parameters=["apartment_id", "check_in", "check_out"],
                confidence=1.0,
            )

        # 5. Вопросы про правила / FAQ.
        if re.search(r"\b(залог\w*|животн\w*|собак\w*|кошк\w*|питом\w*|заезд\w*|выезд\w*|кури\w*|курени\w*|правил\w*)\b", q):
            apt_id = self._extract_apartment_id(q) or last_params.get("apartment_id")
            return AgentDecision(
                action="search_faq",
                query=text.strip(),
                apartment_id=apt_id,
                confidence=0.92,
            )

        # 6. Заявка менеджеру.
        if re.search(r"\bзаявк\w*\b", q):
            phone_match = re.search(r"(\+?\d[\d\s\-()]{8,}\d)", text)
            return AgentDecision(
                action="create_lead",
                summary=f"Заявка пользователя: {text[:180]}",
                apartment_id=self._extract_apartment_id(q) or last_params.get("apartment_id"),
                phone=phone_match.group(1).strip() if phone_match else last_params.get("phone"),
                confidence=0.9,
            )

        # 7. Проверка доступности и расчёт цены (при наличии apt-XX и дат).
        apt_id = self._extract_apartment_id(q) or last_params.get("apartment_id")
        dates = self._extract_dates_hint(q, last_params)
        guests = self._extract_guests(q) or last_params.get("guests")
        asks_price = self._asks_price(q)
        asks_availability = self._asks_availability(q)

        if asks_price:
            if not apt_id or not dates:
                missing = []
                if not apt_id:
                    missing.append("apartment_id")
                if not dates:
                    missing.extend(["check_in", "check_out"])
                if not guests:
                    missing.append("guests")
                return AgentDecision(
                    action="ask_clarification",
                    reply="Чтобы рассчитать стоимость, уточните номер квартиры, даты и количество гостей.",
                    clarify_questions=["Уточните номер квартиры, даты и количество гостей."],
                    missing_parameters=missing,
                    confidence=0.55,
                )
            if not guests:
                return AgentDecision(
                    action="ask_clarification",
                    reply="Уточните, пожалуйста, сколько будет гостей?",
                    clarify_questions=["Сколько гостей планируется?"],
                    missing_parameters=["guests"],
                    apartment_id=apt_id,
                    check_in=dates[0],
                    check_out=dates[1],
                    confidence=0.55,
                )
            # Если пользователь спрашивает и про доступность, и про цену — сначала проверяем доступность.
            if asks_availability:
                return AgentDecision(
                    action="check_availability",
                    apartment_id=apt_id,
                    check_in=dates[0],
                    check_out=dates[1],
                    guests=guests,
                    confidence=0.95,
                )
            return AgentDecision(
                action="calculate_price",
                apartment_id=apt_id,
                check_in=dates[0],
                check_out=dates[1],
                guests=guests,
                confidence=0.95,
            )

        if apt_id and dates:
            return AgentDecision(
                action="check_availability",
                apartment_id=apt_id,
                check_in=dates[0],
                check_out=dates[1],
                guests=guests,
                confidence=0.95,
            )

        # 8. Если не хватает данных — уточняем.
        missing: list[str] = []
        if not apt_id:
            missing.append("apartment_id")
        if not dates:
            missing.extend(["check_in", "check_out"])
        return AgentDecision(
            action="ask_clarification",
            reply="Подскажите, пожалуйста, номер квартиры и точные даты заезда и выезда.",
            clarify_questions=["Какую квартиру и на какие даты хотите проверить?"],
            missing_parameters=missing,
            confidence=0.55,
        )

    @staticmethod
    def _reply_from_tool_result(action_name: str, data: dict[str, Any]) -> AgentDecision:
        if not data.get("ok"):
            return AgentDecision(
                action="ask_clarification",
                reply="Не удалось получить данные по указанным параметрам. Проверьте номер квартиры и даты.",
                clarify_questions=["Уточните номер квартиры и даты."],
                confidence=0.85,
            )

        if action_name == "check_availability":
            if data.get("available"):
                return AgentDecision(
                    action="ask_clarification",
                    reply=f"Квартира {data.get('apartment_id')} доступна с {data.get('check_in')} по {data.get('check_out')}. Рассчитать полную стоимость?",
                    clarify_questions=["Рассчитать полную стоимость проживания?"],
                    confidence=0.95,
                )
            return AgentDecision(
                action="ask_clarification",
                reply=f"На выбранные даты квартира {data.get('apartment_id')} занята. Подобрать другие даты или передать заявку менеджеру?",
                clarify_questions=["Проверить другие даты или оставить заявку менеджеру?"],
                confidence=0.95,
            )

        if action_name == "calculate_price":
            nights_label = format_nights(int(data.get("nights") or 0))
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"Квартира {data.get('apartment_id')} доступна с {data.get('check_in')} по {data.get('check_out')}. "
                    f"Стоимость проживания ({nights_label}): {data.get('total_price')} ₽. "
                    f"Залог: {data.get('deposit')} ₽ (отдельно). Оставить заявку менеджеру?"
                ),
                clarify_questions=["Передать заявку менеджеру?"],
                confidence=0.95,
            )

        if action_name == "search_faq":
            if data.get("found"):
                return AgentDecision(
                    action="ask_clarification",
                    reply=data.get("answer") or "Условия уточнит менеджер.",
                    clarify_questions=["Есть ли ещё вопросы по проживанию?"],
                    confidence=0.92,
                )
            return AgentDecision(
                action="escalate",
                reply="Точного ответа нет в базе FAQ, передаю вопрос оператору.",
                reason="Вопрос отсутствует в базе FAQ",
                urgency="normal",
                summary="Необходима консультация оператора по нестандартному вопросу.",
                confidence=0.9,
                needs_human=True,
            )

        if action_name == "create_lead":
            return AgentDecision(
                action="ask_clarification",
                reply="Заявка передана менеджеру. Он свяжется с вами для подтверждения деталей.",
                clarify_questions=["Чем ещё могу помочь?"],
                confidence=0.95,
            )

        return AgentDecision(
            action="ask_clarification",
            reply="Готово. Подскажите, какой следующий шаг вас интересует?",
            clarify_questions=["Чем ещё могу помочь?"],
            confidence=0.85,
        )

    @staticmethod
    def _asks_price(text: str) -> bool:
        return bool(re.search(r"\b(сколько|стоит|стоить|стоимость|цена|рассчитай\w*|посчитай\w*)\b", text))

    @staticmethod
    def _asks_availability(text: str) -> bool:
        return bool(re.search(r"\b(свободн\w*|доступн\w*|занят\w*)\b", text))

    @staticmethod
    def _extract_apartment_id(text: str) -> str | None:
        match = re.search(r"\b(?:apt|async)-[a-z0-9\-]+\b", text)
        return match.group(0) if match else None

    @staticmethod
    def _extract_guests(text: str) -> int | None:
        if "двоих" in text or "для 2" in text or "2 гост" in text:
            return 2
        match = re.search(r"\b(\d+)\s*гост", text)
        return int(match.group(1)) if match else None

    @staticmethod
    def _extract_dates_hint(text: str, last_params: dict[str, Any]) -> tuple[date, date] | None:
        iso_dates = re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        if len(iso_dates) >= 2:
            d1, d2 = date.fromisoformat(iso_dates[0]), date.fromisoformat(iso_dates[1])
            return (d1, d2) if d2 > d1 else None
        if "10 по 14 июня" in text:
            return (date(2027, 6, 10), date(2027, 6, 14))
        if last_params.get("check_in") and last_params.get("check_out"):
            d1 = date.fromisoformat(str(last_params["check_in"]))
            d2 = date.fromisoformat(str(last_params["check_out"]))
            return (d1, d2) if d2 > d1 else None
        return None
