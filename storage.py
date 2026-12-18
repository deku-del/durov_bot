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
    {
        "question": "Можно ли заселиться раньше?",
        "answer": "Раннее заселение возможно при наличии свободной квартиры и согласовании с менеджером. Может взиматься дополнительная плата — уточняйте при бронировании.",
        "apartment_id": None,
        "keywords": ["раньше", "ранний заезд", "раннее заселение", "до 14"],
    },
    {
        "question": "Можно ли выехать позже?",
        "answer": "Поздний выезд возможен по предварительному согласованию и при отсутствии следующего бронирования. Условия и стоимость уточняются у менеджера.",
        "apartment_id": None,
        "keywords": ["позже", "поздний выезд", "после 12"],
    },
    {
        "question": "Какая минимальная продолжительность проживания?",
        "answer": "Минимальный срок посуточной аренды — от 1–2 суток в зависимости от квартиры. Точные условия указаны в карточке объекта.",
        "apartment_id": None,
        "keywords": ["минимальн", "минимум", "на 1 день", "на сутки", "продолжительност"],
    },
    {
        "question": "Есть ли скидка при длительном проживании?",
        "answer": "Для проживания на несколько дней или недель могут действовать специальные условия (например, промокод ZOAN10). Уточните даты или передайте запрос менеджеру.",
        "apartment_id": None,
        "keywords": ["скидк", "длительн", "промокод", "акци", "выгодн"],
    },
    {
        "question": "Можно ли проживать с детьми?",
        "answer": "Условия проживания с детьми зависят от конкретной квартиры. Укажите возраст и количество детей — мы проверим подходящие варианты.",
        "apartment_id": None,
        "keywords": ["дет", "ребён", "ребен", "малыш"],
    },
    {
        "question": "Предоставляются ли полотенца и постельное бельё?",
        "answer": "Комплектация зависит от выбранной квартиры. Обычно постельное бельё и полотенца предоставляются, точный состав можно уточнить у менеджера перед заездом.",
        "apartment_id": None,
        "keywords": ["полотенц", "постельн", "белье", "бельё"],
    },
    {
        "question": "Как получить ключи?",
        "answer": "Способ заселения и получения ключей (встреча или бесконтактное заселение) сообщается менеджером после подтверждения бронирования. Инструкция придёт вам заранее.",
        "apartment_id": None,
        "keywords": ["ключ", "бесконтактн", "заселиться", "как попасть"],
    },
    {
        "question": "Можно ли продлить проживание?",
        "answer": "Продление возможно при наличии свободных дат. Пожалуйста, сообщите менеджеру как можно раньше.",
        "apartment_id": None,
        "keywords": ["продл", "остаться ещё", "остаться еще"],
    },
    {
        "question": "Можно ли принимать гостей и устраивать вечеринки?",
        "answer": "Вечеринки и шумные мероприятия в квартирах запрещены. Правила посещения гостей уточняются по конкретному объекту — уважайте соседей и соблюдайте тишину.",
        "apartment_id": None,
        "keywords": ["вечерин", "праздник", "шуметь", "тишин", "посетител", "принимать гостей"],
    },
    {
        "question": "Как отменить или перенести бронирование?",
        "answer": "Для отмены или переноса дат свяжитесь с менеджером как можно раньше. Он подскажет возможные варианты переноса или возврата предоплаты.",
        "apartment_id": None,
        "keywords": ["отмен", "перенести", "изменить даты", "планы изменились", "возврат предоплат"],
    },
    {
        "question": "Какие способы оплаты доступны и нужна ли предоплата?",
        "answer": "Оплата возможна переводом или наличными (точный способ зависит от объекта). Условия предоплаты и подтверждения оплаты сообщает менеджер перед бронированием.",
        "apartment_id": None,
        "keywords": ["оплат", "предоплат", "перевод", "карт", "наличн", "реквизит"],
    },
    {
        "question": "Можно ли арендовать квартиру для командировки?",
        "answer": "Да, возможна аренда для командировки. Сообщите даты, бюджет и нужны ли отчётные документы — подберём подходящий вариант и передадим менеджеру.",
        "apartment_id": None,
        "keywords": ["командиров", "отчётн", "отчетн", "документ", "чеки"],
    },
    {
        "question": "Есть ли дополнительные платежи?",
        "answer": "В зависимости от квартиры может взиматься плата за финальную уборку и возвратный залог. Итоговую сумму бот показывает отдельно до подтверждения заявки.",
        "apartment_id": None,
        "keywords": ["дополнительн", "платеж", "сбор", "скрыт"],
    },
    {
        "question": "Можно ли посмотреть фотографии или саму квартиру до аренды?",
        "answer": "Дополнительные фотографии или видео можно запросить у менеджера. Возможность очного просмотра до заезда зависит от текущей занятости квартиры.",
        "apartment_id": None,
        "keywords": ["фото", "видео", "посмотреть квартир", "просмотр"],
    },
    {
        "question": "Возможна ли долгосрочная аренда и договор?",
        "answer": "Долгосрочная аренда (на несколько месяцев) и условия договора, коммунальных платежей, комиссии и регистрации обсуждаются индивидуально с менеджером.",
        "apartment_id": None,
        "keywords": ["долгосрочн", "на месяц", "на год", "договор", "коммунальн", "комисси", "регистрац", "расторгн"],
    },
    {
        "question": "Что делать при поломке, потере ключей или забытых вещах?",
        "answer": "Сразу сообщите менеджеру (или нажмите «Связаться с оператором» / /operator). Не разбирайте технику самостоятельно; при потере ключей или забытых вещах менеджер поможет всё решить.",
        "apartment_id": None,
        "keywords": ["сломал", "потерял ключ", "забыл вещ", "неисправност", "задерживаюсь", "опаздываю"],
    },
    {
        "question": "Нужно ли убирать квартиру и как происходит выезд?",
        "answer": "Перед выездом до 12:00 достаточно оставить квартиру в аккуратном состоянии и передать ключи по инструкции менеджера. Хранение вещей после выезда возможно по согласованию.",
        "apartment_id": None,
        "keywords": ["убирать", "уборка перед выездом", "хранение вещ", "оставить вещ"],
    },
    {
        "question": "В каких районах находятся квартиры?",
        "answer": "Наши квартиры во Владикавказе расположены в Иристонском, Северо-Западном, Промышленном и Затеречном районах. Напишите нужный район — покажу доступные варианты с адресами.",
        "apartment_id": None,
        "keywords": ["каких район", "районы", "где находятся", "локац"],
    },
    {
        "question": "Какие документы нужны для аренды?",
        "answer": "Для заселения и оформления аренды обычно требуется паспорт (удостоверение личности) и данные арендатора. Точный перечень для выбранной квартиры подскажет менеджер.",
        "apartment_id": None,
        "keywords": ["документ", "паспорт", "удостоверени"],
    },
    {
        "question": "Можно ли заселиться сразу (сегодня)?",
        "answer": "Срочное заселение сегодня возможно при наличии свободной и готовой к заезду квартиры. Укажите район или номер квартиры, и мы сразу проверим доступность или соединим с менеджером.",
        "apartment_id": None,
        "keywords": ["заселиться сразу", "сегодня", "прямо сейчас", "срочно заселиться"],
    },
    {
        "question": "Что делать, если квартира не соответствует описанию?",
        "answer": "Пожалуйста, сразу напишите менеджеру (или нажмите «Связаться с оператором» / /operator) и приложите фотографии. Мы оперативно разберёмся и предложим решение.",
        "apartment_id": None,
        "keywords": ["не соответствует", "не совпадает", "отличается от описан", "отличается от фото"],
    },
    {
        "question": "Как получить подтверждение оплаты?",
        "answer": "После поступления оплаты менеджер отправит подтверждение (чек или квитанцию) удобным для вас способом — прямо в этот чат или по контакту из заявки.",
        "apartment_id": None,
        "keywords": ["подтверждение оплат", "чек", "квитанц"],
    },
    {
        "question": "Что нужно сделать перед заселением?",
        "answer": "Перед заселением проверьте инструкцию от менеджера, время прибытия и уточните способ получения ключей. Если вы задерживаетесь — просто предупредите менеджера в чате.",
        "apartment_id": None,
        "keywords": ["перед заселени", "до заселени", "подготовиться к заселени"],
    },
    {
        "question": "Какие правила проживания нужно соблюдать?",
        "answer": "Соблюдайте тишину в установленные часы (обычно после 22:00–23:00), бережно относитесь к имуществу, не курите в квартире, не проводите шумные вечеринки и не превышайте число гостей.",
        "apartment_id": None,
        "keywords": ["правила проживан", "соблюдать", "общие правила", "режим тишины"],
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

    def get_next_booking(
        self,
        apartment_id: str,
        check_in: date | None = None,
        check_out: date | None = None,
    ) -> dict[str, Any] | None:
        apt = self.get_by_id(apartment_id)
        if not apt:
            return None
        ranges = sorted(apt.get("booked_ranges", ()))
        if check_in and check_out:
            overlapping = [(s, e) for s, e in ranges if not (check_out <= s or check_in >= e)]
            if not overlapping:
                return None
            first_start, cur_end = overlapping[0]
            for s, e in ranges:
                if s >= first_start and s <= cur_end and e > cur_end:
                    cur_end = e
            return {
                "apartment_id": apt["id"],
                "date_from": first_start,
                "date_to": cur_end,
                "kind": "booked",
            }
        today = date.today()
        upcoming = [(s, e) for s, e in ranges if e > today]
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


def _score_faq_row(query_lower: str, question: str, answer: str, keywords: list[str]) -> int:
    score = 0
    for kw in keywords:
        if kw in query_lower:
            score += 10 + len(kw)
    if query_lower in question:
        score += 20
    elif query_lower in answer:
        score += 5
    return score


class InMemoryFaqRepository:
    def __init__(self, entries: tuple[dict[str, Any], ...] = DEFAULT_FAQ_DATA) -> None:
        self._entries = list(entries)

    def search(self, query: str, apartment_id: str | None = None) -> dict[str, Any] | None:
        q = query.lower().strip()
        best_row: dict[str, Any] | None = None
        best_score = 0
        for row in self._entries:
            if apartment_id and row.get("apartment_id") not in (None, apartment_id):
                continue
            keywords = row.get("keywords") or []
            score = _score_faq_row(q, row["question"].lower(), row["answer"].lower(), keywords)
            if score > best_score:
                best_score = score
                best_row = dict(row)
        return best_row

    def list_questions(self) -> list[str]:
        return [str(row["question"]) for row in self._entries]


@dataclass
class InMemoryRecordRepository:
    records: list[dict[str, Any]] = field(default_factory=list)

    def create(self, record: dict[str, Any]) -> str:
        rec_id = f"rec-{uuid4().hex[:8]}"
        self.records.append({"id": rec_id, "status": "pending", "reject_reason": None, **record})
        return rec_id

    def get_by_id(self, record_id: str) -> dict[str, Any] | None:
        for rec in self.records:
            if rec.get("id") == record_id:
                return dict(rec)
        return None

    def update_status(self, record_id: str, status: str, reject_reason: str | None = None) -> bool:
        for rec in self.records:
            if rec.get("id") == record_id:
                rec["status"] = status
                if reject_reason is not None:
                    rec["reject_reason"] = reject_reason
                return True
        return False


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
        await self._seed_faq_if_empty()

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

                CREATE TABLE IF NOT EXISTS faq_entries (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    apartment_id VARCHAR(50),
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
                    status VARCHAR(50) DEFAULT 'pending',
                    reject_reason TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );

                ALTER TABLE leads ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'pending';
                ALTER TABLE leads ADD COLUMN IF NOT EXISTS reject_reason TEXT;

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
                """
            )

    async def _seed_faq_if_empty(self) -> None:
        """Дозаполняет базовый FAQ недостающими вопросами. Не трогает apartments/apartment_bookings."""
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            existing = {
                row["question"]
                for row in await conn.fetch("SELECT question FROM faq_entries")
            }
            missing = [item for item in DEFAULT_FAQ_DATA if item["question"] not in existing]
            if not missing:
                return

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
                    for item in missing
                ],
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
            "city": "Владикавказ",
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
            if num is not None:
                row = await conn.fetchrow(
                    "SELECT * FROM public.apartments WHERE num_in_sheet = $1 OR id = $1 LIMIT 1",
                    num,
                )
            else:
                row = await conn.fetchrow(
                    "SELECT * FROM public.apartments WHERE LOWER(address) LIKE LOWER($1) ORDER BY num_in_sheet LIMIT 1",
                    f"%{apartment_id.strip()}%",
                )
            return self._row_to_apartment(row) if row else None

    async def get_all(self) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM public.apartments ORDER BY num_in_sheet ASC, id ASC")
            return [self._row_to_apartment(row) for row in rows]

    async def is_available(self, apartment_id: str, check_in: date, check_out: date) -> bool:
        num = parse_apartment_ref(apartment_id)
        if num is None:
            return False
        async with self._pool.acquire() as conn:
            overlap = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM public.apartment_bookings b
                    JOIN public.apartments a ON a.id = b.apartment_id
                    WHERE (a.id = $1 OR a.num_in_sheet = $1)
                      AND daterange(b.date_from, b.date_to, '[)') && daterange($2::date, $3::date, '[)')
                )
                """,
                num,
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

    async def get_next_booking(
        self,
        apartment_id: str,
        check_in: date | None = None,
        check_out: date | None = None,
    ) -> dict[str, Any] | None:
        """Возвращает интервал занятости/заглушки и дату освобождения квартиры."""
        num = parse_apartment_ref(apartment_id)
        if num is None:
            return None
        async with self._pool.acquire() as conn:
            if check_in and check_out:
                rows = await conn.fetch(
                    """
                    SELECT a.num_in_sheet, b.date_from, b.date_to, b.kind
                    FROM public.apartment_bookings b
                    JOIN public.apartments a ON a.id = b.apartment_id
                    WHERE (a.id = $1 OR a.num_in_sheet = $1)
                      AND b.date_to > $2::date
                    ORDER BY b.date_from ASC
                    """,
                    num,
                    check_in,
                )
                overlapping = [
                    r for r in rows if not (check_out <= r["date_from"] or check_in >= r["date_to"])
                ]
                if not overlapping:
                    return None
                first_row = overlapping[0]
                cur_end = first_row["date_to"]
                for r in rows:
                    if r["date_from"] >= first_row["date_from"] and r["date_from"] <= cur_end and r["date_to"] > cur_end:
                        cur_end = r["date_to"]
                return {
                    "apartment_id": f"apt-{int(first_row['num_in_sheet']):02d}",
                    "date_from": first_row["date_from"],
                    "date_to": cur_end,
                    "kind": first_row["kind"],
                }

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
            query_lower = query.lower().strip()
            rows = await conn.fetch("SELECT * FROM faq_entries")
            best_row: dict[str, Any] | None = None
            best_score = 0
            for row in rows:
                if apartment_id is not None and row["apartment_id"] not in (None, apartment_id):
                    continue
                raw_kw = row["keywords"]
                keywords = json.loads(raw_kw) if isinstance(raw_kw, str) else (raw_kw or [])
                score = _score_faq_row(query_lower, row["question"].lower(), row["answer"].lower(), keywords)
                if score > best_score:
                    best_score = score
                    best_row = dict(row)
            return best_row

    async def list_questions(self) -> list[str]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("SELECT question FROM faq_entries ORDER BY id")
            return [str(r["question"]) for r in rows]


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

    async def get_by_id(self, lead_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM leads WHERE id = $1", lead_id)
            return dict(row) if row else None

    async def update_status(self, lead_id: str, status: str, reject_reason: str | None = None) -> bool:
        async with self._pool.acquire() as conn:
            res = await conn.execute(
                "UPDATE leads SET status = $2, reject_reason = COALESCE($3, reject_reason) WHERE id = $1",
                lead_id,
                status,
                reject_reason,
            )
            return not res.endswith(" 0")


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
