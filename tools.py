# filename: tools.py
"""Доверенные инструменты для работы с квартирами, FAQ, заявками и эскалациями."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from schemas import AgentDecision
from storage import (
    ApartmentRepository,
    EscalationRepository,
    FaqRepository,
    InMemoryApartmentRepository,
    InMemoryFaqRepository,
    InMemoryRecordRepository,
    LeadRepository,
    maybe_await,
)

logger = logging.getLogger(__name__)


@dataclass
class RentalTools:
    """Доверенные инструменты оркестратора (работают с PostgreSQL и in-memory репозиториями)."""

    apartments_repo: ApartmentRepository | None = None
    faq_repo: FaqRepository | None = None
    leads_repo: LeadRepository | None = None
    escalations_repo: EscalationRepository | None = None
    today_fn: Callable[[], date] | None = None
    hold_dates_on_lead: bool = False
    leads: list[dict[str, Any]] = field(default_factory=list)
    escalations: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.apartments_repo is None:
            self.apartments_repo = InMemoryApartmentRepository()
        if self.faq_repo is None:
            self.faq_repo = InMemoryFaqRepository()
        if self.leads_repo is None:
            self.leads_repo = InMemoryRecordRepository(records=self.leads)
        if self.escalations_repo is None:
            self.escalations_repo = InMemoryRecordRepository(records=self.escalations)

    async def aexecute(self, decision: AgentDecision, user_id: int | str | None = None) -> dict[str, Any]:
        """Выполняет разрешённое действие из whitelist и возвращает ToolResult."""
        validated = AgentDecision.model_validate(decision.model_dump())

        if validated.action == "check_availability":
            if validated.apartment_id:
                assert validated.check_in and validated.check_out
                return await self._check_availability(
                    validated.apartment_id, validated.check_in, validated.check_out, validated.guests
                )
            if validated.district or validated.address:
                return await self._search_available_by_location(
                    district=validated.district,
                    address=validated.address,
                    check_in=validated.check_in,
                    check_out=validated.check_out,
                    guests=validated.guests,
                )
            return {"ok": False, "error": "invalid_action_parameters"}
        if validated.action == "calculate_price":
            assert validated.apartment_id and validated.check_in and validated.check_out and validated.guests
            return await self._calculate_price(
                validated.apartment_id,
                validated.check_in,
                validated.check_out,
                validated.guests,
                validated.promo_code,
                validated.extras,
            )
        if validated.action == "search_faq":
            assert validated.query
            return await self._search_faq(validated.query, validated.apartment_id)
        if validated.action == "create_lead":
            return await self._create_lead(validated, user_id)
        if validated.action == "escalate":
            return await self._escalate(validated, user_id)

        return {"ok": False, "error": "unknown_action"}

    async def _check_availability(
        self, apartment_id: str, check_in: date, check_out: date, guests: int | None
    ) -> dict[str, Any]:
        if self.today_fn and check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}

        assert self.apartments_repo is not None
        apartment = await maybe_await(self.apartments_repo.get_by_id(apartment_id))
        if not apartment:
            return {"ok": False, "error": "apartment_not_found"}

        if guests and guests > apartment["max_guests"]:
            return {
                "ok": True,
                "apartment_id": apartment["id"],
                "title": apartment["title"],
                "available": False,
                "reason": f"Максимум гостей для этой квартиры: {apartment['max_guests']}",
            }

        available = await maybe_await(
            self.apartments_repo.is_available(apartment["id"], check_in, check_out)
        )
        result: dict[str, Any] = {
            "ok": True,
            "apartment_id": apartment["id"],
            "title": apartment["title"],
            "district": apartment.get("district"),
            "address": apartment.get("address"),
            "available": available,
            "check_in": check_in.isoformat(),
            "check_out": check_out.isoformat(),
        }
        if not available and hasattr(self.apartments_repo, "get_next_booking"):
            try:
                next_booking = await maybe_await(
                    self.apartments_repo.get_next_booking(apartment["id"], check_in, check_out)
                )
            except TypeError:
                next_booking = await maybe_await(self.apartments_repo.get_next_booking(apartment["id"]))
            if next_booking:
                result["booked_from"] = next_booking["date_from"].isoformat()
                result["booked_until"] = next_booking["date_to"].isoformat()
                result["booking_kind"] = next_booking["kind"]
        return result

    async def _search_available_by_location(
        self,
        district: str | None,
        address: str | None,
        check_in: date | None,
        check_out: date | None,
        guests: int | None,
    ) -> dict[str, Any]:
        if check_in and self.today_fn and check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}

        assert self.apartments_repo is not None
        all_apartments = await maybe_await(self.apartments_repo.get_all())

        matched: list[dict[str, Any]] = []
        for apt in all_apartments:
            apt_district = str(apt.get("district") or "")
            apt_city = str(apt.get("city") or "")
            apt_address = str(apt.get("address") or "")
            if district:
                matches_dist = self._matches_district(district, apt_district)
                matches_city = bool(apt_city) and self._matches_district(district, apt_city)
                if not (matches_dist or matches_city):
                    continue
            if address:
                matches_addr = self._matches_address(address, apt_address)
                matches_addr_city = bool(apt_city) and self._matches_district(address, apt_city)
                if not (matches_addr or matches_addr_city):
                    continue
            matched.append(apt)

        dates_checked = bool(check_in and check_out)
        today = self.today_fn() if self.today_fn else date.today()
        available_apartments: list[dict[str, Any]] = []
        busy_release_dates: list[date] = []
        for apt in matched:
            if guests is not None and guests > int(apt.get("max_guests") or 0):
                continue
            if dates_checked:
                assert check_in is not None and check_out is not None
                is_free = await maybe_await(
                    self.apartments_repo.is_available(apt["id"], check_in, check_out)
                )
                if not is_free:
                    if hasattr(self.apartments_repo, "get_next_booking"):
                        try:
                            nb = await maybe_await(
                                self.apartments_repo.get_next_booking(apt["id"], check_in, check_out)
                            )
                        except TypeError:
                            nb = await maybe_await(self.apartments_repo.get_next_booking(apt["id"]))
                        if nb and nb.get("date_to"):
                            busy_release_dates.append(nb["date_to"])
                    continue

            apt_item: dict[str, Any] = {
                "apartment_id": apt["id"],
                "title": apt["title"],
                "city": apt.get("city") or "",
                "district": apt.get("district") or "",
                "address": apt.get("address") or "Адрес уточняется",
                "rooms": apt.get("rooms"),
                "max_guests": apt.get("max_guests"),
                "price_per_night": apt.get("price_per_night"),
            }
            if not dates_checked and hasattr(self.apartments_repo, "get_next_booking"):
                try:
                    nb = await maybe_await(self.apartments_repo.get_next_booking(apt["id"]))
                except TypeError:
                    nb = None
                if nb and nb.get("date_from") and nb.get("date_to"):
                    apt_item["booked_from"] = nb["date_from"].isoformat()
                    apt_item["booked_until"] = nb["date_to"].isoformat()
                    apt_item["currently_occupied"] = bool(nb["date_from"] <= today < nb["date_to"])
            available_apartments.append(apt_item)

        return {
            "ok": True,
            "search_by": "address" if address and not district else "district",
            "district": district,
            "address": address,
            "check_in": check_in.isoformat() if check_in else None,
            "check_out": check_out.isoformat() if check_out else None,
            "dates_checked": dates_checked,
            "matched_total": len(matched),
            "apartments": available_apartments,
            "nearest_free_date": min(busy_release_dates).isoformat() if busy_release_dates else None,
        }

    @staticmethod
    def _stem_ru(token: str) -> str:
        if len(token) <= 4 or token.isdigit():
            return token
        for suffix in ("ого", "его", "ому", "ему", "ыми", "ими", "ая", "яя", "ое", "ее", "ый", "ой", "ий", "ом", "ем", "их", "ых", "ую", "юю"):
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                return token[: -len(suffix)]
        if token[-1] in ("а", "у", "е", "ы", "и", "я", "ю") and len(token) >= 5:
            return token[:-1]
        return token

    @classmethod
    def _tokenize_location(cls, text: str) -> list[str]:
        stop_words = {
            "район",
            "району",
            "районе",
            "районом",
            "р-н",
            "р-не",
            "город",
            "городе",
            "г",
            "ул",
            "улица",
            "улице",
            "улицу",
            "пер",
            "переулок",
            "переулке",
            "переулках",
            "пр",
            "пр-т",
            "проспект",
            "проспекте",
            "д",
            "дом",
            "кв",
            "квартира",
            "в",
            "во",
            "на",
            "по",
            "у",
        }
        raw_tokens = re.findall(r"[а-яёa-z0-9]+", text.lower().replace("ё", "е"))
        return [t for t in raw_tokens if t not in stop_words]

    @classmethod
    def _matches_district(cls, query: str, target: str) -> bool:
        if not target:
            return False
        q_tokens = cls._tokenize_location(query)
        t_tokens = cls._tokenize_location(target)
        if not q_tokens or not t_tokens:
            return False
        t_stems = {cls._stem_ru(t) for t in t_tokens}
        return all(
            cls._stem_ru(qt) in t_stems or any(qt in tt or tt in qt for tt in t_tokens)
            for qt in q_tokens
        )

    @classmethod
    def _matches_address(cls, query: str, target: str) -> bool:
        if not target:
            return False
        q_tokens = cls._tokenize_location(query)
        t_tokens = cls._tokenize_location(target)
        if not q_tokens or not t_tokens:
            return False
        t_stems = {cls._stem_ru(t) for t in t_tokens}
        for qt in q_tokens:
            if qt.isdigit():
                if qt not in t_tokens:
                    return False
            else:
                q_stem = cls._stem_ru(qt)
                if q_stem not in t_stems and not any(qt in tt or tt in qt for tt in t_tokens):
                    return False
        return True

    async def _calculate_price(
        self,
        apartment_id: str,
        check_in: date,
        check_out: date,
        guests: int,
        promo_code: str | None = None,
        extras: list[str] | None = None,
    ) -> dict[str, Any]:
        if self.today_fn and check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}

        assert self.apartments_repo is not None
        apartment = await maybe_await(self.apartments_repo.get_by_id(apartment_id))
        if not apartment:
            return {"ok": False, "error": "apartment_not_found"}

        if guests > apartment["max_guests"]:
            return {"ok": False, "error": f"too_many_guests (max {apartment['max_guests']})"}

        available = await maybe_await(
            self.apartments_repo.is_available(apartment["id"], check_in, check_out)
        )
        if not available:
            return {"ok": False, "error": "apartment_unavailable_for_dates"}

        nights = (check_out - check_in).days
        if nights <= 0:
            return {"ok": False, "error": "invalid_dates"}

        price_per_night = apartment["price_per_night"]
        cleaning_fee = apartment.get("cleaning_fee", 0)
        deposit = apartment.get("deposit", 0)
        base_total = price_per_night * nights

        discount = 0
        if promo_code and promo_code.strip().upper() == "ZOAN10":
            discount = int(base_total * 0.1)

        valid_extras = [e.strip() for e in (extras or []) if e.strip()]
        extras_cost = 1000 * len(valid_extras)
        total_price = base_total - discount + cleaning_fee + extras_cost

        return {
            "ok": True,
            "apartment_id": apartment["id"],
            "title": apartment["title"],
            "guests": guests,
            "nights": nights,
            "price_per_night": price_per_night,
            "cleaning_fee": cleaning_fee,
            "discount": discount,
            "extras_cost": extras_cost,
            "total_price": total_price,
            "deposit": deposit,
            "currency": "RUB",
        }

    async def _search_faq(self, query: str, apartment_id: str | None) -> dict[str, Any]:
        q_norm = query.lower().strip()
        is_faq_overview = any(
            phrase in q_norm
            for phrase in (
                "часто задаваем",
                "частые вопрос",
                "список вопрос",
                "какие вопрос",
                "что можно спрос",
                "faq",
            )
        )
        assert self.faq_repo is not None
        if is_faq_overview:
            questions: list[str] = []
            if hasattr(self.faq_repo, "list_questions"):
                questions = await maybe_await(self.faq_repo.list_questions())
            if questions:
                bullets = "\n".join(f"• {q}" for q in questions)
                return {
                    "ok": True,
                    "found": True,
                    "answer": f"Вот все частые вопросы:\n{bullets}\n\nНапишите любой из них или задайте вопрос своими словами — я сразу отвечу!",
                }

        apt: dict[str, Any] | None = None
        if apartment_id:
            assert self.apartments_repo is not None
            apt = await maybe_await(self.apartments_repo.get_by_id(apartment_id))
            if not apt:
                return {"ok": False, "error": "apartment_not_found"}

        faq_row = await maybe_await(self.faq_repo.search(query, apartment_id))
        if apt is not None:
            q_lower = query.lower()
            asks_capacity = any(tok in q_lower for tok in ("гост", "вмест", "человек", "спальн", "мест"))
            amenities_list = [
                "Wi-Fi" if str(a).lower() in ("wifi", "wi-fi") else str(a)
                for a in (apt.get("amenities") or [])
            ]
            amenities_text = ", ".join(amenities_list)
            desc_text = str(apt.get("description") or "").strip()
            renovation_text = str(apt.get("renovation_info") or "").strip()
            searchable_text = " ".join(
                part for part in (amenities_text, desc_text, renovation_text) if part
            ).lower()
            combined_info = "; ".join(
                part
                for part in (
                    f"Удобства: {amenities_text}" if amenities_text else "",
                    f"Ремонт/оснащение: {renovation_text}" if renovation_text else "",
                    desc_text,
                )
                if part
            )

            feature_groups: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
                ("кухня", ("кухн", "гарнитур"), ("кухн", "гарнитур", "плит")),
                ("Wi-Fi / интернет", ("wifi", "wi-fi", "вай", "интернет"), ("wifi", "wi-fi", "вай", "интернет")),
                ("парковка", ("парков",), ("парков", "паркинг")),
                ("кондиционер", ("кондиц",), ("кондиц",)),
                ("стиральная машина", ("стирал",), ("стирал",)),
                ("лифт", ("лифт",), ("лифт",)),
                ("мебель", ("мебел", "диван", "кроват", "шкаф", "стол"), ("мебел", "диван", "кроват", "шкаф", "стол")),
                ("балкон", ("балкон", "лоджи"), ("балкон", "лоджи")),
                ("телевизор", ("телевиз", "тв"), ("телевиз", "тв", "smart")),
                ("бытовая техника / посуда", ("фен", "утюг", "холодильн", "микроволн", "посуд", "чайник"), ("фен", "утюг", "холодильн", "микроволн", "посуд", "чайник")),
            )

            matched_features = [
                (label, any(m in searchable_text for m in search_stems))
                for label, q_stems, search_stems in feature_groups
                if any(qs in q_lower for qs in q_stems)
            ]

            if asks_capacity:
                default_answer = f"Квартира {apt['title']} ({apt['id']}) вмещает до {apt['max_guests']} гостей. {combined_info}".strip()
            elif matched_features:
                present = [lbl for lbl, ok in matched_features if ok]
                missing = [lbl for lbl, ok in matched_features if not ok]
                if present and not missing:
                    default_answer = f"По квартире {apt['title']} ({apt['id']}) указано ({', '.join(present)}): {combined_info}"
                elif missing and not present:
                    known_part = f" Из указанного в карточке: {combined_info.rstrip('.')}." if combined_info else ""
                    default_answer = (
                        f"В описании квартиры {apt['title']} ({apt['id']}) нет точной информации о наличии: {', '.join(missing)}.{known_part} "
                        "Могу уточнить у менеджера или собственника — написать «передать менеджеру»?"
                    )
                else:
                    default_answer = (
                        f"По квартире {apt['title']} ({apt['id']}) подтверждено: {', '.join(present)}; "
                        f"нет точных данных про: {', '.join(missing)}. ({combined_info})"
                    )
            elif "удобств" in q_lower:
                default_answer = (
                    f"По квартире {apt['title']} ({apt['id']}): {combined_info}"
                    if combined_info
                    else f"По квартире {apt['title']} ({apt['id']}) список удобств не заполнен — уточните у менеджера."
                )
            else:
                default_answer = combined_info or f"Квартира {apt['title']}, до {apt['max_guests']} гостей."

            return {
                "ok": True,
                "found": True,
                "apartment_id": apt["id"],
                "title": apt["title"],
                "deposit": apt.get("deposit", 0),
                "max_guests": apt["max_guests"],
                "amenities": amenities_list,
                "rules": desc_text,
                "answer": faq_row["answer"] if faq_row else default_answer,
            }
        if faq_row:
            return {"ok": True, "found": True, "answer": faq_row["answer"]}
        return {"ok": True, "found": False, "message": "Ответ по данному вопросу не найден в FAQ."}

    async def _create_lead(self, decision: AgentDecision, user_id: int | str | None) -> dict[str, Any]:
        if (
            decision.apartment_id
            and decision.check_in
            and decision.check_out
            and self.apartments_repo is not None
        ):
            apt = await maybe_await(self.apartments_repo.get_by_id(decision.apartment_id))
            if apt is not None:
                is_free = await maybe_await(
                    self.apartments_repo.is_available(apt["id"], decision.check_in, decision.check_out)
                )
                if not is_free:
                    booked_until = None
                    if hasattr(self.apartments_repo, "get_next_booking"):
                        try:
                            nb = await maybe_await(
                                self.apartments_repo.get_next_booking(apt["id"], decision.check_in, decision.check_out)
                            )
                        except TypeError:
                            nb = await maybe_await(self.apartments_repo.get_next_booking(apt["id"]))
                        if nb and nb.get("date_to"):
                            booked_until = nb["date_to"].isoformat()
                    return {
                        "ok": False,
                        "error": "apartment_unavailable_for_dates",
                        "apartment_id": apt["id"],
                        "title": apt["title"],
                        "booked_until": booked_until,
                        "message": "Выбранная квартира уже занята на указанные даты.",
                    }

        booking_id: int | None = None
        if (
            self.hold_dates_on_lead
            and decision.apartment_id
            and decision.check_in
            and decision.check_out
            and hasattr(self.apartments_repo, "add_booking")
        ):
            assert self.apartments_repo is not None
            booking_res = await maybe_await(
                self.apartments_repo.add_booking(
                    decision.apartment_id,
                    decision.check_in,
                    decision.check_out,
                    kind="booked",
                    comment=f"Заявка от пользователя {user_id or 'unknown'}",
                )
            )
            if not booking_res.get("ok"):
                return {
                    "ok": False,
                    "error": booking_res.get("error", "booking_date_conflict"),
                    "message": booking_res.get("message", "Выбранные даты уже заняты."),
                }
            booking_id = booking_res.get("booking_id")

        lead_data = {
            "user_id": str(user_id) if user_id is not None else "unknown",
            "summary": decision.summary,
            "name": decision.name,
            "phone": decision.phone,
            "preferred_contact": decision.preferred_contact,
            "apartment_id": decision.apartment_id,
            "check_in": decision.check_in,
            "check_out": decision.check_out,
            "guests": decision.guests,
            "budget_per_night": decision.budget_per_night,
            "notes": decision.notes,
        }
        assert self.leads_repo is not None
        lead_id = await maybe_await(self.leads_repo.create(lead_data))
        logger.info("Создана заявка %s для пользователя %s", lead_id, user_id)
        return {"ok": True, "lead_id": lead_id}

    async def _escalate(self, decision: AgentDecision, user_id: int | str | None) -> dict[str, Any]:
        esc_data = {
            "user_id": str(user_id) if user_id is not None else "unknown",
            "reason": decision.reason,
            "urgency": decision.urgency or "normal",
            "summary": decision.summary,
        }
        assert self.escalations_repo is not None
        ticket_id = await maybe_await(self.escalations_repo.create(esc_data))
        logger.warning("Эскалация %s для пользователя %s: %s", ticket_id, user_id, decision.reason)
        return {"ok": True, "ticket_id": ticket_id}

    async def find_available_apartments(
        self,
        check_in: date,
        check_out: date,
        district: str | None = None,
        max_price: int | None = None,
    ) -> dict[str, Any]:
        """Подбирает свободные квартиры на [check_in, check_out) без раскрытия внутренних дат заглушек."""
        if check_out <= check_in:
            return {"ok": False, "error": "invalid_dates"}
        assert self.apartments_repo is not None
        if not hasattr(self.apartments_repo, "find_available"):
            return {"ok": False, "error": "search_not_supported"}
        items = await maybe_await(
            self.apartments_repo.find_available(check_in, check_out, district=district, max_price=max_price)
        )
        return {"ok": True, "apartments": items, "count": len(items)}

    async def get_apartment_booked_until(self, apartment_id: str) -> dict[str, Any]:
        """Возвращает ближайший интервал занятости (date_to > CURRENT_DATE) для прямого вопроса."""
        assert self.apartments_repo is not None
        apt = await maybe_await(self.apartments_repo.get_by_id(apartment_id))
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if not hasattr(self.apartments_repo, "get_next_booking"):
            return {"ok": True, "apartment_id": apt["id"], "booked": False}
        nxt = await maybe_await(self.apartments_repo.get_next_booking(apt["id"]))
        if not nxt:
            return {"ok": True, "apartment_id": apt["id"], "booked": False}
        return {
            "ok": True,
            "apartment_id": apt["id"],
            "booked": True,
            "date_from": nxt["date_from"].isoformat(),
            "date_to": nxt["date_to"].isoformat(),
            "kind": nxt["kind"],
        }

    async def add_booking_stub(
        self,
        apartment_id: str,
        date_from: date,
        date_to: date,
        kind: str = "stub",
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Добавляет заглушку/бронь в календарь с обработкой конфликта дат (23P01)."""
        assert self.apartments_repo is not None
        if not hasattr(self.apartments_repo, "add_booking"):
            return {"ok": False, "error": "booking_write_not_supported"}
        return await maybe_await(
            self.apartments_repo.add_booking(apartment_id, date_from, date_to, kind=kind, comment=comment)
        )

    async def remove_booking_stub(
        self,
        booking_id: int | None = None,
        apartment_id: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict[str, Any]:
        """Удаляет заглушку/бронь из календаря."""
        assert self.apartments_repo is not None
        if not hasattr(self.apartments_repo, "remove_booking"):
            return {"ok": False, "error": "booking_write_not_supported"}
        removed = await maybe_await(
            self.apartments_repo.remove_booking(
                booking_id=booking_id,
                apartment_id=apartment_id,
                date_from=date_from,
                date_to=date_to,
            )
        )
        return {"ok": True, "removed": removed}

    async def confirm_lead_booking(
        self,
        lead_id: str,
        apartment_id: str | None = None,
        check_in: date | None = None,
        check_out: date | None = None,
    ) -> dict[str, Any]:
        """Подтверждает бронь по заявке менеджером и записывает её в public.apartment_bookings."""
        lead: dict[str, Any] | None = None
        if self.leads_repo is not None and hasattr(self.leads_repo, "get_by_id"):
            lead = await maybe_await(self.leads_repo.get_by_id(lead_id))

        apt_id = apartment_id or (lead.get("apartment_id") if lead else None)
        d_in = check_in or (lead.get("check_in") if lead else None)
        d_out = check_out or (lead.get("check_out") if lead else None)
        user_id = lead.get("user_id") if lead else None

        if isinstance(d_in, str):
            d_in = date.fromisoformat(d_in)
        if isinstance(d_out, str):
            d_out = date.fromisoformat(d_out)

        if not apt_id or not d_in or not d_out:
            return {
                "ok": False,
                "error": "missing_booking_parameters",
                "message": "В заявке не указаны квартира или даты заезда/выезда.",
            }

        booking_res = await self.add_booking_stub(
            str(apt_id),
            d_in,
            d_out,
            kind="booked",
            comment=f"Подтверждено менеджером по заявке {lead_id} (клиент {user_id or 'unknown'})",
        )
        if not booking_res.get("ok"):
            return booking_res

        if self.leads_repo is not None and hasattr(self.leads_repo, "update_status"):
            await maybe_await(self.leads_repo.update_status(lead_id, "confirmed"))

        return {
            "ok": True,
            "lead_id": lead_id,
            "booking_id": booking_res.get("booking_id"),
            "apartment_id": booking_res.get("apartment_id") or str(apt_id),
            "check_in": d_in.isoformat(),
            "check_out": d_out.isoformat(),
            "user_id": user_id,
        }

    async def reject_lead_booking(self, lead_id: str, reason: str) -> dict[str, Any]:
        """Отклоняет бронь по заявке менеджером с указанием причины (в apartment_bookings ничего не пишет)."""
        clean_reason = reason.strip() or "Без указания причины"
        lead: dict[str, Any] | None = None
        if self.leads_repo is not None and hasattr(self.leads_repo, "get_by_id"):
            lead = await maybe_await(self.leads_repo.get_by_id(lead_id))
        if self.leads_repo is not None and hasattr(self.leads_repo, "update_status"):
            await maybe_await(self.leads_repo.update_status(lead_id, "rejected", reject_reason=clean_reason))
        return {
            "ok": True,
            "lead_id": lead_id,
            "reason": clean_reason,
            "user_id": lead.get("user_id") if lead else None,
        }
