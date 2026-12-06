"""Точка входа Telegram-бота Zoan на базе aiogram v3.

Отвечает только за транспорт (приём и отправку сообщений в Telegram),
вся бизнес-логика и работа с LLM инкапсулированы в ZoanEngine.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatAction
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from dotenv import load_dotenv
from openai import AsyncOpenAI

from bot_engine import OpenAICompatibleClient, ZoanEngine, current_date_in_timezone
from storage import SqliteStorage
from tools import RentalTools

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def build_engine() -> tuple[ZoanEngine, SqliteStorage | None]:
    # Собираем зависимости здесь, чтобы ZoanEngine оставался изолированным от Telegram
    # и его можно было легко тестировать или переиспользовать вне aiogram.
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set")

    base_url = os.getenv("OPENAI_BASE_URL") or None
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    user_timezone = os.getenv("USER_TIMEZONE", "Europe/Moscow")
    db_path = os.getenv("DATABASE_PATH", "").strip()
    allow_search = os.getenv("ALLOW_SEARCH_APARTMENTS", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=30.0)
    llm = OpenAICompatibleClient(client=client, model=model)
    today_fn = lambda: current_date_in_timezone(user_timezone)

    storage: SqliteStorage | None = None
    if db_path:
        # При указании DATABASE_PATH подключаем постоянную SQLite-БД для квартир,
        # FAQ, заявок, эскалаций и диалоговых сессий.
        storage = SqliteStorage(db_path=Path(db_path))
        tools = RentalTools(
            today_fn=today_fn,
            apartments_repo=storage,
            faq_repo=storage,
            leads_repo=storage,
            escalations_repo=storage,
        )
        engine = ZoanEngine(
            llm=llm,
            tools=tools,
            timezone_name=user_timezone,
            today_fn=today_fn,
            session_store=storage,
            allow_search_apartments=allow_search,
        )
    else:
        data_dir = Path(__file__).parent / "data"
        tools = RentalTools(
            leads_log=data_dir / "leads.jsonl",
            escalations_log=data_dir / "escalations.jsonl",
            today_fn=today_fn,
        )
        engine = ZoanEngine(
            llm=llm,
            tools=tools,
            timezone_name=user_timezone,
            today_fn=today_fn,
            allow_search_apartments=allow_search,
        )
    return engine, storage


async def main() -> None:
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

    engine, storage = build_engine()
    bot = Bot(token=token)
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def handle_start(message: Message) -> None:
        if not message.from_user:
            return
        # Сбрасываем старую сессию при /start, чтобы новый сценарий не наследовал
        # устаревшие фильтры (город, даты, число гостей) из прошлого диалога.
        await engine.areset_session(message.from_user.id)
        try:
            decision = await engine.handle_message(message.from_user.id, "/start")
            reply = decision.reply.strip()
        except Exception:
            logger.exception("Failed to handle /start for user %s", message.from_user.id)
            reply = ""
        await message.answer(
            reply or "Привет! Я Zoan — помощник по посуточной аренде квартир."
        )

    @dp.message(Command("reset"))
    async def handle_reset(message: Message) -> None:
        if not message.from_user:
            return
        # Ручной сброс полезен для тестирования разных сценариев без перезапуска бота.
        await engine.areset_session(message.from_user.id)
        await message.answer("Диалог сброшен. Напишите, какую квартиру вы ищете.")

    @dp.message(F.text)
    async def handle_text(message: Message) -> None:
        if not message.from_user or not message.text:
            return
        try:
            # Показываем статус «печатает...», так как запрос к LLM и инструментам занимает 1–3 секунды.
            await bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
            decision = await engine.handle_message(message.from_user.id, message.text)
            reply_text = decision.reply.strip()
            # Страховка на случай, если LLM вернула action="clarify" с заполненным списком
            # clarify_questions, но оставила поле reply пустым.
            if not reply_text and decision.clarify_questions:
                reply_text = "\n".join(decision.clarify_questions)
            if not reply_text:
                reply_text = "Уточните, пожалуйста, ваш запрос."
            await message.answer(reply_text)
        except Exception:
            logger.exception("Failed to process message for user %s", message.from_user.id)
            await message.answer("Извините, произошла временная ошибка. Попробуйте повторить запрос чуть позже.")

    logger.info("Zoan Telegram bot started (db=%s)", "sqlite" if storage else "memory+jsonl")
    try:
        await dp.start_polling(bot)
    finally:
        if storage is not None:
            storage.close()


if __name__ == "__main__":
    asyncio.run(main())
