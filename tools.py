"""Реализация разрешённых действий (whitelist) для ассистента Zoan.

Поддерживает плоский контракт AgentDecision из раздела 5.8 Project Structure.md:
check_availability, calculate_price, search_faq, create_lead, escalate.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from schemas import AgentDecision
from storage import (
    DEFAULT_APARTMENTS,
    FAQ_ENTRIES,
    Apartment,
    ApartmentRepository,
    EscalationRepository,
    FaqRepository,
    InMemoryApartmentRepository,
    InMemoryFaqRepository,
    JsonlRecordRepository,
    LeadRepository,
    maybe_await,
)

logger = logging.getLogger(__name__)


@dataclass
class RentalTools:
    apartments: tuple[Apartment, ...] = DEFAULT_APARTMENTS
    leads_log: Path | None = None
    escalations_log: Path | None = None
    today_fn: Callable[[], date] | None = None
    apartments_repo: ApartmentRepository | None = None
    faq_repo: FaqRepository | None = None
    leads_repo: LeadRepository | None = None
    escalations_repo: EscalationRepository | None = None
    leads: list[dict[str, Any]] = field(default_factory=list)
    escalations: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.apartments_repo is None:
            self.apartments_repo = InMemoryApartmentRepository(self.apartments)
        if self.faq_repo is None:
            self.faq_repo = InMemoryFaqRepository(FAQ_ENTRIES)
        if self.leads_repo is None:
            self.leads_repo = JsonlRecordRepository(log_path=self.leads_log, records=self.leads)
        if self.escalations_repo is None:
            self.escalations_repo = JsonlRecordRepository(
                log_path=self.escalations_log, records=self.escalations
            )

    def execute(self, decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        """Синхронная точка входа (whitelist разрешённых действий)."""
        validated = AgentDecision.model_validate(decision.model_dump())
        handlers = {
            "check_availability": self._check_availability_sync,
            "calculate_price": self._calculate_price_sync,
            "search_faq": self._search_faq_sync,
            "create_lead": lambda d: self._create_lead_sync(d, user_id),
            "escalate": lambda d: self._escalate_sync(d, user_id),
        }
        handler = handlers.get(validated.action)
        if handler is None:
            raise ValueError(f"Action '{validated.action}' is not executable")
        return handler(validated)

    async def aexecute(self, decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        """Асинхронная точка входа для ZoanEngine (поддерживает и sync, и async БД)."""
        validated = AgentDecision.model_validate(decision.model_dump())
        handlers = {
            "check_availability": self._check_availability_async,
            "calculate_price": self._calculate_price_async,
            "search_faq": self._search_faq_async,
            "create_lead": lambda d: self._create_lead_async(d, user_id),
            "escalate": lambda d: self._escalate_async(d, user_id),
        }
        handler = handlers.get(validated.action)
        if handler is None:
            raise ValueError(f"Action '{validated.action}' is not executable")
        return await handler(validated)

    # --- Синхронные обработчики ---

    def _check_availability_sync(self, decision: AgentDecision) -> dict[str, Any]:
        assert decision.apartment_id and decision.check_in and decision.check_out
        if self.today_fn and decision.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = self.apartments_repo.get_apartment(decision.apartment_id)
        if apt is not None and not isinstance(apt, Apartment):
            raise TypeError("Sync execute() cannot be used with async repository")
        return self._evaluate_availability(decision, apt)

    def _calculate_price_sync(self, decision: AgentDecision) -> dict[str, Any]:
        assert decision.apartment_id and decision.check_in and decision.check_out and decision.guests
        if self.today_fn and decision.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = self.apartments_repo.get_apartment(decision.apartment_id)
        if apt is not None and not isinstance(apt, Apartment):
            raise TypeError("Sync execute() cannot be used with async repository")
        return self._evaluate_price(decision, apt)

    def _search_faq_sync(self, decision: AgentDecision) -> dict[str, Any]:
        assert decision.query
        apt: Apartment | None = None
        if decision.apartment_id:
            assert self.apartments_repo is not None
            res = self.apartments_repo.get_apartment(decision.apartment_id)
            if res is not None and not isinstance(res, Apartment):
                raise TypeError("Sync execute() cannot be used with async repository")
            apt = res
        assert self.faq_repo is not None
        faq_answer = self.faq_repo.find_answer(decision.query)
        assert faq_answer is None or isinstance(faq_answer, str)
        return self._format_faq_result(decision, apt, faq_answer)

    def _create_lead_sync(self, decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        record = self._build_lead_record(decision, user_id)
        assert self.leads_repo is not None
        self.leads_repo.save_lead(record)
        logger.info("Created lead %s for user %s", record["lead_id"], user_id)
        return {"ok": True, "lead_id": record["lead_id"]}

    def _escalate_sync(self, decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        record = self._build_escalation_record(decision, user_id)
        assert self.escalations_repo is not None
        self.escalations_repo.save_escalation(record)
        logger.warning("Escalation %s for user %s: %s", record["ticket_id"], user_id, decision.reason)
        return {"ok": True, "ticket_id": record["ticket_id"]}

    # --- Асинхронные обработчики ---

    async def _check_availability_async(self, decision: AgentDecision) -> dict[str, Any]:
        assert decision.apartment_id and decision.check_in and decision.check_out
        if self.today_fn and decision.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = await maybe_await(self.apartments_repo.get_apartment(decision.apartment_id))
        return self._evaluate_availability(decision, apt)

    async def _calculate_price_async(self, decision: AgentDecision) -> dict[str, Any]:
        assert decision.apartment_id and decision.check_in and decision.check_out and decision.guests
        if self.today_fn and decision.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = await maybe_await(self.apartments_repo.get_apartment(decision.apartment_id))
        return self._evaluate_price(decision, apt)

    async def _search_faq_async(self, decision: AgentDecision) -> dict[str, Any]:
        assert decision.query
        apt: Apartment | None = None
        if decision.apartment_id:
            assert self.apartments_repo is not None
            apt = await maybe_await(self.apartments_repo.get_apartment(decision.apartment_id))
        assert self.faq_repo is not None
        faq_answer = await maybe_await(self.faq_repo.find_answer(decision.query))
        return self._format_faq_result(decision, apt, faq_answer)

    async def _create_lead_async(self, decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        record = self._build_lead_record(decision, user_id)
        assert self.leads_repo is not None
        await maybe_await(self.leads_repo.save_lead(record))
        logger.info("Created lead %s for user %s", record["lead_id"], user_id)
        return {"ok": True, "lead_id": record["lead_id"]}

    async def _escalate_async(self, decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        record = self._build_escalation_record(decision, user_id)
        assert self.escalations_repo is not None
        await maybe_await(self.escalations_repo.save_escalation(record))
        logger.warning("Escalation %s for user %s: %s", record["ticket_id"], user_id, decision.reason)
        return {"ok": True, "ticket_id": record["ticket_id"]}

    # --- Чистая бизнес-логика ---

    @staticmethod
    def _evaluate_availability(decision: AgentDecision, apt: Apartment | None) -> dict[str, Any]:
        assert decision.check_in and decision.check_out
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if decision.guests and decision.guests > apt.max_guests:
            return {
                "ok": True,
                "apartment_id": apt.id,
                "title": apt.title,
                "available": False,
                "reason": f"Максимум гостей для этой квартиры: {apt.max_guests}",
            }
        available = apt.is_available(decision.check_in, decision.check_out)
        return {
            "ok": True,
            "apartment_id": apt.id,
            "title": apt.title,
            "available": available,
            "check_in": decision.check_in.isoformat(),
            "check_out": decision.check_out.isoformat(),
        }

    @staticmethod
    def _evaluate_price(decision: AgentDecision, apt: Apartment | None) -> dict[str, Any]:
        assert decision.check_in and decision.check_out and decision.guests
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if decision.guests > apt.max_guests:
            return {"ok": False, "error": f"too_many_guests (max {apt.max_guests})"}
        if not apt.is_available(decision.check_in, decision.check_out):
            return {"ok": False, "error": "apartment_unavailable_for_dates"}

        nights = (decision.check_out - decision.check_in).days
        base_total = nights * apt.price_per_night
        discount = 0
        if decision.promo_code and decision.promo_code.strip().upper() == "ZOAN10":
            discount = int(base_total * 0.1)

        valid_extras = [e.strip() for e in decision.extras if e.strip()]
        extras_cost = 1000 * len(valid_extras)
        total = base_total - discount + extras_cost

        return {
            "ok": True,
            "apartment_id": apt.id,
            "title": apt.title,
            "nights": nights,
            "price_per_night": apt.price_per_night,
            "discount": discount,
            "extras_cost": extras_cost,
            "total_price": total,
            "deposit": apt.deposit,
            "currency": "RUB",
        }

    @staticmethod
    def _format_faq_result(
        decision: AgentDecision, apt: Apartment | None, faq_answer: str | None
    ) -> dict[str, Any]:
        if decision.apartment_id and not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if apt is not None:
            return {
                "ok": True,
                "found": True,
                "apartment_id": apt.id,
                "title": apt.title,
                "deposit": apt.deposit,
                "max_guests": apt.max_guests,
                "rules": apt.rules,
                "answer": faq_answer or apt.rules,
            }
        if faq_answer:
            return {"ok": True, "found": True, "answer": faq_answer}
        return {
            "ok": True,
            "found": False,
            "message": "Точного ответа по этому вопросу в FAQ нет.",
        }

    @staticmethod
    def _build_lead_record(decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        # user_id берётся строго из сессии канала, а не от LLM.
        return {
            "lead_id": f"lead-{uuid4().hex[:8]}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user_id": str(user_id),
            "summary": decision.summary,
            "name": decision.name,
            "phone": decision.phone,
            "preferred_contact": decision.preferred_contact,
            "apartment_id": decision.apartment_id,
            "check_in": decision.check_in.isoformat() if decision.check_in else None,
            "check_out": decision.check_out.isoformat() if decision.check_out else None,
            "guests": decision.guests,
            "budget_per_night": decision.budget_per_night,
            "notes": decision.notes,
        }

    @staticmethod
    def _build_escalation_record(decision: AgentDecision, user_id: int | str) -> dict[str, Any]:
        return {
            "ticket_id": f"esc-{uuid4().hex[:8]}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user_id": str(user_id),
            "reason": decision.reason,
            "urgency": decision.urgency,
            "summary": decision.summary,
        }
