import logging

from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..access import Denied
from ..config import use_zone
from ..models import User
from ..money import InputError
from .ui import LAST, drop
from . import docs, expenses, owner, profit, settings, shop, start, stats

log = logging.getLogger(__name__)


class Context(BaseMiddleware):
    """Baza seansi va foydalanuvchini beradi, tushunarli xatolarni ko'rsatadi."""

    def __init__(self, sessions, owner_ids):
        self.sessions, self.owner_ids = sessions, owner_ids

    async def __call__(self, handler, event, data):
        tg = event.from_user
        use_zone(None)
        async with self.sessions() as s:
            user = await s.scalar(select(User).where(User.telegram_id == tg.id))
            if not user:
                user = User(telegram_id=tg.id, name=tg.full_name[:200])
                s.add(user)
                try:
                    await s.commit()
                except IntegrityError:  # birinchi ikki xabar bir vaqtda keldi
                    await s.rollback()
                    user = await s.scalar(select(User).where(User.telegram_id == tg.id))
            data.update(s=s, user=user, is_owner=tg.id in self.owner_ids)
            state = data["state"]
            asked = await state.get_state() if isinstance(event, Message) else None
            screen = LAST.get(event.chat.id) if asked else None
            try:
                result = await handler(event, data)
                await s.commit()
                # Javob qabul qilindi: eski savol chatda osilib turmasin.
                if screen and (LAST.get(event.chat.id) != screen or await state.get_state() != asked):
                    await drop(event.bot, event.chat.id, screen)
                return result
            except (Denied, InputError) as e:
                await s.rollback()
                await _tell(event, str(e))
            except Exception:
                await s.rollback()
                log.exception("Xato")
                await _tell(event, "Хатолик юз берди. Қайта уриниб кўринг.")


async def _tell(event, text: str) -> None:
    try:
        if isinstance(event, CallbackQuery):
            await event.answer(text[:200], show_alert=True)
        else:
            await event.answer(text)
    except TelegramBadRequest:
        log.warning("Xato matni yuborilmadi")


async def _stale(c: CallbackQuery, s, user, is_owner, state: FSMContext) -> None:
    await c.answer("Бу тугма эскирган.", show_alert=True)
    if await state.get_state():
        return  # boshlangan yozuv yo'qolmasin
    await start.home(c.message, s, user, is_owner)


async def _unknown(m: Message, s, user, is_owner, state: FSMContext) -> None:
    if m.text and await docs.offer(m, s, user, state, m.text):
        return
    if await state.get_state():
        await m.answer("Тушунмадим. Юқоридаги саволга жавоб ёзинг ёки /start босинг.")
        return
    await m.answer("Тушунмадим. Бош саҳифа: /start\nСавдони шундай ёзинг: Гўшт 2 кг 145000")
    await start.home(m, s, user, is_owner)


def build(sessions, owner_ids) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    root = Router()
    # Hisob guruhda ko'rinib qolmasligi uchun bot faqat shaxsiy chatda ishlaydi.
    dp.message.filter(F.chat.type == "private")
    dp.callback_query.filter(F.message.chat.type == "private")
    for observer in (root.message, root.callback_query):
        observer.outer_middleware(Context(sessions, owner_ids))
    root.include_routers(start.make(), owner.make(), shop.make(), docs.make(), stats.make(), profit.make(), expenses.make(), settings.make())
    last = Router()
    last.callback_query.register(_stale)
    last.message.register(_unknown)
    root.include_router(last)
    dp.include_router(root)
    return dp


