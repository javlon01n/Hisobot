import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties

from .bot.app import build
from .config import load
from .db import connect, create_tables


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    cfg = load()
    engine, sessions = connect(cfg.database_url)
    await create_tables(engine)
    bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    await build(sessions, cfg.owner_ids).start_polling(bot)


asyncio.run(main())
