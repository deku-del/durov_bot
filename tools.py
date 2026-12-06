"""Реализация разрешённых инструментов (tools) для ассистента Zoan.

Бизнес-логика отделена от способа хранения данных через репозитории в storage.py:
по умолчанию используются память и JSONL-файлы, но можно без правок в коде
подключить SqliteStorage или собственный async/sync драйвер PostgreSQL/CRM.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from schemas import (
    CalculatePriceArgs,
    CheckAvailabilityArgs,
    CreateLeadArgs,
    EscalateArgs,
    GetApartmentArgs,
    SearchApartmentsArgs,
    SearchFaqArgs,
    ToolCall,
)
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

CITY_ALIASES: dict[str, str] = {
    "мск": "москва",
    "питер": "санкт петербург",
    "спб": "санкт петербург",
}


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

    def execute(self, tool_call: ToolCall, user_id: int | str) -> dict[str, Any]:
        """Синхронная точка входа для совместимости с простыми скриптами и тестами."""
        parsed = tool_call.parse_arguments()
        handlers = {
            "search_apartments": self._search_apartments_sync,
            "get_apartment": self._get_apartment_sync,
            "check_availability": self._check_availability_sync,
            "calculate_price": self._calculate_price_sync,
            "search_faq": self._search_faq_sync,
            "create_lead": lambda args: self._create_lead_sync(args, user_id),
            "escalate": lambda args: self._escalate_sync(args, user_id),
        }
        return handlers[tool_call.name](parsed)

    async def aexecute(self, tool_call: ToolCall, user_id: int | str) -> dict[str, Any]:
        """Асинхронная точка входа для ZoanEngine (поддерживает и sync, и async БД)."""
        parsed = tool_call.parse_arguments()
        handlers = {
            "search_apartments": self._search_apartments_async,
            "get_apartment": self._get_apartment_async,
            "check_availability": self._check_availability_async,
            "calculate_price": self._calculate_price_async,
            "search_faq": self._search_faq_async,
            "create_lead": lambda args: self._create_lead_async(args, user_id),
            "escalate": lambda args: self._escalate_async(args, user_id),
        }
        return await handlers[tool_call.name](parsed)

    # --- Синхронные обёртки (если подключены sync-репозитории) ---

    def _search_apartments_sync(self, args: SearchApartmentsArgs) -> dict[str, Any]:
        assert self.apartments_repo is not None
        all_apts = self.apartments_repo.list_apartments()
        assert isinstance(all_apts, list)
        return self._filter_and_sort_apartments(args, all_apts)

    def _get_apartment_sync(self, args: GetApartmentArgs) -> dict[str, Any]:
        assert self.apartments_repo is not None
        apt = self.apartments_repo.get_apartment(args.apartment_id)
        if apt is not None and not isinstance(apt, Apartment):
            raise TypeError("Sync execute() cannot be used with async repository")
        return self._format_apartment_details(apt)

    def _check_availability_sync(self, args: CheckAvailabilityArgs) -> dict[str, Any]:
        if self.today_fn and args.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = self.apartments_repo.get_apartment(args.apartment_id)
        if apt is not None and not isinstance(apt, Apartment):
            raise TypeError("Sync execute() cannot be used with async repository")
        return self._evaluate_availability(args, apt)

    def _calculate_price_sync(self, args: CalculatePriceArgs) -> dict[str, Any]:
        if self.today_fn and args.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = self.apartments_repo.get_apartment(args.apartment_id)
        if apt is not None and not isinstance(apt, Apartment):
            raise TypeError("Sync execute() cannot be used with async repository")
        return self._evaluate_price(args, apt)

    def _search_faq_sync(self, args: SearchFaqArgs) -> dict[str, Any]:
        if args.apartment_id:
            assert self.apartments_repo is not None
            apt = self.apartments_repo.get_apartment(args.apartment_id)
            if isinstance(apt, Apartment):
                return {"ok": True, "answer": apt.rules, "apartment_id": apt.id}
        assert self.faq_repo is not None
        answer = self.faq_repo.find_answer(args.query)
        assert answer is None or isinstance(answer, str)
        return self._format_faq_answer(answer)

    def _create_lead_sync(self, args: CreateLeadArgs, user_id: int | str) -> dict[str, Any]:
        record = self._build_lead_record(args, user_id)
        assert self.leads_repo is not None
        self.leads_repo.save_lead(record)
        logger.info("Created lead %s for user %s", record["lead_id"], user_id)
        return {"ok": True, "lead_id": record["lead_id"]}

    def _escalate_sync(self, args: EscalateArgs, user_id: int | str) -> dict[str, Any]:
        record = self._build_escalation_record(args, user_id)
        assert self.escalations_repo is not None
        self.escalations_repo.save_escalation(record)
        logger.warning("Escalation %s for user %s: %s", record["ticket_id"], user_id, args.reason)
        return {"ok": True, "ticket_id": record["ticket_id"]}

    # --- Асинхронные обработчики для ZoanEngine ---

    async def _search_apartments_async(self, args: SearchApartmentsArgs) -> dict[str, Any]:
        assert self.apartments_repo is not None
        all_apts = await maybe_await(self.apartments_repo.list_apartments())
        return self._filter_and_sort_apartments(args, all_apts)

    async def _get_apartment_async(self, args: GetApartmentArgs) -> dict[str, Any]:
        assert self.apartments_repo is not None
        apt = await maybe_await(self.apartments_repo.get_apartment(args.apartment_id))
        return self._format_apartment_details(apt)

    async def _check_availability_async(self, args: CheckAvailabilityArgs) -> dict[str, Any]:
        if self.today_fn and args.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = await maybe_await(self.apartments_repo.get_apartment(args.apartment_id))
        return self._evaluate_availability(args, apt)

    async def _calculate_price_async(self, args: CalculatePriceArgs) -> dict[str, Any]:
        if self.today_fn and args.check_in < self.today_fn():
            return {"ok": False, "error": "check_in_in_the_past"}
        assert self.apartments_repo is not None
        apt = await maybe_await(self.apartments_repo.get_apartment(args.apartment_id))
        return self._evaluate_price(args, apt)

    async def _search_faq_async(self, args: SearchFaqArgs) -> dict[str, Any]:
        if args.apartment_id:
            assert self.apartments_repo is not None
            apt = await maybe_await(self.apartments_repo.get_apartment(args.apartment_id))
            if apt:
                return {"ok": True, "answer": apt.rules, "apartment_id": apt.id}
        assert self.faq_repo is not None
        answer = await maybe_await(self.faq_repo.find_answer(args.query))
        return self._format_faq_answer(answer)

    async def _create_lead_async(self, args: CreateLeadArgs, user_id: int | str) -> dict[str, Any]:
        record = self._build_lead_record(args, user_id)
        assert self.leads_repo is not None
        await maybe_await(self.leads_repo.save_lead(record))
        logger.info("Created lead %s for user %s", record["lead_id"], user_id)
        return {"ok": True, "lead_id": record["lead_id"]}

    async def _escalate_async(self, args: EscalateArgs, user_id: int | str) -> dict[str, Any]:
        record = self._build_escalation_record(args, user_id)
        assert self.escalations_repo is not None
        await maybe_await(self.escalations_repo.save_escalation(record))
        logger.warning("Escalation %s for user %s: %s", record["ticket_id"], user_id, args.reason)
        return {"ok": True, "ticket_id": record["ticket_id"]}

    # --- Чистая бизнес-логика без привязки к БД ---

    def _filter_and_sort_apartments(
        self, args: SearchApartmentsArgs, all_apts: list[Apartment]
    ) -> dict[str, Any]:
        city_q = self._normalize_city(args.city)
        results: list[Apartment] = []
        for apt in all_apts:
            if city_q not in self._normalize_city(apt.city):
                continue
            if args.guests and apt.max_guests < args.guests:
                continue
            if args.rooms_min and apt.rooms < args.rooms_min:
                continue
            if args.rooms_max and apt.rooms > args.rooms_max:
                continue
            if args.price_max_per_night and apt.price_per_night > args.price_max_per_night:
                continue
            if args.districts and not self._matches_district(apt.district, args.districts):
                continue
            if args.amenities:
                # Нормализуем варианты написания (wifi / wi-fi / вайфай),
                # чтобы поиск не терял подходящие квартиры из-за формата строки от LLM.
                apt_am = [self._normalize_amenity(am) for am in apt.amenities]
                if not all(
                    any(self._normalize_amenity(req) in am for am in apt_am)
                    for req in args.amenities
                    if req.strip()
                ):
                    continue
            if args.check_in and args.check_out and not apt.is_available(args.check_in, args.check_out):
                continue
            results.append(apt)

        if args.sort == "price_asc":
            results.sort(key=lambda a: a.price_per_night)
        elif args.sort == "price_desc":
            results.sort(key=lambda a: a.price_per_night, reverse=True)
        elif args.sort == "rating_desc":
            results.sort(key=lambda a: a.rating, reverse=True)
        else:
            # По умолчанию ("recommended") сортируем по убыванию рейтинга, затем по цене.
            results.sort(key=lambda a: (-a.rating, a.price_per_night))

        return {
            "ok": True,
            "count": len(results),
            # Ограничиваем выдачу 5 вариантами, чтобы не перегружать контекстное окно LLM;
            # финальный отбор до <= 3 вариантов модель делает сама по правилам промпта.
            "apartments": [a.to_summary() for a in results[:5]],
        }

    @staticmethod
    def _format_apartment_details(apt: Apartment | None) -> dict[str, Any]:
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        return {"ok": True, "apartment": apt.to_details()}

    @staticmethod
    def _evaluate_availability(
        args: CheckAvailabilityArgs, apt: Apartment | None
    ) -> dict[str, Any]:
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if args.guests and args.guests > apt.max_guests:
            return {
                "ok": True,
                "available": False,
                "reason": f"Максимум гостей для этой квартиры: {apt.max_guests}",
            }
        available = apt.is_available(args.check_in, args.check_out)
        return {
            "ok": True,
            "apartment_id": apt.id,
            "title": apt.title,
            "available": available,
            "check_in": args.check_in.isoformat(),
            "check_out": args.check_out.isoformat(),
        }

    @staticmethod
    def _evaluate_price(args: CalculatePriceArgs, apt: Apartment | None) -> dict[str, Any]:
        """Считает итоговую стоимость проживания, скидку по промокоду и залог."""
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if args.guests > apt.max_guests:
            return {
                "ok": False,
                "error": f"too_many_guests (max {apt.max_guests})",
            }
        # Повторно проверяем доступность перед расчётом, чтобы не называть цену
        # на уже занятые даты.
        if not apt.is_available(args.check_in, args.check_out):
            return {"ok": False, "error": "apartment_unavailable_for_dates"}

        nights = (args.check_out - args.check_in).days
        base_total = nights * apt.price_per_night
        discount = 0
        # Промокод проверяем регистронезависимо, чтобы пользователю не мешали опечатки в регистре.
        if args.promo_code and args.promo_code.strip().upper() == "ZOAN10":
            discount = int(base_total * 0.1)

        valid_extras = [e.strip() for e in (args.extras or []) if e.strip()]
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
    def _format_faq_answer(answer: str | None) -> dict[str, Any]:
        if answer:
            return {"ok": True, "answer": answer}
        return {
            "ok": True,
            "answer": "Точные условия зависят от выбранной квартиры. Уточните объект или оставьте заявку менеджеру.",
        }

    @staticmethod
    def _build_lead_record(args: CreateLeadArgs, user_id: int | str) -> dict[str, Any]:
        # user_id берём из сессии Telegram, а не от LLM, чтобы модель не могла подменить
        # автора заявки (защита от prompt injection). UUID исключает коллизии ID после перезапуска.
        return {
            "lead_id": f"lead-{uuid4().hex[:8]}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user_id": str(user_id),
            **args.model_dump(mode="json"),
        }

    @staticmethod
    def _build_escalation_record(args: EscalateArgs, user_id: int | str) -> dict[str, Any]:
        return {
            "ticket_id": f"esc-{uuid4().hex[:8]}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user_id": str(user_id),
            **args.model_dump(mode="json"),
        }

    @staticmethod
    def _normalize_city(city: str) -> str:
        norm = re.sub(r"[\s\-]+", " ", city.strip().lower())
        return CITY_ALIASES.get(norm, norm)

    @staticmethod
    def _matches_district(apt_district: str, requested: list[str]) -> bool:
        def clean(text: str) -> str:
            cleaned = re.sub(r"\b(район|р-н|метро|м\.)\b", " ", text.lower())
            return re.sub(r"\s+", " ", cleaned).strip()

        apt_clean = clean(apt_district)
        for item in requested:
            req_clean = clean(item)
            if req_clean and (req_clean in apt_clean or apt_clean in req_clean):
                return True
        return False

    @staticmethod
    def _normalize_amenity(value: str) -> str:
        norm = value.strip().lower().replace("-", "").replace(" ", "")
        aliases = {"вайфай": "wifi", "стиралка": "стиральнаямашина"}
        return aliases.get(norm, norm)
