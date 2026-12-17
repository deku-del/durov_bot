# filename: storage.py
"""Слой хранения данных: in-memory (без БД) и PostgreSQL (asyncpg)."""

from __future__ import annotations

import inspect
import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Awaitable, Protocol, TypeVar
from uuid import uuid4

if TYPE_CHECKING:
    import asyncpg
else:
    try:
        import asyncpg
    except ImportError:  # pragma: no cover
        asyncpg = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def maybe_await(value: T | Awaitable[T]) -> T:
    """Унифицирует вызов синхронных и асинхронных репозиториев."""
    if inspect.isawaitable(value):
        return await value
    return value


class ApartmentRepository(Protocol):
    def get_by_id(self, apartment_id: str) -> dict[str, Any] | None | Awaitable[dict[str, Any] | None]: ...
    def get_all(self) -> list[dict[str, Any]] | Awaitable[list[dict[str, Any]]]: ...
    def is_available(
        self, apartment_id: str, check_in: date, check_out: date
    ) -> bool | Awaitable[bool]: ...


def parse_apartment_ref(apartment_id: str | int) -> int | None:
    """Преобразует 'apt-01', '1', '02' в числовой номер квартиры (1, 2, ...)."""
    if isinstance(apartment_id, int):
        return apartment_id if apartment_id > 0 else None
    raw = str(apartment_id).strip().lower()
    if raw.isdigit():
        val = int(raw)
        return val if val > 0 else None
    if raw.startswith("apt-"):
        tail = raw[4:].strip()
        if tail.isdigit():
            val = int(tail)
            return val if val > 0 else None
    return None


class FaqRepository(Protocol):
    def search(
        self, query: str, apartment_id: str | None = None
    ) -> dict[str, Any] | None | Awaitable[dict[str, Any] | None]: ...


class LeadRepository(Protocol):
    def create(self, lead: dict[str, Any]) -> str | Awaitable[str]: ...


class EscalationRepository(Protocol):
    def create(self, escalation: dict[str, Any]) -> str | Awaitable[str]: ...


class SessionStore(Protocol):
    def get(self, user_id: int | str) -> dict[str, Any] | None | Awaitable[dict[str, Any] | None]: ...
    def save(self, user_id: int | str, data: dict[str, Any]) -> None | Awaitable[None]: ...
    def delete(self, user_id: int | str) -> None | Awaitable[None]: ...


DEFAULT_APARTMENTS_DATA: tuple[dict[str, Any], ...] = (
    {
        "id": "apt-01",
        "title": "Уютная студия в центре",
        "city": "Москва",
        "district": "Центральный",
        "address": "г. Москва, ул. Тверская, д. 12, кв. 45",
        "rooms": 1,
        "max_guests": 2,
        "price_per_night": 3500,
        "cleaning_fee": 500,
        "deposit": 5000,
        "rating": 4.8,
        "amenities": ["wifi", "кухня", "кондиционер"],
        "description": "Светлая студия рядом с метро. Заезд с 14:00, выезд до 12:00.",
        "booked_ranges": ((date(2027, 7, 1), date(2027, 7, 5)),),
    },
    {
        "id": "apt-02",
        "title": "Просторная двушка",
        "city": "Москва",
        "district": "Арбат",
        "address": "г. Москва, ул. Арбат, д. 24, кв. 10",
        "rooms": 2,
        "max_guests": 4,
        "price_per_night": 5500,
        "cleaning_fee": 800,
        "deposit": 10000,
        "rating": 4.9,
        "amenities": ["wifi", "кухня", "стиральная машина", "парковка"],
        "description": "Двухкомнатная квартира в историческом центре. Заезд с 14:00, выезд до 12:00.",
        "booked_ranges": ((date(2027, 6, 10), date(2027, 6, 14)),),
    },
    {
        "id": "apt-03",
        "title": "Лофт с видом на город",
        "city": "Санкт-Петербург",
        "district": "Невский",
        "address": "г. Санкт-Петербург, Невский проспект, д. 85, кв. 14",
        "rooms": 1,
        "max_guests": 3,
        "price_per_night": 4500,
        "cleaning_fee": 600,
        "deposit": 8000,
        "rating": 4.7,
        "amenities": ["wifi", "кухня", "лифт"],
        "description": "Стильный лофт в центре Петербурга. Без вечеринок и курения.",
        "booked_ranges": (),
    },
    {
        "id": "apt-04",
        "title": "Светлая двушка на Петровке",
        "city": "Москва",
        "district": "Центральный",
        "address": "г. Москва, ул. Петровка, д. 19, кв. 8",
        "rooms": 2,
        "max_guests": 4,
        "price_per_night": 4800,
        "cleaning_fee": 700,
        "deposit": 7000,
        "rating": 4.85,
        "amenities": ["wifi", "кухня", "кондиционер", "лифт"],
        "description": "Просторная квартира рядом с Большим театром. Заезд с 14:00, выезд до 12:00.",
        "booked_ranges": (),
    },
    {
        "id": "apt-05",
        "title": "Тихая студия в переулках Арбата",
        "city": "Москва",
        "district": "Арбат",
        "address": "г. Москва, Староконюшенный пер., д. 5, кв. 12",
        "rooms": 1,
        "max_guests": 3,
        "price_per_night": 4200,
        "cleaning_fee": 600,
        "deposit": 6000,
        "rating": 4.75,
        "amenities": ["wifi", "кухня", "стиральная машина"],
        "description": "Уютная квартира в тихом переулке рядом со станцией Арбатская. Заезд с 14:00, выезд до 12:00.",
        "booked_ranges": (),
    },
    {
        "id": "apt-06",
        "title": "Двушка у Московского вокзала",
        "city": "Санкт-Петербург",
        "district": "Невский",
        "address": "г. Санкт-Петербург, ул. Восстания, д. 18, кв. 7",
        "rooms": 2,
        "max_guests": 4,
        "price_per_night": 5200,
        "cleaning_fee": 700,
        "deposit": 8000,
        "rating": 4.8,
        "amenities": ["wifi", "кухня", "посудомоечная машина"],
        "description": "Двухкомнатная квартира в пешей доступности от Невского проспекта. Заезд с 14:00, выезд до 12:00.",
        "booked_ranges": (),
    },
)

