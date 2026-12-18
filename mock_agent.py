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


def format_apartment_label(apartment_id: str | None) -> str:
    """Преобразует внутренний ID 'apt-01' в понятное пользователю 'Квартира 1'."""
    raw = str(apartment_id or "").strip()
    if raw.lower().startswith("apt-"):
        tail = raw[4:].strip()
        if tail.isdigit():
            return f"Квартира {int(tail)}"
    return raw


def format_apartments_reply(data: dict[str, Any]) -> AgentDecision:
    """Формирует список доступных квартир с адресами по результату поиска по району/адресу."""
    apartments = data.get("apartments") or []
    district = data.get("district")
    address = data.get("address")
    dates_checked = bool(data.get("dates_checked"))
    dates_suffix = (
        f" (на даты {data.get('check_in')} — {data.get('check_out')})"
        if dates_checked and data.get("check_in") and data.get("check_out")
        else ""
    )

    if not apartments:
        if int(data.get("matched_total") or 0) > 0:
            nearest = data.get("nearest_free_date")
            nearest_note = f" Ближайшая дата освобождения среди подходящих вариантов: {nearest}." if nearest else ""
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"К сожалению, в выбранном районе или по этому адресу все квартиры заняты на указанные даты.{nearest_note} "
                    "Проверить другой район, другие даты или оставить заявку менеджеру?"
                ),
                clarify_questions=["Проверить другой район, другие даты или оставить заявку менеджеру?"],
                confidence=0.92,
            )
        return AgentDecision(
            action="ask_clarification",
            reply=(
                "К сожалению, в указанном районе или по этому адресу пока нет подходящих квартир. "
                "Уточните другой район или адрес (например: Иристонский, Северо-Западный, Промышленный, Затеречный), "
                "либо напишите «оставить заявку» — менеджер подберёт вариант вручную."
            ),
            clarify_questions=["Какой другой район или адрес проверить?"],
            missing_parameters=["district", "address"],
            confidence=0.9,
        )

    if district and not address:
        header = f"Доступные квартиры в районе «{district}»{dates_suffix}:"
    elif address:
        header = f"Доступные квартиры по адресу «{address}»{dates_suffix}:"
    else:
        header = f"Доступные квартиры{dates_suffix}:"

    lines = [header]
    for apt in apartments[:10]:
        apt_label = format_apartment_label(apt.get("apartment_id"))
        booking_note = ""
        if apt.get("currently_occupied") and apt.get("booked_until"):
            booking_note = f"\n  ⚠️ Сейчас занята (освободится {apt['booked_until']})"
        elif apt.get("booked_from") and apt.get("booked_until"):
            booking_note = f"\n  📅 Ближайшая бронь: {apt['booked_from']} — {apt['booked_until']} (в остальные даты свободна)"
        lines.append(
            f"• {apt_label} — {apt.get('title')}\n"
            f"  Адрес: {apt.get('address') or 'Адрес уточняется'} | "
            f"до {apt.get('max_guests')} гостей | {apt.get('price_per_night')} ₽/ночь{booking_note}"
        )
    if len(apartments) > 10:
        lines.append(f"...и ещё {len(apartments) - 10} вариантов. Уточните район (Иристонский, Северо-Западный, Промышленный, Затеречный) для сужения поиска.")

    first_label = format_apartment_label(apartments[0].get("apartment_id")).lower()
    if dates_checked:
        lines.append(
            "\nНапишите номер квартиры (например, "
            f"«{first_label}») и количество гостей, чтобы рассчитать точную стоимость или оставить заявку."
        )
        questions = ["Какая квартира из списка вам подходит и сколько будет гостей?"]
    else:
        lines.append(
            "\nНапишите номер квартиры (например, "
            f"«{first_label}»), даты заезда/выезда и количество гостей, "
            "чтобы проверить доступность на ваши числа и рассчитать стоимость."
        )
        questions = ["Какая квартира, даты и количество гостей вас интересуют?"]

    return AgentDecision(
        action="ask_clarification",
        reply="\n".join(lines),
        clarify_questions=questions,
        confidence=0.95,
    )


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
        if re.search(r"\b(оператор\w*|менеджер\w*|нет воды|протечек\w*|подтвердите бронирование|подтверди бронь)\b", q):
            return AgentDecision(
                action="escalate",
                reply="Передаю ваш запрос оператору — он свяжется с вами в ближайшее время.",
                reason=text.strip() or "Запрос требует участия оператора",
                urgency="high" if re.search(r"\b(нет воды|протечек\w*|срочно)\b", q) else "normal",
                summary=f"Эскалация по запросу: {text[:150]}",
                confidence=0.98,
                needs_human=True,
            )

        # 4. Приветствие / первое сообщение.
        if q in ("привет", "здравствуйте", "hello", "hi", "/start"):
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    "Здравствуйте! Я Zoan — помощник по посуточной аренде квартир. 🏠\n"
                    "Подскажите, пожалуйста, в каком городе, районе или по какому адресу вы ищете жильё, "
                    "на какие даты и для скольких гостей (или напишите номер квартиры, например apt-02)?"
                ),
                clarify_questions=["Какой город, район, даты и количество гостей вас интересуют?"],
                missing_parameters=["apartment_id", "check_in", "check_out"],
                confidence=1.0,
            )

        # 5. Вопросы про правила / удобства / FAQ.
        if re.search(
            r"\b(залог\w*|животные\w*|животн\w*|собак\w*|кошк\w*|кошек\w*|питом\w*|заезд\w*|выезд\w*|курен\w*|курит\w*|правил\w*|"
            r"кухн\w*|гарнитур\w*|мебел\w*|диван\w*|кроват\w*|шкаф\w*|холодильн\w*|микроволн\w*|плит\w*|посуд\w*|"
            r"wifi|wi-fi|вай-?фай\w*|интернет\w*|парков\w*|кондиц\w*|стирал\w*|лифт\w*|удобств\w*|балкон\w*|телевизор\w*|тв|фен\w*|утюг\w*|"
            r"раньше|позже|минимальн\w*|скидк\w*|дет\w*|ребен\w*|ребён\w*|полотенц\w*|постельн\w*|ключ\w*|продл\w*|"
            r"вечерин\w*|отмен\w*|перенест\w*|оплат\w*|предоплат\w*|перевод\w*|командиров\w*|отчетн\w*|отчётн\w*|"
            r"дополнительн\w*|фото\w*|видео|просмотр\w*|долгосрочн\w*|договор\w*|коммунальн\w*|комисси\w*|сломал\w*|забыл\w*|убирать|"
            r"паспорт\w*|каких район\w*|заселиться сразу|сегодня|не соответствует|чек\w*|квитанц\w*|перед заселени\w*|соблюдать|"
            r"часто задаваем\w*|частые вопрос\w*|faq|список вопрос\w*)\b",
            q,
        ):
            apt_id = self._extract_apartment_id(q) or last_params.get("apartment_id")
            return AgentDecision(
                action="search_faq",
                query=text.strip(),
                apartment_id=apt_id,
                confidence=0.92,
            )

        # 6. Заявка менеджеру.
        if re.search(r"\bзаявк(?:а|у|и|е|ой|ам|ами|ах)?\b", q):
            phone_match = re.search(r"(\+?\d[\d\s\-()]{8,}\d)", text)
            return AgentDecision(
                action="create_lead",
                summary=f"Заявка пользователя: {text[:180]}",
                apartment_id=self._extract_apartment_id(q) or last_params.get("apartment_id"),
                district=self._extract_district(q) or last_params.get("district"),
                address=self._extract_address(q) or last_params.get("address"),
                phone=phone_match.group(1).strip() if phone_match else last_params.get("phone"),
                confidence=0.9,
            )

        # 7. Проверка доступности и расчёт цены (при наличии apt-XX и дат).
        last_assistant = ctx.get("last_assistant_decision") or {}
        last_missing = list(last_assistant.get("missing_parameters") or [])
        last_reply = str(last_assistant.get("reply") or "").lower()

        # Если прошлый вопрос был про количество гостей, одиночное число трактуем как гостей, а не номер квартиры.
        if last_missing == ["guests"]:
            apt_id = last_params.get("apartment_id")
        else:
            apt_id = self._extract_apartment_id(q) or last_params.get("apartment_id")

        dates = self._extract_dates_hint(q, last_params)
        guests = self._extract_guests(q, expect_guests=(last_missing == ["guests"])) or last_params.get("guests")
        asks_price = self._asks_price(q)
        asks_availability = self._asks_availability(q)

        # Короткое подтверждение ("да", "давай", "конечно") на прошлый вопрос ассистента.
        is_yes = bool(re.fullmatch(r"(да|давай|давайте|конечно|ага|угу|ок|окей|хочу|можно)[!.]*", q))
        if is_yes:
            if "рассчитать полную стоимость" in last_reply and apt_id and dates:
                if not guests:
                    return AgentDecision(
                        action="ask_clarification",
                        reply="Уточните, пожалуйста, сколько будет гостей?",
                        clarify_questions=["Сколько гостей планируется?"],
                        missing_parameters=["guests"],
                        apartment_id=apt_id,
                        check_in=dates[0],
                        check_out=dates[1],
                        confidence=0.8,
                    )
                return AgentDecision(
                    action="calculate_price",
                    apartment_id=apt_id,
                    check_in=dates[0],
                    check_out=dates[1],
                    guests=int(guests),
                    confidence=0.95,
                )
            if "оставить заявку менеджеру" in last_reply:
                return AgentDecision(
                    action="create_lead",
                    summary=(
                        f"Заявка по {apt_id or 'подбору'}: "
                        f"{dates[0].isoformat() if dates else '?'} — {dates[1].isoformat() if dates else '?'}, "
                        f"гостей: {guests or '?'}"
                    ),
                    apartment_id=apt_id,
                    check_in=dates[0] if dates else None,
                    check_out=dates[1] if dates else None,
                    guests=int(guests) if guests else None,
                    confidence=0.92,
                )

        if asks_price or (last_missing == ["guests"] and apt_id and dates and guests):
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

        # 8. Если не хватает данных — при подборе уточняем район или адрес и показываем доступные квартиры.
        city = self._extract_city(q) or self._city_from_notes(last_params.get("notes"))
        notes_val = f"Город: {city}" if city else last_params.get("notes")
        new_district = self._extract_district(q)
        new_address = self._extract_address(q)
        district = new_district or (None if new_address else last_params.get("district"))
        address = new_address or (None if new_district else last_params.get("address"))
        new_dates = self._extract_dates_hint(q, {})
        budget = self._extract_budget(q, expect_budget=("бюджет" in last_reply or "цену за ночь" in last_reply)) or last_params.get("budget_per_night")
        budget_skipped = bool(re.search(r"\b(не важно|неважно|без разницы|любой|любая|без бюджета|не хочу)\b", q))
        location_skipped = bool(
            re.search(r"\b(любой район|без разницы|не важно|неважно|любой адрес)\b", q)
        )

        # Если пользователь выбрал район или адрес (или обновил даты/гостей при выбранном районе) — показываем все доступные квартиры с адресами.
        if (district or address) and (
            new_district is not None
            or new_address is not None
            or new_dates is not None
            or "доступные квартиры" not in last_reply
        ):
            return AgentDecision(
                action="check_availability",
                district=district,
                address=address,
                check_in=dates[0] if dates else None,
                check_out=dates[1] if dates else None,
                guests=guests,
                notes=notes_val,
                confidence=0.95,
            )

        # Если при подборе не указаны ни квартира, ни район/адрес (и пользователь не отказался от уточнения района) — уточняем район или адрес.
        if not apt_id and not district and not address and not location_skipped:
            missing_loc: list[str] = ["district", "address"]
            if not dates:
                missing_loc.extend(["check_in", "check_out"])
            if city and dates:
                reply = (
                    f"Город {city} и даты с {dates[0].isoformat()} по {dates[1].isoformat()} записал. "
                    "Уточните, пожалуйста, какой район или адрес вас интересует (например: Центральный, Арбат или Невский) — "
                    "покажу все доступные квартиры с адресами."
                )
            elif city:
                reply = (
                    f"Город {city} записал. Подскажите, пожалуйста, какой район или адрес вас интересует "
                    "(например: Центральный, Арбат или Невский), и при желании даты заезда/выезда?"
                )
            elif dates:
                reply = (
                    f"Даты с {dates[0].isoformat()} по {dates[1].isoformat()} записал. "
                    "Подскажите, пожалуйста, какой район или адрес вас интересует (например: Центральный, Арбат или Невский), "
                    "или номер конкретной квартиры (apt-01, apt-02, apt-03)?"
                )
            else:
                reply = (
                    "С радостью помогу подобрать квартиру! Уточните, пожалуйста, какой район или адрес вас интересует "
                    "(например: Центральный, Арбат, Невский или конкретная улица), а также даты и количество гостей.\n"
                    "Если знаете номер квартиры — напишите его (например, apt-01)."
                )
            return AgentDecision(
                action="ask_clarification",
                reply=reply,
                clarify_questions=["Какой район или адрес вас интересует?"],
                missing_parameters=missing_loc,  # type: ignore[arg-type]
                apartment_id=apt_id,
                check_in=dates[0] if dates else None,
                check_out=dates[1] if dates else None,
                guests=guests,
                notes=notes_val,
                confidence=0.55,
            )

        if city and dates and not apt_id:
            if guests:
                if not budget and not budget_skipped:
                    return AgentDecision(
                        action="ask_clarification",
                        reply=(
                            f"Отлично! Осталось только уточнить желаемую цену за ночь "
                            f"(например: до 8 000 ₽ или «не важно»)."
                        ),
                        clarify_questions=["Какой ориентировочный бюджет за ночь?"],
                        missing_parameters=["budget_per_night"],
                        district=district,
                        address=address,
                        check_in=dates[0],
                        check_out=dates[1],
                        guests=guests,
                        notes=notes_val,
                        confidence=0.6,
                    )
                budget_text = f", бюджет до {budget} ₽/ночь" if budget else ", бюджет не указан"
                lead_notes = notes_val if budget else f"{notes_val}; Бюджет не указан".lstrip("; ")
                return AgentDecision(
                    action="create_lead",
                    summary=f"Подбор квартиры: город {city}, с {dates[0].isoformat()} по {dates[1].isoformat()}, гостей: {guests}{budget_text}",
                    district=district,
                    address=address,
                    check_in=dates[0],
                    check_out=dates[1],
                    guests=guests,
                    budget_per_night=budget,
                    notes=lead_notes,
                    confidence=0.9,
                )
            return AgentDecision(
                action="ask_clarification",
                reply=f"Город {city} и даты с {dates[0].isoformat()} по {dates[1].isoformat()} записал. Подскажите, сколько будет гостей, чтобы передать заявку менеджеру?",
                clarify_questions=["Сколько будет гостей?"],
                missing_parameters=["guests"],
                district=district,
                address=address,
                check_in=dates[0],
                check_out=dates[1],
                budget_per_night=budget,
                notes=notes_val,
                confidence=0.55,
            )

        missing: list[str] = []
        if not apt_id:
            missing.append("apartment_id")
        if not dates:
            missing.extend(["check_in", "check_out"])

        if apt_id and not dates:
            reply = f"Зафиксировал квартиру {apt_id}. Подскажите, пожалуйста, точные даты заезда и выезда (например: с 10 по 14 июня)."
            clarify = ["На какие даты заезда и выезда проверить квартиру?"]
        elif dates and not apt_id:
            reply = (
                f"Даты с {dates[0].isoformat()} по {dates[1].isoformat()} записал. "
                "Подскажите, в каком городе, районе, по какому адресу или какую конкретную квартиру (apt-01 — apt-06) проверить?"
            )
            clarify = ["Какой район, адрес или номер квартиры вас интересует?"]
        elif city and not dates:
            reply = f"Город {city} записал. Подскажите, пожалуйста, даты заезда и выезда и количество гостей (например: с 10 по 14 июня для 2 гостей)."
            clarify = ["На какие даты и для скольких гостей ищете квартиру?"]
        else:
            reply = (
                "С радостью помогу! Подскажите, пожалуйста, район или адрес, даты заезда и выезда и количество гостей "
                "(например: район Арбат, с 10 по 14 июня, 2 гостя)."
            )
            clarify = ["Какой район или адрес, даты и количество гостей вас интересуют?"]

        return AgentDecision(
            action="ask_clarification",
            reply=reply,
            clarify_questions=clarify,
            missing_parameters=missing,  # type: ignore[arg-type]
            apartment_id=apt_id,
            district=district,
            address=address,
            check_in=dates[0] if dates else None,
            check_out=dates[1] if dates else None,
            guests=guests,
            notes=notes_val,
            confidence=0.55,
        )

    @staticmethod
    def _reply_from_tool_result(action_name: str, data: dict[str, Any]) -> AgentDecision:
        if not data.get("ok"):
            if data.get("error") in ("apartment_unavailable_for_dates", "booking_date_conflict"):
                apt_label = format_apartment_label(data.get("apartment_id")) or str(data.get("title") or "выбранная квартира")
                booked_until = data.get("booked_until")
                free_note = f" — она освободится {booked_until}" if booked_until else ""
                return AgentDecision(
                    action="ask_clarification",
                    reply=(
                        f"К сожалению, {apt_label} занята на выбранные даты{free_note}. "
                        "Выберите другие даты или другую квартиру."
                    ),
                    clarify_questions=["Какие другие даты или квартиру проверить?"],
                    confidence=0.95,
                )
            if data.get("error") == "apartment_not_found":
                return AgentDecision(
                    action="ask_clarification",
                    reply=(
                        "Квартира с таким номером не найдена. Доступны варианты: apt-01 (Москва), apt-02 (Москва) и apt-03 (Санкт-Петербург). "
                        "Напишите нужный номер или укажите город — я передам заявку менеджеру."
                    ),
                    clarify_questions=["Выберите apt-01, apt-02, apt-03 или укажите город для заявки."],
                    confidence=0.85,
                )
            return AgentDecision(
                action="ask_clarification",
                reply="Не удалось получить данные по указанным параметрам. Проверьте номер квартиры и даты.",
                clarify_questions=["Уточните номер квартиры и даты."],
                confidence=0.85,
            )

        if action_name == "check_availability":
            if "apartments" in data:
                return format_apartments_reply(data)
            if data.get("available"):
                addr_text = f" (адрес: {data['address']})" if data.get("address") else ""
                return AgentDecision(
                    action="ask_clarification",
                    reply=f"Квартира {data.get('apartment_id')}{addr_text} доступна с {data.get('check_in')} по {data.get('check_out')}. Рассчитать полную стоимость?",
                    clarify_questions=["Рассчитать полную стоимость проживания?"],
                    confidence=0.95,
                )
            apt_label = format_apartment_label(data.get("apartment_id")) or str(data.get("apartment_id"))
            booked_until = data.get("booked_until")
            free_note = f" — она освободится {booked_until}" if booked_until else ""
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"На выбранные даты {apt_label} занята{free_note}. "
                    "Подобрать другие даты или передать заявку менеджеру?"
                ),
                clarify_questions=["Проверить другие даты или оставить заявку менеджеру?"],
                confidence=0.95,
            )

        if action_name == "calculate_price":
            nights_label = format_nights(int(data.get("nights") or 0))
            date_prefix = (
                f"Квартира {data.get('apartment_id')} доступна с {data.get('check_in')} по {data.get('check_out')}. "
                if data.get("check_in") and data.get("check_out")
                else f"Квартира {data.get('apartment_id')} доступна. "
            )
            return AgentDecision(
                action="ask_clarification",
                reply=(
                    f"{date_prefix}"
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
        return bool(
            re.search(
                r"\b(свободна|свободен|свободны|свободно|доступна|доступен|доступны|доступно|занята|занят|заняты|занято)\b",
                text,
            )
        )

    @staticmethod
    def _extract_budget(text: str, expect_budget: bool = False) -> int | None:
        m = re.search(r"(?:до|бюджет|по|за)\s*(\d[\d\s]{2,6})\s*(?:₽|руб|р\b)?", text)
        if m:
            val = int(m.group(1).replace(" ", ""))
            if val >= 500:
                return val
        if expect_budget:
            m_plain = re.search(r"\b(\d[\d\s]{2,6})\b", text)
            if m_plain:
                val = int(m_plain.group(1).replace(" ", ""))
                if val >= 500:
                    return val
        return None

    @staticmethod
    def _extract_city(text: str) -> str | None:
        cities = {
            "москв": "Москва",
            "санкт-петербург": "Санкт-Петербург",
            "петербург": "Санкт-Петербург",
            "питер": "Санкт-Петербург",
            "сочи": "Сочи",
            "казан": "Казань",
            "владикавказ": "Владикавказ",
            "екатеринбург": "Екатеринбург",
            "новосибирск": "Новосибирск",
            "краснодар": "Краснодар",
        }
        for stem, title in cities.items():
            if stem in text:
                return title
        m = re.search(r"\bв\s+([а-яё\-]{3,25})\b", text)
        if m:
            candidate = m.group(1)
            if candidate not in ("квартире", "квартиру", "центре", "июне", "июле", "марте", "мае", "апреле"):
                return candidate.capitalize()
        return None

    @staticmethod
    def _extract_district(text: str) -> str | None:
        normalized = text.lower().replace("ё", "е")
        if re.search(r"\b(?:ул\.?|улиц[аеу]|д\.?|дом)\s*арбат|\bарбат\s*,?\s*(?:д\.?)?\s*\d", normalized):
            return None
        if re.search(r"\bневск(?:ий|ом|ого)?\s+проспект", normalized):
            return None

        known = {
            "центральн": "Центральный",
            "в центре": "Центральный",
            "арбат": "Арбат",
            "невск": "Невский",
        }
        for stem, title in known.items():
            if stem in normalized:
                return title

        m = re.search(r"(?:в\s+районе|район|р-н|р-не)\s+([а-яa-z0-9\-]{3,30})", normalized)
        if m:
            candidate = m.group(1)
            if candidate not in ("не", "или", "подскажите", "какой"):
                return candidate.capitalize()
        m_rev = re.search(r"\bв\s+([а-я\-]{4,25})\s+район[еау]?\b", normalized)
        if m_rev:
            return m_rev.group(1).capitalize()
        return None

    @staticmethod
    def _extract_address(text: str) -> str | None:
        normalized = text.lower().replace("ё", "е")
        m = re.search(
            r"(?:по\s+адресу|адрес\s*[:\-]?|улиц[аеу]|ул\.?|переул(?:ок|ке)|пер\.?|проспект(?:е)?|пр-т\.?)\s+([а-яa-z0-9\s.,\-]{3,60})",
            normalized,
        )
        if m:
            addr = re.split(r"\s+(?:с\s+\d|на\s+\d|для\s+\d|до\s+\d)\b", m.group(1))[0].strip(" ,.;:")
            if addr and addr not in ("или", "район", "подскажите", "какой"):
                return addr
        for street_pat in (
            r"\b(тверск[а-я]*)\b",
            r"\b(петровка|петровке)\b",
            r"\b(староконюшен[а-я]*)\b",
            r"\b(восстания)\b",
            r"\b(невский\s+проспект[а-я\d\s.,]*)\b",
            r"\b(арбат\s*,?\s*(?:д\.?)?\s*\d+)\b",
        ):
            sm = re.search(street_pat, normalized)
            if sm:
                return sm.group(1).strip(" ,.;:")
        return None

    @staticmethod
    def _city_from_notes(notes: Any) -> str | None:
        if not isinstance(notes, str):
            return None
        m = re.search(r"Город:\s*(.+)", notes)
        return m.group(1).strip() if m else None

    @staticmethod
    def _extract_apartment_id(text: str) -> str | None:
        match = re.search(r"\b(?:apt|async)-[a-z0-9\-]+\b", text)
        if match:
            return match.group(0)

        num_match = re.search(
            r"\b(?:apt\s*|кварт\w*\s*(?:номер|№)?\s*|номер\s+кварт\w*\s*|вариант\s*)([1-9]\d*|один|перв\w*|два|втор\w*|три|трет\w*)\b",
            text,
        )
        if not num_match:
            num_match = re.match(r"^\s*([1-9]\d*|один|два|три)(?:\s*[,.;:]|\s+с\b|\s*$)", text)
        if num_match:
            word_to_num = {
                "один": 1,
                "перв": 1,
                "два": 2,
                "втор": 2,
                "три": 3,
                "трет": 3,
            }
            raw_val = num_match.group(1)
            if raw_val.isdigit():
                idx = int(raw_val)
            else:
                idx = next((v for k, v in word_to_num.items() if raw_val.startswith(k)), 0)
            if 1 <= idx <= 99:
                return f"apt-{idx:02d}"
        return None

    @staticmethod
    def _extract_guests(text: str, expect_guests: bool = False) -> int | None:
        if "двоих" in text or "для 2" in text or "на 2" in text:
            return 2
        match = re.search(r"\b(\d+)\s*гост", text)
        if match:
            return int(match.group(1))
        word_nums = {
            "один": 1,
            "одного": 1,
            "два": 2,
            "двое": 2,
            "три": 3,
            "трое": 3,
            "троих": 3,
            "четыре": 4,
            "четверо": 4,
            "четверых": 4,
            "пять": 5,
            "пятеро": 5,
            "шесть": 6,
            "семь": 7,
            "восемь": 8,
        }
        w_match = re.search(rf"\b({'|'.join(word_nums.keys())})\s*(?:гост|чел)?\b", text)
        if w_match and ("гост" in text or "чел" in text or expect_guests):
            return word_nums[w_match.group(1)]
        if expect_guests:
            bare = re.fullmatch(r"\s*(\d+)\s*", text)
            if bare:
                return int(bare.group(1))
        # Число в конце после запятой при указании дат, например: "владикавказ, с 14 по 26 май, 4".
        trailing = re.search(r",\s*(\d+)\s*$", text)
        if trailing and not re.search(r"\b(?:apt|async|кварт|номер)\b", text):
            return int(trailing.group(1))
        return None

    def _extract_dates_hint(self, text: str, last_params: dict[str, Any]) -> tuple[date, date] | None:
        iso_dates = re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        if len(iso_dates) >= 2:
            d1, d2 = date.fromisoformat(iso_dates[0]), date.fromisoformat(iso_dates[1])
            return (d1, d2) if d2 > d1 else None

        months = {
            "январ": 1,
            "феврал": 2,
            "март": 3,
            "апрел": 4,
            "ма": 5,
            "июн": 6,
            "июл": 7,
            "август": 8,
            "сентябр": 9,
            "октябр": 10,
            "ноябр": 11,
            "декабр": 12,
        }
        month_pattern = "|".join(months.keys())
        today = self._today_fn() if self._today_fn else date.today()

        # Вариант: "с 12 марта по 17 марта [2027]" или "с 12марта до 14 марта".
        m_full = re.search(
            rf"(?:с\s*)?(\d{{1,2}})\s*({month_pattern})[а-я]*\s*(?:по|до|-|—)\s*(\d{{1,2}})\s*({month_pattern})[а-я]*(?:\s*(20\d{{2}}))?",
            text,
        )
        if m_full:
            d_in, m_in_str, d_out, m_out_str, year_str = m_full.groups()
            m_in = months[m_in_str]
            m_out = months[m_out_str]
            year = int(year_str) if year_str else today.year
            try:
                dt_in = date(year, m_in, int(d_in))
                dt_out = date(year if m_out >= m_in else year + 1, m_out, int(d_out))
                if not year_str and dt_in < today:
                    dt_in = date(year + 1, m_in, int(d_in))
                    dt_out = date(year + 1 if m_out >= m_in else year + 2, m_out, int(d_out))
                if dt_out > dt_in:
                    return (dt_in, dt_out)
            except ValueError:
                return None

        # Вариант: "с 10 по 14 июня [2027]".
        m_same = re.search(
            rf"(?:с\s*)?(\d{{1,2}})\s*(?:по|до|-|—)\s*(\d{{1,2}})\s*({month_pattern})[а-я]*(?:\s*(20\d{{2}}))?",
            text,
        )
        if m_same:
            d_in, d_out, m_str, year_str = m_same.groups()
            month_num = months[m_str]
            year = int(year_str) if year_str else today.year
            try:
                dt_in = date(year, month_num, int(d_in))
                dt_out = date(year, month_num, int(d_out))
                if not year_str and dt_in < today:
                    dt_in = date(year + 1, month_num, int(d_in))
                    dt_out = date(year + 1, month_num, int(d_out))
                if dt_out > dt_in:
                    return (dt_in, dt_out)
            except ValueError:
                return None

        if last_params.get("check_in") and last_params.get("check_out"):
            d1 = date.fromisoformat(str(last_params["check_in"]))
            d2 = date.fromisoformat(str(last_params["check_out"]))
            return (d1, d2) if d2 > d1 else None
        return None
