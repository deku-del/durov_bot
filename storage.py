"""Слой хранения данных и абстракции репозиториев для Zoan.

Позволяет без изменения ZoanEngine и RentalTools заменить хранение в памяти/JSONL
на SQLite, PostgreSQL, Redis или внешний API: все протоколы поддерживают как
синхронные, так и асинхронные (async def) реализации.
"""

from __future__ import annotations

import inspect
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Protocol, TypeVar

T = TypeVar("T")


async def maybe_await(value: T | Awaitable[T]) -> T:
    """Унифицирует вызов синхронных и асинхронных репозиториев."""
    if inspect.isawaitable(value):
        return await value
    return value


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


class ApartmentRepository(Protocol):
    def list_apartments(self) -> list[Apartment] | Awaitable[list[Apartment]]: ...

    def get_apartment(self, apartment_id: str) -> Apartment | None | Awaitable[Apartment | None]: ...


class FaqRepository(Protocol):
    def find_answer(self, query: str) -> str | None | Awaitable[str | None]: ...


class LeadRepository(Protocol):
    def save_lead(self, record: dict[str, Any]) -> None | Awaitable[None]: ...


class EscalationRepository(Protocol):
    def save_escalation(self, record: dict[str, Any]) -> None | Awaitable[None]: ...


class SessionStore(Protocol):
    def get(self, user_id: int | str) -> dict[str, Any] | None | Awaitable[dict[str, Any] | None]: ...

    def save(self, user_id: int | str, state: dict[str, Any]) -> None | Awaitable[None]: ...

    def delete(self, user_id: int | str) -> None | Awaitable[None]: ...


class InMemoryApartmentRepository:
    def __init__(self, apartments: tuple[Apartment, ...] = DEFAULT_APARTMENTS) -> None:
        self._apartments = list(apartments)

    def list_apartments(self) -> list[Apartment]:
        return list(self._apartments)

    def get_apartment(self, apartment_id: str) -> Apartment | None:
        target = apartment_id.strip().lower()
        return next((a for a in self._apartments if a.id.lower() == target), None)


class InMemoryFaqRepository:
    def __init__(self, entries: tuple[tuple[tuple[str, ...], str], ...] = FAQ_ENTRIES) -> None:
        self._entries = entries

    def find_answer(self, query: str) -> str | None:
        q = query.lower()
        for keywords, answer in self._entries:
            if any(kw in q for kw in keywords):
                return answer
        return None


@dataclass
class JsonlRecordRepository:
    """Хранит заявки или эскалации в памяти и опционально дописывает их в JSONL."""

    log_path: Path | None = None
    records: list[dict[str, Any]] = field(default_factory=list)

    def save(self, record: dict[str, Any]) -> None:
        self.records.append(record)
        if self.log_path is None:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def save_lead(self, record: dict[str, Any]) -> None:
        self.save(record)

    def save_escalation(self, record: dict[str, Any]) -> None:
        self.save(record)


class InMemorySessionStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}

    def get(self, user_id: int | str) -> dict[str, Any] | None:
        return self._data.get(str(user_id))

    def save(self, user_id: int | str, state: dict[str, Any]) -> None:
        self._data[str(user_id)] = state

    def delete(self, user_id: int | str) -> None:
        self._data.pop(str(user_id), None)


