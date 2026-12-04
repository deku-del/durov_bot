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

from bot_engine import OpenAICompatibleClient, ZoanEngine
from tools import RentalTools

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def build_engine() -> ZoanEngine:
    # Собираем зависимости здесь, чтобы ZoanEngine оставался изолированным от Telegram
    # и его можно было легко тестировать или переиспользовать вне aiogram.
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set")

    base_url = os.getenv("OPENAI_BASE_URL") or None
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    llm = OpenAICompatibleClient(client=client, model=model)
    data_dir = Path(__file__).parent / "data"
    tools = RentalTools(
        leads_log=data_dir / "leads.jsonl",
        escalations_log=data_dir / "escalations.jsonl",
    )
    return ZoanEngine(llm=llm, tools=tools)


async def main() -> None:
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

    engine = build_engine()
    bot = Bot(token=token)
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def handle_start(message: Message) -> None:
        if not message.from_user:
            return
        # Сбрасываем старую сессию при /start, чтобы новый сценарий не наследовал
        # устаревшие фильтры (город, даты, число гостей) из прошлого диалога.
        engine.reset_session(message.from_user.id)
        decision = await engine.handle_message(message.from_user.id, "/start")
        await message.answer(
            decision.reply.strip() or "Привет! Я Zoan — помощник по посуточной аренде квартир."
        )

    @dp.message(Command("reset"))
    async def handle_reset(message: Message) -> None:
        if not message.from_user:
            return
        # Ручной сброс полезен для тестирования разных сценариев без перезапуска бота.
        engine.reset_session(message.from_user.id)
        await message.answer("Диалог сброшен. Напишите, какую квартиру вы ищете.")

    @dp.message(F.text)
    async def handle_text(message: Message) -> None:
        if not message.from_user or not message.text:
            return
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

    logger.info("Zoan Telegram bot started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
