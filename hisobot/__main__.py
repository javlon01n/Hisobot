import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties

from aiogram.types import BotCommand

from . import numbers
from .bot.app import build
from .config import load
from .db import connect, create_tables


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    cfg = load()
    engine, sessions = connect(cfg.database_url)
    await create_tables(engine)
    async with sessions.begin() as s:
        if n := await numbers.renumber_old(s):
            logging.info("Yangi ko'rinishdagi raqam olgan eski hujjatlar: %d", n)
    bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    # Raqam ulashish menyuda yo'q: ro'yxatdan o'tmagan odamga /start tugmani o'zi ko'rsatadi.
    await bot.set_my_commands([
        BotCommand(command="start", description="Бош саҳифа: кирим, чиқим, ҳисобот")])
    await build(sessions, cfg.owner_ids).start_polling(bot)


asyncio.run(main())
