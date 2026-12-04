"""Реализация разрешённых инструментов (tools) для ассистента Zoan.

Сейчас данные хранятся в памяти (DEFAULT_APARTMENTS) и jsonl-файлах;
при переходе на реальную БД/CRM достаточно заменить методы внутри RentalTools,
не меняя их сигнатуры и формат возвращаемых словарей.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Apartment:
    id: str
    title: str
    city: str
    district: str
    rooms: int
    max_guests: int
    price_per_night: int
    deposit: int
    rating: float
    amenities: tuple[str, ...]
    rules: str
    booked_ranges: tuple[tuple[date, date], ...] = ()

    def is_available(self, check_in: date, check_out: date) -> bool:
        # Полуоткрытые интервалы [check_in, check_out): выезд одного гостя и заезд
        # следующего в один день (check_out == booked_start) не считаются пересечением.
        return all(
            check_out <= booked_start or check_in >= booked_end
            for booked_start, booked_end in self.booked_ranges
        )

    def to_summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "city": self.city,
            "district": self.district,
            "rooms": self.rooms,
            "max_guests": self.max_guests,
            "price_per_night": self.price_per_night,
            "rating": self.rating,
            "amenities": list(self.amenities),
        }

    def to_details(self) -> dict[str, Any]:
        data = self.to_summary()
        data["deposit"] = self.deposit
        data["rules"] = self.rules
        return data


DEFAULT_APARTMENTS: tuple[Apartment, ...] = (
    Apartment(
        id="apt-vlk-01",
        title="Уютная 2-комнатная на проспекте Мира",
        city="Владикавказ",
        district="Центр",
        rooms=2,
        max_guests=4,
        price_per_night=4200,
        deposit=3000,
        rating=4.9,
        amenities=("Wi-Fi", "кухня", "кондиционер", "стиральная машина", "балкон"),
        rules="Заезд с 14:00, выезд до 12:00. Без вечеринок и курения в квартире.",
        booked_ranges=((date(2026, 12, 10), date(2026, 12, 13)),),
    ),
    Apartment(
        id="apt-vlk-02",
        title="Студия у набережной Терека",
        city="Владикавказ",
        district="Промышленный",
        rooms=1,
        max_guests=2,
        price_per_night=3100,
        deposit=2000,
        rating=4.7,
        amenities=("Wi-Fi", "кухня", "парковка", "лифт"),
        rules="Заезд с 14:00, выезд до 12:00. Можно с небольшим питомцем по согласованию.",
    ),
    Apartment(
        id="apt-msk-01",
        title="Апартаменты на Тверской",
        city="Москва",
        district="Тверской",
        rooms=2,
        max_guests=4,
        price_per_night=7800,
        deposit=5000,
        rating=4.8,
        amenities=("Wi-Fi", "кухня", "кондиционер", "стиральная машина", "лифт"),
        rules="Заезд с 15:00, выезд до 12:00. Тихие часы после 23:00.",
        booked_ranges=((date(2026, 12, 20), date(2026, 12, 25)),),
    ),
    Apartment(
        id="apt-msk-02",
        title="Студия у метро Парк Культуры",
        city="Москва",
        district="Хамовники",
        rooms=1,
        max_guests=2,
        price_per_night=6500,
        deposit=4000,
        rating=4.9,
        amenities=("Wi-Fi", "кухня", "парковка", "кондиционер"),
        rules="Заезд с 14:00, выезд до 12:00. Курение запрещено.",
    ),
    Apartment(
        id="apt-spb-01",
        title="Светлая квартира у Невского проспекта",
        city="Санкт-Петербург",
        district="Центральный",
        rooms=2,
        max_guests=3,
        price_per_night=5900,
        deposit=4000,
        rating=4.85,
        amenities=("Wi-Fi", "кухня", "стиральная машина"),
        rules="Заезд с 14:00, выезд до 12:00. Без животных.",
    ),
)

FAQ_ENTRIES: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("засел", "выезд", "время", "чек-ин", "чекаут"),
        "Стандартное время заезда — с 14:00, выезда — до 12:00. Ранний заезд и поздний выезд возможны по согласованию с менеджером.",
    ),
    (
        ("залог", "депозит", "возврат"),
        "Залог зависит от квартиры (обычно от 2 000 до 5 000 ₽) и возвращается после выезда и проверки состояния жилья.",
    ),
    (
        ("отмен", "перенос", "возврат средств"),
        "Бесплатная отмена возможна не позднее чем за 3 суток до заезда. При более поздней отмене условия уточнит менеджер.",
    ),
    (
        ("питом", "животн", "собак", "кошк"),
        "Проживание с питомцами зависит от правил конкретной квартиры — уточните объект или оставьте заявку менеджеру.",
    ),
    (
        ("оплат", "карт", "налич", "документ", "отчетн"),
        "Оплата проходит через менеджера после подтверждения доступности. По запросу предоставляются отчётные документы.",
    ),
)


@dataclass
class RentalTools:
    apartments: tuple[Apartment, ...] = DEFAULT_APARTMENTS
    leads_log: Path | None = None
    escalations_log: Path | None = None
    leads: list[dict[str, Any]] = field(default_factory=list)
    escalations: list[dict[str, Any]] = field(default_factory=list)

    def _find_apartment(self, apartment_id: str) -> Apartment | None:
        target = apartment_id.strip().lower()
        return next((a for a in self.apartments if a.id.lower() == target), None)

    def execute(self, tool_call: ToolCall, user_id: int | str) -> dict[str, Any]:
        # Единая точка диспетчеризации гарантирует, что выполняются только разрешённые
        # инструменты из белого списка, а их аргументы уже провалидированы Pydantic.
        parsed = tool_call.parse_arguments()
        handlers = {
            "search_apartments": self._search_apartments,
            "get_apartment": self._get_apartment,
            "check_availability": self._check_availability,
            "calculate_price": self._calculate_price,
            "search_faq": self._search_faq,
            "create_lead": lambda args: self._create_lead(args, user_id),
            "escalate": lambda args: self._escalate(args, user_id),
        }
        return handlers[tool_call.name](parsed)

    def _search_apartments(self, args: SearchApartmentsArgs) -> dict[str, Any]:
        city_q = args.city.strip().lower()
        results: list[Apartment] = []
        for apt in self.apartments:
            if city_q not in apt.city.lower():
                continue
            if args.guests and apt.max_guests < args.guests:
                continue
            if args.rooms_min and apt.rooms < args.rooms_min:
                continue
            if args.rooms_max and apt.rooms > args.rooms_max:
                continue
            if args.price_max_per_night and apt.price_per_night > args.price_max_per_night:
                continue
            if args.districts and not any(d.lower() in apt.district.lower() for d in args.districts):
                continue
            if args.amenities:
                # Нормализуем варианты написания (например, wifi / wi-fi / вайфай),
                # чтобы поиск не терял подходящие квартиры из-за формата строки от LLM.
                apt_am = [self._normalize_amenity(am) for am in apt.amenities]
                if not all(
                    any(self._normalize_amenity(req) in am for am in apt_am)
                    for req in args.amenities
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

        return {
            "ok": True,
            "count": len(results),
            # Ограничиваем выдачу 5 вариантами, чтобы не перегружать контекстное окно LLM;
            # финальный отбор до <= 3 вариантов модель делает сама по правилам промпта.
            "apartments": [a.to_summary() for a in results[:5]],
        }

    def _get_apartment(self, args: GetApartmentArgs) -> dict[str, Any]:
        apt = self._find_apartment(args.apartment_id)
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        return {"ok": True, "apartment": apt.to_details()}

    def _check_availability(self, args: CheckAvailabilityArgs) -> dict[str, Any]:
        apt = self._find_apartment(args.apartment_id)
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

    def _calculate_price(self, args: CalculatePriceArgs) -> dict[str, Any]:
        """Считает итоговую стоимость проживания, скидку по промокоду и залог."""
        apt = self._find_apartment(args.apartment_id)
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

        extras_cost = 1000 * len(args.extras) if args.extras else 0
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

    def _search_faq(self, args: SearchFaqArgs) -> dict[str, Any]:
        """Ищет правила конкретной квартиры или общий ответ в базе FAQ."""
        # Если указан apartment_id и объект найден, приоритет отдаём правилам конкретной квартиры.
        if args.apartment_id:
            apt = self._find_apartment(args.apartment_id)
            if apt:
                return {"ok": True, "answer": apt.rules, "apartment_id": apt.id}

        q = args.query.lower()
        for keywords, answer in FAQ_ENTRIES:
            if any(kw in q for kw in keywords):
                return {"ok": True, "answer": answer}

        return {
            "ok": True,
            "answer": "Точные условия зависят от выбранной квартиры. Уточните объект или оставьте заявку менеджеру.",
        }

    def _create_lead(self, args: CreateLeadArgs, user_id: int | str) -> dict[str, Any]:
        # user_id берём из сессии Telegram, а не от LLM, чтобы модель не могла подменить
        # автора заявки (защита от prompt injection).
        record = {
            "lead_id": f"lead-{len(self.leads) + 1:04d}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user_id": str(user_id),
            **args.model_dump(mode="json"),
        }
        self.leads.append(record)
        self._append_jsonl(self.leads_log, record)
        logger.info("Created lead %s for user %s", record["lead_id"], user_id)
        return {"ok": True, "lead_id": record["lead_id"]}

    def _escalate(self, args: EscalateArgs, user_id: int | str) -> dict[str, Any]:
        """Фиксирует обращение для передачи живому оператору (с уровнем срочности)."""
        record = {
            "ticket_id": f"esc-{len(self.escalations) + 1:04d}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "user_id": str(user_id),
            **args.model_dump(mode="json"),
        }
        self.escalations.append(record)
        self._append_jsonl(self.escalations_log, record)
        logger.warning("Escalation %s for user %s: %s", record["ticket_id"], user_id, args.reason)
        return {"ok": True, "ticket_id": record["ticket_id"]}

    @staticmethod
    def _normalize_amenity(value: str) -> str:
        norm = value.strip().lower().replace("-", "").replace(" ", "")
        aliases = {"вайфай": "wifi", "стиралка": "стиральнаямашина"}
        return aliases.get(norm, norm)

    @staticmethod
    def _append_jsonl(path: Path | None, record: dict[str, Any]) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