class SqliteStorage:
    """Готовое локальное хранилище на базе встроенного sqlite3 (без внешних зависимостей).

    Реализует все 5 интерфейсов (квартиры, FAQ, заявки, эскалации, сессии)
    и может использоваться как готовая БД или референс для перехода на PostgreSQL.
    """

    def __init__(self, db_path: Path | str, seed_defaults: bool = True) -> None:
        self._db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        if seed_defaults:
            self._seed_defaults()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS apartments (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    city TEXT NOT NULL,
                    district TEXT NOT NULL,
                    rooms INTEGER NOT NULL,
                    max_guests INTEGER NOT NULL,
                    price_per_night INTEGER NOT NULL,
                    deposit INTEGER NOT NULL,
                    rating REAL NOT NULL,
                    amenities_json TEXT NOT NULL,
                    rules TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS booked_ranges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    apartment_id TEXT NOT NULL,
                    check_in TEXT NOT NULL,
                    check_out TEXT NOT NULL,
                    FOREIGN KEY(apartment_id) REFERENCES apartments(id)
                );
                CREATE TABLE IF NOT EXISTS faq_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    keywords_json TEXT NOT NULL,
                    answer TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS leads (
                    lead_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS escalations (
                    ticket_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    user_id TEXT PRIMARY KEY,
                    updated_at TEXT NOT NULL,
                    state_json TEXT NOT NULL
                );
                """
            )

    def _seed_defaults(self) -> None:
        with self._conn:
            apt_count = self._conn.execute("SELECT COUNT(*) FROM apartments").fetchone()[0]
            if apt_count == 0:
                for apt in DEFAULT_APARTMENTS:
                    self._conn.execute(
                        """
                        INSERT INTO apartments
                        (id, title, city, district, rooms, max_guests, price_per_night, deposit, rating, amenities_json, rules)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            apt.id,
                            apt.title,
                            apt.city,
                            apt.district,
                            apt.rooms,
                            apt.max_guests,
                            apt.price_per_night,
                            apt.deposit,
                            apt.rating,
                            json.dumps(list(apt.amenities), ensure_ascii=False),
                            apt.rules,
                        ),
                    )
                    for start_d, end_d in apt.booked_ranges:
                        self._conn.execute(
                            "INSERT INTO booked_ranges (apartment_id, check_in, check_out) VALUES (?, ?, ?)",
                            (apt.id, start_d.isoformat(), end_d.isoformat()),
                        )

            faq_count = self._conn.execute("SELECT COUNT(*) FROM faq_entries").fetchone()[0]
            if faq_count == 0:
                for keywords, answer in FAQ_ENTRIES:
                    self._conn.execute(
                        "INSERT INTO faq_entries (keywords_json, answer) VALUES (?, ?)",
                        (json.dumps(list(keywords), ensure_ascii=False), answer),
                    )

    def _row_to_apartment(self, row: sqlite3.Row) -> Apartment:
        ranges_rows = self._conn.execute(
            "SELECT check_in, check_out FROM booked_ranges WHERE apartment_id = ?",
            (row["id"],),
        ).fetchall()
        booked = tuple(
            (date.fromisoformat(r["check_in"]), date.fromisoformat(r["check_out"]))
            for r in ranges_rows
        )
        return Apartment(
            id=row["id"],
            title=row["title"],
            city=row["city"],
            district=row["district"],
            rooms=row["rooms"],
            max_guests=row["max_guests"],
            price_per_night=row["price_per_night"],
            deposit=row["deposit"],
            rating=row["rating"],
            amenities=tuple(json.loads(row["amenities_json"])),
            rules=row["rules"],
            booked_ranges=booked,
        )

    def list_apartments(self) -> list[Apartment]:
        rows = self._conn.execute("SELECT * FROM apartments").fetchall()
        return [self._row_to_apartment(row) for row in rows]

    def get_apartment(self, apartment_id: str) -> Apartment | None:
        row = self._conn.execute(
            "SELECT * FROM apartments WHERE LOWER(id) = LOWER(?)",
            (apartment_id.strip(),),
        ).fetchone()
        return self._row_to_apartment(row) if row else None

    def find_answer(self, query: str) -> str | None:
        q = query.lower()
        rows = self._conn.execute("SELECT keywords_json, answer FROM faq_entries").fetchall()
        for row in rows:
            keywords = json.loads(row["keywords_json"])
            if any(kw in q for kw in keywords):
                return str(row["answer"])
        return None

    def save_lead(self, record: dict[str, Any]) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO leads (lead_id, user_id, created_at, payload_json) VALUES (?, ?, ?, ?)",
                (
                    record["lead_id"],
                    record["user_id"],
                    record["created_at"],
                    json.dumps(record, ensure_ascii=False),
                ),
            )

    def save_escalation(self, record: dict[str, Any]) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO escalations (ticket_id, user_id, created_at, payload_json) VALUES (?, ?, ?, ?)",
                (
                    record["ticket_id"],
                    record["user_id"],
                    record["created_at"],
                    json.dumps(record, ensure_ascii=False),
                ),
            )

    def get(self, user_id: int | str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT state_json FROM sessions WHERE user_id = ?",
            (str(user_id),),
        ).fetchone()
        return json.loads(row["state_json"]) if row else None

    def save(self, user_id: int | str, state: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO sessions (user_id, updated_at, state_json)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    state_json = excluded.state_json
                """,
                (str(user_id), now, json.dumps(state, ensure_ascii=False)),
            )

    def delete(self, user_id: int | str) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM sessions WHERE user_id = ?", (str(user_id),))
