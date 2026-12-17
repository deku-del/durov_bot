# filename: handover.py
"""Уведомления менеджера и ретрансляция сообщений между клиентом и менеджером."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from bot_engine import HandoverEvent
from storage import InMemorySessionStore, SessionStore, maybe_await

logger = logging.getLogger(__name__)

_RELAY_STATE_KEY = "__manager_relay__"
_MAX_MESSAGE_MAP_SIZE = 500


def parse_manager_chat_id(raw: str | None) -> int | None:
    """Разбирает MANAGER_CHAT_ID из переменных окружения."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        logger.warning("Некорректный MANAGER_CHAT_ID=%r — ожидается числовой Telegram ID.", raw)
        return None


def format_client_label(
    user_id: int | str,
    full_name: str | None = None,
    username: str | None = None,
) -> str:
    """Форматирует отображаемое имя клиента для сообщений менеджеру."""
    uid = str(user_id)
    clean_name = (full_name or "").strip()
    clean_user = (username or "").strip().lstrip("@")
    if clean_name and clean_user:
        return f"{clean_name} (@{clean_user}, ID: {uid})"
    if clean_name:
        return f"{clean_name} (ID: {uid})"
    if clean_user:
        return f"@{clean_user} (ID: {uid})"
    return f"ID: {uid}"


def _format_apartment_descriptor(event: HandoverEvent) -> str | None:
    if not event.apartment_id:
        return None
    if event.apartment_title and event.apartment_address:
        return f"«{event.apartment_title}» ({event.apartment_id}, {event.apartment_address})"
    if event.apartment_title:
        return f"«{event.apartment_title}» ({event.apartment_id})"
    return event.apartment_id


def _append_common_context(lines: list[str], event: HandoverEvent, *, include_apartment: bool = True) -> None:
    if include_apartment:
        apt_desc = _format_apartment_descriptor(event)
        if apt_desc:
            lines.append(f"Квартира: {apt_desc}")
    if event.district:
        lines.append(f"Район: {event.district}")
    if event.address:
        lines.append(f"Адрес: {event.address}")
    if event.check_in and event.check_out:
        lines.append(f"Даты: {event.check_in} — {event.check_out}")
    elif event.check_in:
        lines.append(f"Дата заезда: {event.check_in}")
    if event.guests is not None:
        lines.append(f"Гостей: {event.guests}")
    if event.budget_per_night is not None:
        lines.append(f"Бюджет: до {event.budget_per_night} ₽/ночь")
    if event.name:
        lines.append(f"Имя: {event.name}")
    if event.phone:
        lines.append(f"Телефон: {event.phone}")


def format_manager_handover_message(event: HandoverEvent, client_label: str) -> str:
    """Формирует уведомление менеджеру по одному из 3 сценариев передачи."""
    lines: list[str] = []

    if event.kind == "lead":
        apt_desc = _format_apartment_descriptor(event)
        if apt_desc:
            lines.append(f"Пользователь {client_label} хочет оформить бронирование на квартиру {apt_desc}.")
        else:
            lines.append(f"Пользователь {client_label} хочет оформить бронирование (заявка на подбор квартиры).")
        _append_common_context(lines, event, include_apartment=False)
        if event.summary:
            lines.append(f"Детали заявки: {event.summary}")
        if event.notes:
            lines.append(f"Примечания: {event.notes}")
        if event.lead_id:
            lines.append(f"ID заявки: {event.lead_id}")

    elif event.kind == "model_error":
        lines.append(f"Пользователь {client_label} — модель перестала отвечать.")
        if event.summary:
            lines.append(f"Последний запрос: {event.summary}")
        _append_common_context(lines, event, include_apartment=True)
        if event.ticket_id:
            lines.append(f"ID обращения: {event.ticket_id}")

    elif event.kind == "step_limit":
        lines.append(f"Пользователь {client_label} не нашёл точной информации (достиг лимита шагов).")
        if event.summary:
            lines.append(f"Последний запрос: {event.summary}")
        _append_common_context(lines, event, include_apartment=True)
        if event.ticket_id:
            lines.append(f"ID обращения: {event.ticket_id}")

    else:
        lines.append(f"Пользователь {client_label} вас ожидает.")
        if event.urgency in ("high", "emergency"):
            lines.append(f"Срочность: {event.urgency}")
        if event.reason:
            lines.append(f"Причина: {event.reason}")
        if event.summary and event.summary != event.reason:
            lines.append(f"Детали: {event.summary}")
        _append_common_context(lines, event, include_apartment=True)
        if event.ticket_id:
            lines.append(f"ID обращения: {event.ticket_id}")

    lines.append("")
    lines.append(
        "Ответьте (Reply) на это сообщение или напишите в чат — сообщение уйдёт клиенту.\n"
        "Завершить диалог и вернуть клиента боту: /done"
    )
    return "\n".join(lines)


