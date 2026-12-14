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
        return {
            "ok": True,
            "apartment_id": apartment["id"],
            "title": apartment["title"],
            "district": apartment.get("district"),
            "address": apartment.get("address"),
            "available": available,
            "check_in": check_in.isoformat(),
            "check_out": check_out.isoformat(),
        }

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
            if district and not self._matches_district(district, str(apt.get("district") or "")):
                continue
            if address and not self._matches_address(address, str(apt.get("address") or "")):
                continue
            matched.append(apt)

        dates_checked = bool(check_in and check_out)
        available_apartments: list[dict[str, Any]] = []
        for apt in matched:
            if guests is not None and guests > int(apt.get("max_guests") or 0):
                continue
            if dates_checked:
                assert check_in is not None and check_out is not None
                is_free = await maybe_await(
                    self.apartments_repo.is_available(apt["id"], check_in, check_out)
                )
                if not is_free:
                    continue
            available_apartments.append(
                {
                    "apartment_id": apt["id"],
                    "title": apt["title"],
                    "city": apt.get("city") or "",
                    "district": apt.get("district") or "",
                    "address": apt.get("address") or "Адрес уточняется",
                    "rooms": apt.get("rooms"),
                    "max_guests": apt.get("max_guests"),
                    "price_per_night": apt.get("price_per_night"),
                }
            )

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
        apt: dict[str, Any] | None = None
        if apartment_id:
            assert self.apartments_repo is not None
            apt = await maybe_await(self.apartments_repo.get_by_id(apartment_id))
            if not apt:
                return {"ok": False, "error": "apartment_not_found"}

        assert self.faq_repo is not None
        faq_row = await maybe_await(self.faq_repo.search(query, apartment_id))
        if apt is not None:
            return {
                "ok": True,
                "found": True,
                "apartment_id": apt["id"],
                "title": apt["title"],
                "deposit": apt.get("deposit", 0),
                "max_guests": apt["max_guests"],
                "rules": apt.get("description") or "",
                "answer": faq_row["answer"] if faq_row else (apt.get("description") or ""),
            }
        if faq_row:
            return {"ok": True, "found": True, "answer": faq_row["answer"]}
        return {"ok": True, "found": False, "message": "Ответ по данному вопросу не найден в FAQ."}

    async def _create_lead(self, decision: AgentDecision, user_id: int | str | None) -> dict[str, Any]:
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