DEFAULT_FAQ_DATA: tuple[dict[str, Any], ...] = (
    {
        "question": "Можно ли с животными?",
        "answer": "Да, мы разрешаем проживание с небольшими домашними животными (до 10 кг). Дополнительная уборка: 1500 ₽.",
        "apartment_id": None,
        "keywords": ["животн", "собак", "кот", "питом"],
    },
    {
        "question": "Какой залог?",
        "answer": "Залог составляет от 5000 до 10000 ₽ в зависимости от квартиры. Возвращается при выезде, если нет повреждений.",
        "apartment_id": None,
        "keywords": ["залог", "депозит", "возврат"],
    },
    {
        "question": "Во сколько заезд и выезд?",
        "answer": "Заезд с 14:00, выезд до 12:00. Ранний заезд или поздний выезд обсуждаются индивидуально.",
        "apartment_id": None,
        "keywords": ["заезд", "выезд", "время", "checkout", "checkin"],
    },
    {
        "question": "Можно ли курить?",
        "answer": "Курение в квартирах запрещено. Штраф за нарушение: 5000 ₽.",
        "apartment_id": None,
        "keywords": ["курени", "курит", "сигарет", "штраф"],
    },
)


class InMemoryApartmentRepository:
    def __init__(self, apartments: tuple[dict[str, Any], ...] = DEFAULT_APARTMENTS_DATA) -> None:
        self._apartments = {a["id"].lower(): dict(a) for a in apartments}

    def get_by_id(self, apartment_id: str) -> dict[str, Any] | None:
        return self._apartments.get(apartment_id.strip().lower())

    def get_all(self) -> list[dict[str, Any]]:
        return sorted(self._apartments.values(), key=lambda a: a["rating"], reverse=True)

    def is_available(self, apartment_id: str, check_in: date, check_out: date) -> bool:
        apt = self.get_by_id(apartment_id)
        if not apt:
            return False
        return all(
            check_out <= start_d or check_in >= end_d
            for start_d, end_d in apt.get("booked_ranges", ())
        )

    def find_available(
        self,
        check_in: date,
        check_out: date,
        district: str | None = None,
        max_price: int | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for apt in self.get_all():
            if district and district.strip().lower() not in str(apt.get("district") or "").lower():
                continue
            if max_price is not None and int(apt.get("price_per_night") or 0) > max_price:
                continue
            if self.is_available(apt["id"], check_in, check_out):
                results.append(
                    {
                        "id": apt["id"],
                        "title": apt["title"],
                        "district": apt.get("district"),
                        "rooms": apt.get("rooms"),
                        "price_per_night": apt["price_per_night"],
                        "deposit": apt.get("deposit", 0),
                    }
                )
        return results

    def get_next_booking(self, apartment_id: str) -> dict[str, Any] | None:
        apt = self.get_by_id(apartment_id)
        if not apt:
            return None
        today = date.today()
        upcoming = sorted(
            (s, e) for s, e in apt.get("booked_ranges", ()) if e > today
        )
        if not upcoming:
            return None
        return {
            "apartment_id": apt["id"],
            "date_from": upcoming[0][0],
            "date_to": upcoming[0][1],
            "kind": "booked",
        }

    def add_booking(
        self,
        apartment_id: str,
        date_from: date,
        date_to: date,
        kind: str = "stub",
        comment: str | None = None,
    ) -> dict[str, Any]:
        apt = self.get_by_id(apartment_id)
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        if date_to <= date_from:
            return {"ok": False, "error": "invalid_dates"}
        if not self.is_available(apt["id"], date_from, date_to):
            return {
                "ok": False,
                "error": "booking_date_conflict",
                "message": "Выбранные даты пересекаются с существующей бронью или заглушкой.",
            }
        ranges = list(apt.get("booked_ranges", ()))
        ranges.append((date_from, date_to))
        apt["booked_ranges"] = tuple(ranges)
        return {"ok": True, "booking_id": len(ranges), "apartment_id": apt["id"]}


class InMemoryFaqRepository:
    def __init__(self, entries: tuple[dict[str, Any], ...] = DEFAULT_FAQ_DATA) -> None:
        self._entries = list(entries)

    def search(self, query: str, apartment_id: str | None = None) -> dict[str, Any] | None:
        q = query.lower()
        for row in self._entries:
            if apartment_id and row.get("apartment_id") not in (None, apartment_id):
                continue
            keywords = row.get("keywords") or []
            if any(kw in q for kw in keywords) or q in row["question"].lower() or q in row["answer"].lower():
                return dict(row)
        return None


@dataclass
class InMemoryRecordRepository:
    records: list[dict[str, Any]] = field(default_factory=list)

    def create(self, record: dict[str, Any]) -> str:
        rec_id = f"rec-{uuid4().hex[:8]}"
        self.records.append({"id": rec_id, **record})
        return rec_id


class InMemorySessionStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}

    def get(self, user_id: int | str) -> dict[str, Any] | None:
        return self._data.get(str(user_id))

    def save(self, user_id: int | str, data: dict[str, Any]) -> None:
        self._data[str(user_id)] = data

    def delete(self, user_id: int | str) -> None:
        self._data.pop(str(user_id), None)