class ManagerRelay:
    """Хранит состояние активных диалогов клиент <-> менеджер и маршрутизацию сообщений."""

    def __init__(self, session_store: SessionStore | None = None) -> None:
        self._store: SessionStore = session_store or InMemorySessionStore()
        self._lock = asyncio.Lock()

    async def _load_state(self) -> dict[str, Any]:
        raw = await maybe_await(self._store.get(_RELAY_STATE_KEY))
        data = dict(raw) if isinstance(raw, dict) else {}
        return {
            "active_clients": dict(data.get("active_clients") or {}),
            "active_client_id": data.get("active_client_id"),
            "msg_map": dict(data.get("msg_map") or {}),
            "pending_leads": dict(data.get("pending_leads") or {}),
            "pending_rejection": data.get("pending_rejection"),
        }

    async def _save_state(self, state: dict[str, Any]) -> None:
        msg_map: dict[str, str] = state.get("msg_map") or {}
        if len(msg_map) > _MAX_MESSAGE_MAP_SIZE:
            # Оставляем только последние _MAX_MESSAGE_MAP_SIZE записей (порядок вставки сохранён).
            keys_to_keep = list(msg_map.keys())[-_MAX_MESSAGE_MAP_SIZE:]
            state["msg_map"] = {k: msg_map[k] for k in keys_to_keep}
        await maybe_await(self._store.save(_RELAY_STATE_KEY, state))

    async def is_handed_over(self, client_id: int | str) -> bool:
        cid = str(client_id)
        async with self._lock:
            state = await self._load_state()
            return cid in state["active_clients"]

    async def start_handover(self, client_id: int | str, client_label: str) -> None:
        cid = str(client_id)
        async with self._lock:
            state = await self._load_state()
            state["active_clients"][cid] = client_label
            state["active_client_id"] = cid
            await self._save_state(state)

    async def end_handover(self, client_id: int | str) -> str | None:
        cid = str(client_id)
        async with self._lock:
            state = await self._load_state()
            removed = state["active_clients"].pop(cid, None)
            if removed is None:
                return None
            if state.get("active_client_id") == cid:
                remaining = list(state["active_clients"].keys())
                state["active_client_id"] = remaining[-1] if remaining else None
            await self._save_state(state)
            return str(removed)

    async def bind_manager_message(self, manager_message_id: int, client_id: int | str) -> None:
        cid = str(client_id)
        async with self._lock:
            state = await self._load_state()
            state["msg_map"][str(manager_message_id)] = cid
            if cid in state["active_clients"]:
                state["active_client_id"] = cid
            await self._save_state(state)

    async def resolve_target_client(
        self, reply_to_message_id: int | None = None
    ) -> tuple[str | None, bool]:
        """Возвращает (client_id, replied_to_closed_dialog) для ответа менеджера."""
        async with self._lock:
            state = await self._load_state()
            active_clients: dict[str, str] = state["active_clients"]
            if reply_to_message_id is not None:
                mapped = state["msg_map"].get(str(reply_to_message_id))
                if not mapped:
                    return None, False
                if mapped not in active_clients:
                    return None, True
                state["active_client_id"] = mapped
                await self._save_state(state)
                return mapped, False

            active_id = state.get("active_client_id")
            if active_id and active_id in active_clients:
                return str(active_id), False
            return None, False

    async def set_active_client(self, client_id: int | str) -> bool:
        cid = str(client_id)
        async with self._lock:
            state = await self._load_state()
            if cid not in state["active_clients"]:
                return False
            state["active_client_id"] = cid
            await self._save_state(state)
            return True

    async def list_active_clients(self) -> tuple[dict[str, str], str | None]:
        async with self._lock:
            state = await self._load_state()
            return dict(state["active_clients"]), state.get("active_client_id")

    async def get_client_label(self, client_id: int | str) -> str:
        cid = str(client_id)
        async with self._lock:
            state = await self._load_state()
            return str(state["active_clients"].get(cid) or f"ID: {cid}")

    async def register_pending_lead(
        self,
        event: HandoverEvent,
        manager_message_id: int | None = None,
    ) -> None:
        if not event.lead_id:
            return
        async with self._lock:
            state = await self._load_state()
            state["pending_leads"][event.lead_id] = {
                "lead_id": event.lead_id,
                "user_id": event.user_id,
                "apartment_id": event.apartment_id,
                "apartment_title": event.apartment_title,
                "check_in": event.check_in,
                "check_out": event.check_out,
                "guests": event.guests,
                "status": "pending",
                "manager_message_id": manager_message_id,
            }
            await self._save_state(state)

    async def get_pending_lead(self, lead_id: str) -> dict[str, Any] | None:
        async with self._lock:
            state = await self._load_state()
            item = state["pending_leads"].get(lead_id)
            return dict(item) if isinstance(item, dict) else None

    async def mark_lead_resolved(self, lead_id: str, status: str) -> None:
        async with self._lock:
            state = await self._load_state()
            if lead_id in state["pending_leads"]:
                state["pending_leads"][lead_id]["status"] = status
            if (state.get("pending_rejection") or {}).get("lead_id") == lead_id:
                state["pending_rejection"] = None
            await self._save_state(state)

    async def set_pending_rejection(self, lead_id: str, manager_message_id: int | None = None) -> None:
        async with self._lock:
            state = await self._load_state()
            state["pending_rejection"] = {
                "lead_id": lead_id,
                "manager_message_id": manager_message_id,
            }
            await self._save_state(state)

    async def pop_pending_rejection(self) -> dict[str, Any] | None:
        async with self._lock:
            state = await self._load_state()
            pending = state.get("pending_rejection")
            if not pending:
                return None
            state["pending_rejection"] = None
            await self._save_state(state)
            return dict(pending)
