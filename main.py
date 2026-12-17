# filename: main.py
"""Точка входа Telegram-бота с нативным Google Gemini SDK (и опциональным PostgreSQL)."""

from __future__ import annotations

import asyncio
import logging
import os

from datetime import date

from aiogram import Bot, Dispatcher, F, types
from aiogram.enums import ChatAction
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from dotenv import load_dotenv

from bot_engine import ZoanEngine, current_date_in_timezone
from debounce import MessageDebouncer
from handover import (
    ManagerRelay,
    format_client_label,
    format_manager_handover_message,
    parse_manager_chat_id,
)
from llm_clients import GeminiClient, LLMClientProtocol, MistralClient, MockLLMClient
from storage import (
    InMemoryApartmentRepository,
    InMemoryFaqRepository,
    InMemoryRecordRepository,
    InMemorySessionStore,
    PostgresStorage,
    create_postgres_storage,
)
from tools import RentalTools

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def main() -> None:
    load_dotenv()

    telegram_token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not telegram_token:
        raise ValueError("TELEGRAM_BOT_TOKEN не задан в .env")

    use_mock_agent = os.getenv("USE_MOCK_AGENT", "false").strip().lower() == "true"
    use_postgres = os.getenv("USE_POSTGRES", "false").strip().lower() == "true"
    hold_dates_on_lead = os.getenv("HOLD_DATES_ON_LEAD", "false").strip().lower() == "true"

    user_timezone = os.getenv("USER_TIMEZONE", "Europe/Moscow")
    debounce_seconds = float(os.getenv("MESSAGE_DEBOUNCE_SECONDS", "2.0"))
    session_ttl_seconds = int(os.getenv("SESSION_TTL_SECONDS", "14400"))
    manager_chat_id = parse_manager_chat_id(os.getenv("MANAGER_CHAT_ID"))
    if manager_chat_id is None:
        logger.warning("MANAGER_CHAT_ID не задан — уведомления менеджеру и ручной чат отключены.")
    else:
        logger.info("Передача управления менеджеру включена (MANAGER_CHAT_ID=%s)", manager_chat_id)
    today_fn = lambda: current_date_in_timezone(user_timezone)

    storage: PostgresStorage | None = None
    if use_postgres:
        postgres_dsn = (
            f"postgresql://{os.getenv('POSTGRES_USER', 'postgres')}:"
            f"{os.getenv('POSTGRES_PASSWORD', 'postgres')}@"
            f"{os.getenv('POSTGRES_HOST', 'localhost')}:"
            f"{os.getenv('POSTGRES_PORT', '5432')}/"
            f"{os.getenv('POSTGRES_DB', 'durov_bot')}"
        )
        logger.info("Инициализация PostgreSQL...")
        (
            apartments_repo,
            faq_repo,
            leads_repo,
            escalations_repo,
            session_store,
            storage,
        ) = await create_postgres_storage(postgres_dsn)
    else:
        logger.info("Запуск без БД (in-memory режим)")
        apartments_repo = InMemoryApartmentRepository()
        faq_repo = InMemoryFaqRepository()
        leads_repo = InMemoryRecordRepository()
        escalations_repo = InMemoryRecordRepository()
        session_store = InMemorySessionStore()

    tools = RentalTools(
        apartments_repo=apartments_repo,
        faq_repo=faq_repo,
        leads_repo=leads_repo,
        escalations_repo=escalations_repo,
        today_fn=today_fn,
    )

    if use_mock_agent:
        logger.info("Запуск в режиме MockAgent (без внешней LLM)")
        llm_client: LLMClientProtocol = MockLLMClient()
    else:
        llm_provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
        if llm_provider == "mistral":
            mistral_key = os.getenv("MISTRAL_API_KEY", "")
            if not mistral_key or mistral_key == "your_mistral_api_key_here":
                raise ValueError(
                    "MISTRAL_API_KEY не задан в .env! "
                    "Получите ключ на https://console.mistral.ai/ "
                    "или переключите LLM_PROVIDER=gemini / USE_MOCK_AGENT=true."
                )
            model_name = os.getenv("MISTRAL_MODEL", "mistral-small-latest")
            logger.info("Запуск с Mistral AI API (%s)", model_name)
            llm_client = MistralClient(api_key=mistral_key, model=model_name)
        elif llm_provider == "gemini":
            gemini_key = os.getenv("GEMINI_API_KEY", "")
            if not gemini_key or gemini_key == "your_gemini_api_key_here":
                raise ValueError(
                    "GEMINI_API_KEY не задан в .env! "
                    "Получите ключ на https://aistudio.google.com/app/apikey "
                    "или установите USE_MOCK_AGENT=true для работы без LLM."
                )
            model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
            logger.info("Запуск с нативным Google Gemini API (%s)", model_name)
            llm_client = GeminiClient(api_key=gemini_key, model=model_name)
        else:
            raise ValueError(
                f"Неизвестный LLM_PROVIDER: {llm_provider!r}. Допустимые значения: gemini, mistral."
            )

    engine = ZoanEngine(
        llm=llm_client,
        tools=tools,
        timezone_name=user_timezone,
        today_fn=today_fn,
        session_store=session_store,
        use_mock_agent=use_mock_agent,
        fast_tool_reply=True,
        session_ttl_seconds=session_ttl_seconds,
    )
    relay = ManagerRelay(session_store=session_store)
    processing_clients: set[str] = set()

    bot = Bot(token=telegram_token)
    dp = Dispatcher()

    def _is_manager_chat(message: types.Message) -> bool:
        return manager_chat_id is not None and message.chat.id == manager_chat_id

    def _operator_keyboard() -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="👨‍💼 Связаться с оператором",
                        callback_data="call_operator",
                    )
                ]
            ]
        )

    async def _escalate_client_to_operator(
        user: types.User,
        chat_id: int,
        reason_text: str = "Прямой вызов оператора пользователем",
    ) -> None:
        client_id = str(user.id)
        if manager_chat_id is None:
            await bot.send_message(
                chat_id=chat_id,
                text="К сожалению, связь с оператором сейчас не настроена. Попробуйте повторить запрос чуть позже.",
            )
            return

        client_label = format_client_label(user.id, user.full_name, user.username)
        if await relay.is_handed_over(client_id):
            await bot.send_message(
                chat_id=chat_id,
                text="Вы уже на связи с оператором. Напишите ваш вопрос сюда — сообщения передаются менеджеру.",
            )
            return

        try:
            sent = await bot.send_message(
                chat_id=manager_chat_id,
                text=(
                    f"🆘 Пользователь {client_label} запросил связь с оператором.\n"
                    f"Причина: {reason_text}\n\n"
                    "Ответьте (Reply) на это сообщение или напишите в чат — сообщение уйдёт клиенту.\n"
                    "Завершить диалог и вернуть клиента боту: /done"
                ),
            )
            await relay.start_handover(client_id, client_label)
            await relay.bind_manager_message(sent.message_id, client_id)
            await bot.send_message(
                chat_id=chat_id,
                text="👨‍💼 Вы переведены на оператора. Напишите ваш вопрос сюда — сообщения передаются напрямую менеджеру.",
            )
        except Exception:
            logger.exception("Не удалось перевести клиента %s на оператора", client_id)
            await bot.send_message(
                chat_id=chat_id,
                text="Не удалось связаться с оператором. Попробуйте ещё раз чуть позже.",
            )

    async def _release_client_if_handed_over(message: types.Message, cmd_name: str) -> None:
        if not message.from_user:
            return
        removed_label = await relay.end_handover(message.from_user.id)
        if removed_label and manager_chat_id is not None:
            try:
                await bot.send_message(
                    chat_id=manager_chat_id,
                    text=f"ℹ️ Клиент {removed_label} завершил диалог (команда {cmd_name}).",
                )
            except Exception:
                logger.warning("Не удалось уведомить менеджера о сбросе диалога клиентом %s", message.from_user.id)

    @dp.message(Command("start"))
    async def cmd_start(message: types.Message) -> None:
        if not message.from_user:
            return
        if _is_manager_chat(message):
            await message.answer(
                "Вы подключены как менеджер.\n"
                "Сюда будут приходить заявки и обращения клиентов.\n\n"
                "Команды управления:\n"
                "• /chats — список активных диалогов с клиентами\n"
                "• /to <ID> — выбрать клиента для ответа (или просто используйте Reply)\n"
                "• /done — завершить диалог с клиентом и вернуть его боту"
            )
            return

        await _release_client_if_handed_over(message, "/start")
        await engine.areset_session(str(message.from_user.id))
        await message.answer(
            "Привет! Я Zoan — помощник по посуточной аренде квартир. 🏠\n\n"
            "Могу помочь:\n"
            "• проверить доступность конкретной квартиры на нужные даты;\n"
            "• рассчитать стоимость проживания;\n"
            "• рассказать о правилах заселения, залоге и условиях аренды;\n"
            "• передать заявку менеджеру или соединить с оператором.\n\n"
            "Примеры запросов:\n"
            "• «Свободна ли apt-02 с 10 по 14 июня для 2 гостей?»\n"
            "• «Рассчитайте стоимость apt-01 с 15 по 18 июля на двоих»\n"
            "• «Ищу квартиру в Москве с 10 по 13 июня для 2 гостей, бюджет до 8 000 ₽ за ночь»\n\n"
            "Напишите, что вас интересует, — с радостью помогу!"
        )

    @dp.message(Command("reset"))
    async def cmd_reset(message: types.Message) -> None:
        if not message.from_user:
            return
        if _is_manager_chat(message):
            await message.answer("Для завершения диалога с клиентом используйте /done, для списка — /chats.")
            return

        await _release_client_if_handed_over(message, "/reset")
        await engine.areset_session(str(message.from_user.id))
        await message.answer(
            "Сессия сброшена. Напишите, что вас интересует!\n\n"
            "Например: «Свободна ли apt-02 с 10 по 14 июня для 2 гостей?» или "
            "«Ищу квартиру в Москве с 10 по 13 июня на двоих, до 8 000 ₽ за ночь»."
        )

    @dp.message(Command("chats"))
    async def cmd_manager_chats(message: types.Message) -> None:
        if not _is_manager_chat(message):
            return
        clients, active_id = await relay.list_active_clients()
        if not clients:
            await message.answer("Активных диалогов с клиентами сейчас нет.")
            return
        lines = ["Активные диалоги с клиентами:"]
        for cid, label in clients.items():
            marker = "👉 " if cid == active_id else "• "
            lines.append(f"{marker}{label} — /to {cid}")
        lines.append("\nОтветьте (Reply) на сообщение клиента или выберите его через /to <ID>. Завершить: /done")
        await message.answer("\n".join(lines))

    @dp.message(Command("to"))
    async def cmd_manager_to(message: types.Message) -> None:
        if not _is_manager_chat(message):
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await message.answer("Укажите ID клиента: /to <user_id>. Список клиентов: /chats")
            return
        target_id = parts[1].strip()
        if await relay.set_active_client(target_id):
            label = await relay.get_client_label(target_id)
            await message.answer(f"Активный клиент переключён на: {label}")
        else:
            await message.answer(f"Клиент с ID {target_id} сейчас не в активном диалоге. Проверьте /chats.")

    @dp.message(Command("done", "close"))
    async def cmd_manager_done(message: types.Message) -> None:
        if not _is_manager_chat(message):
            return
        parts = (message.text or "").split(maxsplit=1)
        target_id: str | None = None
        replied_closed = False
        if len(parts) >= 2 and parts[1].strip():
            candidate = parts[1].strip()
            if await relay.is_handed_over(candidate):
                target_id = candidate
        else:
            reply_id = message.reply_to_message.message_id if message.reply_to_message else None
            target_id, replied_closed = await relay.resolve_target_client(reply_id)

        if replied_closed:
            await message.answer("Диалог с этим клиентом уже завершён.")
            return
        if not target_id:
            await message.answer("Нет активного диалога с клиентом для завершения.")
            return

        removed_label = await relay.end_handover(target_id)
        if not removed_label:
            await message.answer("Диалог с этим клиентом уже завершён.")
            return

        await message.answer(f"✅ Диалог с клиентом {removed_label} завершён. Клиент возвращён боту.")
        try:
            await bot.send_message(
                chat_id=int(target_id),
                text="Менеджер завершил диалог. Если появятся новые вопросы — просто напишите, я снова на связи!",
            )
        except Exception:
            logger.warning("Не удалось уведомить клиента %s о завершении диалога", target_id)

    def _lead_action_keyboard(lead_id: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Подтвердить бронь",
                        callback_data=f"lead_confirm:{lead_id}",
                    ),
                    InlineKeyboardButton(
                        text="❌ Отменить",
                        callback_data=f"lead_reject:{lead_id}",
                    ),
                ]
            ]
        )

    async def _finalize_lead_confirm(
        lead_id: str,
        apartment_id: str | None = None,
        source_message: types.Message | None = None,
    ) -> tuple[bool, str]:
        pending = await relay.get_pending_lead(lead_id)
        if pending and pending.get("status") != "pending":
            return False, f"Заявка {lead_id} уже обработана (статус: {pending.get('status')})."

        d_in = date.fromisoformat(pending["check_in"]) if pending and pending.get("check_in") else None
        d_out = date.fromisoformat(pending["check_out"]) if pending and pending.get("check_out") else None
        apt_arg = apartment_id or (pending.get("apartment_id") if pending else None)

        res = await tools.confirm_lead_booking(
            lead_id=lead_id,
            apartment_id=apt_arg,
            check_in=d_in,
            check_out=d_out,
        )
        if not res.get("ok"):
            err = res.get("error")
            if err == "missing_booking_parameters":
                return (
                    False,
                    f"⚠️ В заявке {lead_id} не указана конкретная квартира или даты. "
                    f"Чтобы забронировать вручную, отправьте: /book {lead_id} apt-01",
                )
            if err == "booking_date_conflict":
                return False, f"⚠️ Не удалось подтвердить заявку {lead_id}: выбранные даты уже заняты в базе данных."
            return False, f"⚠️ Ошибка подтверждения заявки {lead_id}: {res.get('message') or err}"

        await relay.mark_lead_resolved(lead_id, "confirmed")
        client_id = str(res.get("user_id") or (pending.get("user_id") if pending else "") or "")
        apt_label = (pending.get("apartment_title") if pending else None) or res["apartment_id"]
        booking_id = res.get("booking_id")

        if source_message is not None:
            base_text = source_message.text or ""
            try:
                await source_message.edit_text(
                    f"{base_text}\n\n✅ Бронь подтверждена и записана в БД (ID брони: {booking_id}, {res['apartment_id']}).",
                    reply_markup=None,
                )
            except Exception:
                logger.warning("Не удалось отредактировать карточку заявки %s", lead_id)

        if client_id:
            await relay.end_handover(client_id)
            try:
                await bot.send_message(
                    chat_id=int(client_id),
                    text=(
                        f"✅ Менеджер подтвердил вашу бронь!\n"
                        f"Квартира: {apt_label} ({res['apartment_id']})\n"
                        f"Даты: {res['check_in']} — {res['check_out']}\n"
                        f"Номер брони: {booking_id}. Ждём вас!"
                    ),
                )
            except Exception:
                logger.warning("Не удалось уведомить клиента %s о подтверждении брони", client_id)

        return True, f"✅ Бронь по заявке {lead_id} подтверждена и записана в БД (ID брони: {booking_id})."

    async def _finalize_lead_reject(
        lead_id: str,
        reason: str,
        manager_message_id: int | None = None,
    ) -> tuple[bool, str]:
        pending = await relay.get_pending_lead(lead_id)
        if pending and pending.get("status") != "pending":
            return False, f"Заявка {lead_id} уже обработана (статус: {pending.get('status')})."

        res = await tools.reject_lead_booking(lead_id=lead_id, reason=reason)
        await relay.mark_lead_resolved(lead_id, "rejected")
        client_id = str(res.get("user_id") or (pending.get("user_id") if pending else "") or "")

        msg_id = manager_message_id or (pending.get("manager_message_id") if pending else None)
        if msg_id and manager_chat_id is not None:
            try:
                await bot.edit_message_reply_markup(
                    chat_id=manager_chat_id,
                    message_id=int(msg_id),
                    reply_markup=None,
                )
            except Exception:
                pass

        if client_id:
            await relay.end_handover(client_id)
            try:
                await bot.send_message(
                    chat_id=int(client_id),
                    text=(
                        "❌ К сожалению, менеджер отменил бронирование по вашей заявке.\n"
                        f"Причина: {res['reason']}\n\n"
                        "Если хотите подобрать другие даты или квартиру — просто напишите!"
                    ),
                )
            except Exception:
                logger.warning("Не удалось уведомить клиента %s об отмене брони", client_id)

        return True, f"❌ Заявка {lead_id} отменена (в БД бронь не записана). Причина отправлена клиенту: {res['reason']}"

    @dp.callback_query(F.data.startswith("lead_confirm:"))
    async def cb_lead_confirm(callback: types.CallbackQuery) -> None:
        if manager_chat_id is None or not callback.message or callback.message.chat.id != manager_chat_id:
            await callback.answer("Недостаточно прав.", show_alert=True)
            return
        lead_id = (callback.data or "").split(":", 1)[1]
        ok, msg = await _finalize_lead_confirm(
            lead_id=lead_id,
            source_message=callback.message if isinstance(callback.message, types.Message) else None,
        )
        await callback.answer("Подтверждено" if ok else "Требуется внимание")
        if not ok:
            await callback.message.answer(msg)

    @dp.callback_query(F.data.startswith("lead_reject:"))
    async def cb_lead_reject(callback: types.CallbackQuery) -> None:
        if manager_chat_id is None or not callback.message or callback.message.chat.id != manager_chat_id:
            await callback.answer("Недостаточно прав.", show_alert=True)
            return
        lead_id = (callback.data or "").split(":", 1)[1]
        pending = await relay.get_pending_lead(lead_id)
        if pending and pending.get("status") != "pending":
            await callback.answer(f"Уже обработано ({pending.get('status')}).", show_alert=True)
            return
        await relay.set_pending_rejection(lead_id, callback.message.message_id)
        await callback.answer("Укажите причину отмены")
        await callback.message.answer(
            f"Напишите причину отмены брони по заявке {lead_id} следующим сообщением "
            "(в базу данных бронь записана не будет):"
        )

    @dp.message(Command("book"))
    async def cmd_manager_book(message: types.Message) -> None:
        if not _is_manager_chat(message):
            return
        parts = (message.text or "").split()
        if len(parts) < 3:
            await message.answer("Использование: /book <lead_id> <apt-XX> (например: /book lead-1234abcd apt-01)")
            return
        _, lead_id, apt_id = parts[0], parts[1].strip(), parts[2].strip()
        _, msg = await _finalize_lead_confirm(lead_id=lead_id, apartment_id=apt_id)
        await message.answer(msg)

    @dp.message(Command("operator", "manager"))
    async def cmd_call_operator(message: types.Message) -> None:
        if not message.from_user or _is_manager_chat(message):
            return
        await _escalate_client_to_operator(
            user=message.from_user,
            chat_id=message.chat.id,
            reason_text="Команда /operator от клиента",
        )

    @dp.callback_query(F.data == "call_operator")
    async def cb_call_operator(callback: types.CallbackQuery) -> None:
        if not callback.from_user or not callback.message:
            await callback.answer()
            return
        await callback.answer("Перевожу на оператора...")
        await _escalate_client_to_operator(
            user=callback.from_user,
            chat_id=callback.message.chat.id,
            reason_text="Нажата кнопка «Связаться с оператором»",
        )

    @dp.message(Command("help"))
    async def cmd_help(message: types.Message) -> None:
        if _is_manager_chat(message):
            await message.answer(
                "Команды менеджера:\n"
                "• /chats — список активных диалогов\n"
                "• /to <ID> — переключиться на клиента\n"
                "• /done — завершить диалог (можно с Reply на сообщение клиента)"
            )
            return
        await message.answer("Напишите ваш вопрос или воспользуйтесь /reset для начала нового диалога.")

    async def _handle_manager_message(message: types.Message) -> None:
        if message.text and message.text.startswith("/"):
            await message.answer(
                "Неизвестная команда. Доступные команды: /chats, /to <ID>, /done, /book <lead_id> <apt-XX>, /help."
            )
            return
        pending_reject = await relay.pop_pending_rejection()
        if pending_reject is not None:
            reason_text = (message.text or message.caption or "").strip() or "Без указания причины"
            _, result_msg = await _finalize_lead_reject(
                lead_id=pending_reject["lead_id"],
                reason=reason_text,
                manager_message_id=pending_reject.get("manager_message_id"),
            )
            await message.answer(result_msg)
            return
        reply_id = message.reply_to_message.message_id if message.reply_to_message else None
        target_id, replied_closed = await relay.resolve_target_client(reply_id)
        if replied_closed:
            await message.answer(
                "Диалог с этим клиентом уже завершён. Посмотрите активные диалоги через /chats."
            )
            return
        if not target_id:
            if reply_id is not None:
                await message.answer(
                    "Не удалось определить клиента по этому сообщению. Ответьте (Reply) на уведомление о клиенте или используйте /chats."
                )
            else:
                await message.answer(
                    "Сейчас нет активного диалога с клиентом. Ожидайте новых заявок или обращений."
                )
            return

        try:
            if message.text:
                await bot.send_message(
                    chat_id=int(target_id),
                    text=f"👨‍💼 Менеджер:\n{message.text}",
                )
            else:
                await bot.send_message(
                    chat_id=int(target_id),
                    text="👨‍💼 Сообщение от менеджера:",
                )
                await message.copy_to(chat_id=int(target_id))
            await relay.bind_manager_message(message.message_id, target_id)
        except Exception:
            logger.exception("Не удалось доставить сообщение менеджера клиенту %s", target_id)
            await message.answer(
                "⚠️ Не удалось доставить сообщение клиенту (возможно, пользователь заблокировал бота)."
            )

    async def _relay_client_to_manager(message: types.Message) -> None:
        assert message.from_user is not None
        if manager_chat_id is None:
            return
        client_id = str(message.from_user.id)
        client_label = format_client_label(
            message.from_user.id,
            message.from_user.full_name,
            message.from_user.username,
        )
        try:
            if message.text:
                sent = await bot.send_message(
                    chat_id=manager_chat_id,
                    text=f"💬 {client_label}:\n{message.text}",
                )
                await relay.bind_manager_message(sent.message_id, client_id)
            else:
                header = await bot.send_message(
                    chat_id=manager_chat_id,
                    text=f"📎 Сообщение от {client_label}:",
                )
                copied = await message.copy_to(chat_id=manager_chat_id)
                await relay.bind_manager_message(header.message_id, client_id)
                await relay.bind_manager_message(copied.message_id, client_id)
        except Exception:
            logger.exception("Ошибка пересылки сообщения клиента %s менеджеру", client_id)
            await message.answer(
                "Не удалось доставить сообщение менеджеру. Попробуйте позже или напишите /reset."
            )

    async def _process_client_message(
        client_id: str,
        combined_text: str,
        message: types.Message,
    ) -> None:
        if await relay.is_handed_over(client_id):
            return

        processing_clients.add(client_id)
        await bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
        try:
            decision, handover_event = await engine.handle_message_with_handover(client_id, combined_text)
            reply_text = decision.reply.strip()
            if not reply_text and decision.clarify_questions:
                reply_text = "\n".join(decision.clarify_questions)
            await message.answer(reply_text or "Уточните, пожалуйста, ваш запрос.")

            if handover_event is not None and manager_chat_id is not None:
                client_label = format_client_label(
                    message.from_user.id,
                    message.from_user.full_name,
                    message.from_user.username,
                )
                manager_text = format_manager_handover_message(handover_event, client_label)
                markup = (
                    _lead_action_keyboard(handover_event.lead_id)
                    if handover_event.kind == "lead" and handover_event.lead_id
                    else None
                )
                try:
                    sent = await bot.send_message(
                        chat_id=manager_chat_id,
                        text=manager_text,
                        reply_markup=markup,
                    )
                    if handover_event.kind == "lead" and handover_event.lead_id:
                        await relay.register_pending_lead(handover_event, sent.message_id)
                    await relay.start_handover(client_id, client_label)
                    await relay.bind_manager_message(sent.message_id, client_id)
                    await message.answer(
                        "Заявка отправлена менеджеру — ожидайте подтверждения. "
                        "Вы также можете писать сюда, сообщения передаются менеджеру."
                    )
                except Exception:
                    logger.exception(
                        "Не удалось отправить уведомление менеджеру (MANAGER_CHAT_ID=%s)",
                        manager_chat_id,
                    )
        except Exception:
            logger.exception("Ошибка обработки сообщения")
            await message.answer(
                "Произошла ошибка. Попробуйте позже, напишите /reset или свяжитесь с оператором.",
                reply_markup=_operator_keyboard(),
            )
        finally:
            processing_clients.discard(client_id)

    debouncer: MessageDebouncer[types.Message] = MessageDebouncer(
        delay_seconds=debounce_seconds,
        on_flush=_process_client_message,
    )

    @dp.message()
    async def handle_message(message: types.Message) -> None:
        if not message.from_user:
            return
        if _is_manager_chat(message):
            await _handle_manager_message(message)
            return

        client_id = str(message.from_user.id)
        if await relay.is_handed_over(client_id):
            await _relay_client_to_manager(message)
            return

        if client_id in processing_clients:
            await message.answer(
                "⏳ Подождите, пожалуйста, я ещё обрабатываю ваш предыдущий запрос.\n"
                "Если ответ задерживается — нажмите кнопку ниже или отправьте /operator, чтобы связаться с оператором.",
                reply_markup=_operator_keyboard(),
            )
            return

        if not message.text:
            await message.answer("Пожалуйста, напишите ваш запрос текстовым сообщением.")
            return

        await debouncer.add_message(client_id, message.text, message)

    logger.info("Бот запущен")
    try:
        await dp.start_polling(bot)
    finally:
        await debouncer.close()
        if storage is not None:
            await storage.close()
            logger.info("Пул соединений PostgreSQL закрыт")



if __name__ == "__main__":
    asyncio.run(main())