class PostgresStorage:
    """PostgreSQL хранилище для диалогов, сообщений, сессий и доменных данных."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None

    async def initialize(self) -> None:
        if asyncpg is None:
            raise RuntimeError("Пакет asyncpg не установлен. Установите asyncpg для работы с PostgreSQL.")
        self._pool = await asyncpg.create_pool(dsn=self._dsn)
        await self._create_tables()
        await self._seed_demo_data()

    async def _create_tables(self) -> None:
        """Создаёт только служебные таблицы бота, не затрагивая public.apartments и public.apartment_bookings."""
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    user_id VARCHAR(255) NOT NULL,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    conversation_id UUID REFERENCES conversations(id) ON DELETE CASCADE,
                    role VARCHAR(50) NOT NULL,
                    content TEXT NOT NULL,
                    external_message_id VARCHAR(255) UNIQUE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    user_id VARCHAR(255) PRIMARY KEY,
                    data JSONB NOT NULL,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS apartments (
                    id VARCHAR(50) PRIMARY KEY,
                    title VARCHAR(255) NOT NULL,
                    city VARCHAR(100) NOT NULL,
                    district VARCHAR(100),
                    address VARCHAR(255),
                    rooms INT NOT NULL,
                    max_guests INT NOT NULL,
                    price_per_night INT NOT NULL,
                    cleaning_fee INT DEFAULT 0,
                    deposit INT DEFAULT 0,
                    rating FLOAT DEFAULT 0,
                    amenities JSONB DEFAULT '[]'::jsonb,
                    description TEXT
                );

                ALTER TABLE apartments ADD COLUMN IF NOT EXISTS address VARCHAR(255);

                CREATE TABLE IF NOT EXISTS booked_ranges (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    apartment_id VARCHAR(50) REFERENCES apartments(id) ON DELETE CASCADE,
                    check_in DATE NOT NULL,
                    check_out DATE NOT NULL,
                    UNIQUE(apartment_id, check_in, check_out)
                );

                CREATE TABLE IF NOT EXISTS faq_entries (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    apartment_id VARCHAR(50) REFERENCES apartments(id) ON DELETE CASCADE,
                    keywords JSONB DEFAULT '[]'::jsonb
                );

                CREATE TABLE IF NOT EXISTS leads (
                    id VARCHAR(64) PRIMARY KEY,
                    user_id VARCHAR(255) NOT NULL,
                    summary TEXT NOT NULL,
                    name VARCHAR(255),
                    phone VARCHAR(50),
                    preferred_contact VARCHAR(50),
                    apartment_id VARCHAR(50),
                    check_in DATE,
                    check_out DATE,
                    guests INT,
                    budget_per_night INT,
                    notes TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS escalations (
                    id VARCHAR(64) PRIMARY KEY,
                    user_id VARCHAR(255) NOT NULL,
                    conversation_id UUID,
                    reason TEXT NOT NULL,
                    urgency VARCHAR(50) DEFAULT 'normal',
                    summary TEXT,
                    status VARCHAR(50) DEFAULT 'pending',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
                CREATE INDEX IF NOT EXISTS idx_messages_external_id ON messages(external_message_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_booked_ranges_apartment ON booked_ranges(apartment_id);
                """
            )

    async def _seed_demo_data(self) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            count = await conn.fetchval("SELECT COUNT(*) FROM apartments")
            if count > 0:
                return

            await conn.executemany(
                """
                INSERT INTO apartments
                (id, title, city, district, address, rooms, max_guests, price_per_night, cleaning_fee, deposit, rating, amenities, description)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb, $13)
                """,
                [
                    (
                        apt["id"],
                        apt["title"],
                        apt["city"],
                        apt["district"],
                        apt.get("address"),
                        apt["rooms"],
                        apt["max_guests"],
                        apt["price_per_night"],
                        apt["cleaning_fee"],
                        apt["deposit"],
                        apt["rating"],
                        json.dumps(apt["amenities"], ensure_ascii=False),
                        apt["description"],
                    )
                    for apt in DEFAULT_APARTMENTS_DATA
                ],
            )

            await conn.executemany(
                """
                INSERT INTO faq_entries (question, answer, keywords)
                VALUES ($1, $2, $3::jsonb)
                """,
                [
                    (
                        item["question"],
                        item["answer"],
                        json.dumps(item["keywords"], ensure_ascii=False),
                    )
                    for item in DEFAULT_FAQ_DATA
                ],
            )

            booked_rows = [
                (apt["id"], start_d, end_d)
                for apt in DEFAULT_APARTMENTS_DATA
                for start_d, end_d in apt["booked_ranges"]
            ]
            if booked_rows:
                await conn.executemany(
                    "INSERT INTO booked_ranges (apartment_id, check_in, check_out) VALUES ($1, $2, $3)",
                    booked_rows,
                )

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()


