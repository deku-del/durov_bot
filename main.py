# filename: main.py
"""Точка входа Telegram-бота с нативным Google Gemini SDK (и опциональным PostgreSQL)."""

from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F, types
from aiogram.enums import ChatAction
from aiogram.filters import Command
from dotenv import load_dotenv

from bot_engine import ZoanEngine, current_date_in_timezone
from llm_clients import GeminiClient, LLMClientProtocol, MockLLMClient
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
    today_fn = lambda: current_date_in_timezone(user_timezone)

    storage: PostgresStorage | None = None
    bot: Bot | None = None
    try:
        if use_postgres:
            postgres_dsn = (
                f"postgresql://{os.getenv('POSTGRES_USER', 'postgres')}:"
                f"{os.getenv('POSTGRES_PASSWORD', 'postgres')}@"
                f"{os.getenv('POSTGRES_HOST', 'localhost')}:"
                f"{os.getenv('POSTGRES_PORT', '5432')}/"
                f"{os.getenv('POSTGRES_DB', 'rentals_db')}"
            )
            logger.info("Инициализация PostgreSQL (%s)...", os.getenv("POSTGRES_DB", "rentals_db"))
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
            hold_dates_on_lead=hold_dates_on_lead,
        )

        if use_mock_agent:
            logger.info("Запуск в режиме MockAgent (без внешней LLM)")
            llm_client: LLMClientProtocol = MockLLMClient()
        else:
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

        engine = ZoanEngine(
            llm=llm_client,
            tools=tools,
            timezone_name=user_timezone,
            today_fn=today_fn,
            session_store=session_store,
            use_mock_agent=use_mock_agent,
            fast_tool_reply=True,
        )

        bot = Bot(token=telegram_token)
        dp = Dispatcher()

        @dp.message(Command("start"))
        async def cmd_start(message: types.Message) -> None:
            if not message.from_user:
                return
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
            await engine.areset_session(str(message.from_user.id))
            await message.answer(
                "Сессия сброшена. Напишите, что вас интересует!\n\n"
                "Например: «Свободна ли apt-02 с 10 по 14 июня для 2 гостей?» или "
                "«Ищу квартиру в Москве с 10 по 13 июня на двоих, до 8 000 ₽ за ночь»."
            )

        @dp.message(F.text)
        async def handle_message(message: types.Message) -> None:
            if not message.from_user or not message.text:
                return
            await bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
            try:
                decision = await engine.handle_message(str(message.from_user.id), message.text)
                reply_text = decision.reply.strip()
                if not reply_text and decision.clarify_questions:
                    reply_text = "\n".join(decision.clarify_questions)
                await message.answer(reply_text or "Уточните, пожалуйста, ваш запрос.")
            except Exception:
                logger.exception("Ошибка обработки сообщения")
                await message.answer("Произошла ошибка. Попробуйте позже или напишите /reset")

        logger.info("Бот запущен")
        await dp.start_polling(bot)
    finally:
        if bot is not None:
            await bot.session.close()
        if storage is not None:
            await storage.close()
            logger.info("Пул соединений PostgreSQL закрыт")


if __name__ == "__main__":
    asyncio.run(main())