class PostgresSessionStore:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def get(self, user_id: int | str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow("SELECT data FROM sessions WHERE user_id = $1", str(user_id))
            if not row:
                return None
            raw = row["data"]
            return json.loads(raw) if isinstance(raw, str) else raw

    async def save(self, user_id: int | str, data: dict[str, Any]) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO sessions (user_id, data, updated_at)
                VALUES ($1, $2::jsonb, NOW())
                ON CONFLICT (user_id) DO UPDATE SET data = $2::jsonb, updated_at = NOW()
                """,
                str(user_id),
                json.dumps(data, ensure_ascii=False),
            )

    async def delete(self, user_id: int | str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute("DELETE FROM sessions WHERE user_id = $1", str(user_id))


class PostgresApartmentRepository:
    """Репозиторий для реальных таблиц public.apartments и public.apartment_bookings (rentals_db)."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @staticmethod
    def _row_to_apartment(row: Any) -> dict[str, Any]:
        r = dict(row)
        db_id = int(r["id"])
        num = int(r["num_in_sheet"]) if r.get("num_in_sheet") is not None else db_id
        address = str(r.get("address") or "")
        district = r.get("district")
        title = f"{address} ({district})" if district else address
        rooms_raw = str(r.get("rooms") or "").strip()
        rooms_digits = "".join(ch for ch in rooms_raw if ch.isdigit())
        rooms_int = int(rooms_digits) if rooms_digits else 1
        max_guests = max(4, rooms_int * 2)
        description_parts = [p for p in (r.get("amenities_rules"), r.get("notes")) if p]
        return {
            "id": f"apt-{num:02d}",
            "db_id": db_id,
            "num_in_sheet": num,
            "title": title,
            "address": address,
            "district": district,
            "rooms": rooms_raw or str(rooms_int),
            "area_sqm": float(r["area_sqm"]) if r.get("area_sqm") is not None else None,
            "floor_info": r.get("floor_info"),
            "renovation_info": r.get("renovation_info"),
            "max_guests": max_guests,
            "price_per_night": int(round(float(r["price_per_night"]))),
            "cleaning_fee": int(round(float(r["extra_fees_amount"]))) if r.get("extra_fees_amount") is not None else 0,
            "extra_fees_note": r.get("extra_fees_note"),
            "deposit": int(round(float(r["deposit_amount"]))) if r.get("deposit_amount") is not None else 0,
            "deposit_note": r.get("deposit_note"),
            "status": r.get("status"),
            "description": "; ".join(description_parts),
        }

    async def get_by_id(self, apartment_id: str) -> dict[str, Any] | None:
        num = parse_apartment_ref(apartment_id)
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM apartments WHERE LOWER(id) = LOWER($1)",
                apartment_id.strip(),
            )
            return dict(row) if row else None

    async def get_all(self) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM apartments ORDER BY rating DESC")
            return [dict(row) for row in rows]

    async def is_available(self, apartment_id: str, check_in: date, check_out: date) -> bool:
        num = parse_apartment_ref(apartment_id)
        if num is None:
            return False
        async with self._pool.acquire() as conn:
            overlap = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM booked_ranges
                    WHERE LOWER(apartment_id) = LOWER($1)
                      AND check_in < $3
                      AND check_out > $2
                )
                """,
                apartment_id.strip(),
                check_in,
                check_out,
            )
            return not bool(overlap)

    async def find_available(
        self,
        check_in: date,
        check_out: date,
        district: str | None = None,
        max_price: int | None = None,
    ) -> list[dict[str, Any]]:
        """Ищет свободные квартиры на [check_in, check_out) без раскрытия внутренних дат заглушек."""
        conditions = [
            """
            NOT EXISTS (
                SELECT 1
                FROM public.apartment_bookings b
                WHERE b.apartment_id = a.id
                  AND daterange(b.date_from, b.date_to, '[)') && daterange($1::date, $2::date, '[)')
            )
            """
        ]
        params: list[Any] = [check_in, check_out]
        if district and district.strip():
            params.append(f"%{district.strip()}%")
            conditions.append(f"COALESCE(a.district, '') ILIKE ${len(params)}")
        if max_price is not None:
            params.append(max_price)
            conditions.append(f"a.price_per_night <= ${len(params)}")

        sql = f"""
            SELECT a.id, a.num_in_sheet, a.address, a.district, a.rooms, a.area_sqm, a.price_per_night, a.deposit_amount
            FROM public.apartments a
            WHERE {' AND '.join(conditions)}
            ORDER BY a.num_in_sheet ASC, a.id ASC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
            return [
                {
                    "id": f"apt-{int(r['num_in_sheet'] or r['id']):02d}",
                    "num_in_sheet": int(r["num_in_sheet"] or r["id"]),
                    "title": f"{r['address']} ({r['district']})" if r.get("district") else str(r["address"]),
                    "address": str(r["address"]),
                    "district": r.get("district"),
                    "rooms": r.get("rooms"),
                    "area_sqm": float(r["area_sqm"]) if r.get("area_sqm") is not None else None,
                    "price_per_night": int(round(float(r["price_per_night"]))),
                    "deposit": int(round(float(r["deposit_amount"]))) if r.get("deposit_amount") is not None else 0,
                }
                for r in rows
            ]

    async def get_next_booking(self, apartment_id: str) -> dict[str, Any] | None:
        """Возвращает ближайший интервал занятости/заглушки (date_to > CURRENT_DATE)."""
        num = parse_apartment_ref(apartment_id)
        if num is None:
            return None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT a.num_in_sheet, b.date_from, b.date_to, b.kind
                FROM public.apartment_bookings b
                JOIN public.apartments a ON a.id = b.apartment_id
                WHERE (a.id = $1 OR a.num_in_sheet = $1)
                  AND b.date_to > CURRENT_DATE
                ORDER BY b.date_from ASC
                LIMIT 1
                """,
                num,
            )
            if not row:
                return None
            return {
                "apartment_id": f"apt-{int(row['num_in_sheet']):02d}",
                "date_from": row["date_from"],
                "date_to": row["date_to"],
                "kind": row["kind"],
            }

    async def add_booking(
        self,
        apartment_id: str,
        date_from: date,
        date_to: date,
        kind: str = "stub",
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Добавляет заглушку/бронь в public.apartment_bookings, обрабатывая конфликт 23P01."""
        apt = await self.get_by_id(apartment_id)
        if not apt:
            return {"ok": False, "error": "apartment_not_found"}
        try:
            async with self._pool.acquire() as conn:
                booking_id = await conn.fetchval(
                    """
                    INSERT INTO public.apartment_bookings (apartment_id, date_from, date_to, kind, comment)
                    VALUES ($1, $2::date, $3::date, $4, $5)
                    RETURNING id
                    """,
                    apt["db_id"],
                    date_from,
                    date_to,
                    kind,
                    comment,
                )
            return {"ok": True, "booking_id": int(booking_id), "apartment_id": apt["id"]}
        except asyncpg.ExclusionViolationError:
            return {
                "ok": False,
                "error": "booking_date_conflict",
                "message": "Выбранные даты пересекаются с существующей бронью или заглушкой.",
            }
        except asyncpg.CheckViolationError:
            return {"ok": False, "error": "invalid_dates", "message": "date_to должна быть больше date_from."}

    async def remove_booking(
        self,
        booking_id: int | None = None,
        apartment_id: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> bool:
        """Удаляет заглушку/бронь по id или по (apartment_id, date_from, date_to)."""
        async with self._pool.acquire() as conn:
            if booking_id is not None:
                res = await conn.execute("DELETE FROM public.apartment_bookings WHERE id = $1", booking_id)
                return not res.endswith(" 0")
            if apartment_id and date_from and date_to:
                apt = await self.get_by_id(apartment_id)
                if not apt:
                    return False
                res = await conn.execute(
                    """
                    DELETE FROM public.apartment_bookings
                    WHERE apartment_id = $1 AND date_from = $2::date AND date_to = $3::date
                    """,
                    apt["db_id"],
                    date_from,
                    date_to,
                )
                return not res.endswith(" 0")
        return False


class PostgresFaqRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def search(self, query: str, apartment_id: str | None = None) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            query_lower = query.lower()
            rows = await conn.fetch("SELECT * FROM faq_entries")
            for row in rows:
                raw_kw = row["keywords"]
                keywords = json.loads(raw_kw) if isinstance(raw_kw, str) else (raw_kw or [])
                question = row["question"].lower()
                answer = row["answer"].lower()
                if any(kw in query_lower for kw in keywords) or query_lower in question or query_lower in answer:
                    if apartment_id is None or row["apartment_id"] in (None, apartment_id):
                        return dict(row)
            return None


class PostgresLeadRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create(self, lead: dict[str, Any]) -> str:
        lead_id = f"lead-{uuid4().hex[:8]}"
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO leads (
                    id, user_id, summary, name, phone, preferred_contact,
                    apartment_id, check_in, check_out, guests, budget_per_night, notes
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                """,
                lead_id,
                lead.get("user_id", "unknown"),
                lead["summary"],
                lead.get("name"),
                lead.get("phone"),
                lead.get("preferred_contact"),
                lead.get("apartment_id"),
                lead.get("check_in"),
                lead.get("check_out"),
                lead.get("guests"),
                lead.get("budget_per_night"),
                lead.get("notes"),
            )
        return lead_id


class PostgresEscalationRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create(self, escalation: dict[str, Any]) -> str:
        esc_id = f"esc-{uuid4().hex[:8]}"
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO escalations (id, user_id, conversation_id, reason, urgency, summary)
                VALUES ($1, $2, $3, $4, $5, $6)
                """,
                esc_id,
                escalation.get("user_id", "unknown"),
                escalation.get("conversation_id"),
                escalation["reason"],
                escalation.get("urgency") or "normal",
                escalation.get("summary"),
            )
        return esc_id


async def create_postgres_storage(
    dsn: str,
) -> tuple[
    PostgresApartmentRepository,
    PostgresFaqRepository,
    PostgresLeadRepository,
    PostgresEscalationRepository,
    PostgresSessionStore,
    PostgresStorage,
]:
    storage = PostgresStorage(dsn)
    await storage.initialize()
    assert storage._pool is not None
    return (
        PostgresApartmentRepository(storage._pool),
        PostgresFaqRepository(storage._pool),
        PostgresLeadRepository(storage._pool),
        PostgresEscalationRepository(storage._pool),
        PostgresSessionStore(storage._pool),
        storage,
    )
