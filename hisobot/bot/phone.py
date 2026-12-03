"""Telefon raqamini so'rash: tugma, kontakt yoki qo'lda yozish, keyin tasdiqlash."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove
from sqlalchemy import select

from ..models import User
from ..money import InputError, norm_phone
from .ui import LAST, Cb, btn, drop, kb, show

OWN, SKIP, CANCEL = "📱 Менинг рақамимни юбориш", "⏭ Ҳозирча рақамсиз", "❌ Бекор қилиш"
STATES: set[str] = set()


async def not_in_step(m: Message, state: FSMContext) -> bool:
    return await state.get_state() not in STATES


def is_own(m: Message) -> bool:
    """Telegram tasdiqlagan o'z raqamimi. Birovning yoki uzatilgan kontakt emas."""
    return m.contact.user_id == m.from_user.id and not m.forward_origin


async def verify_own(s, user: User, m: Message) -> str:
    phone = norm_phone("+" + m.contact.phone_number.lstrip("+"))
    old = await s.scalar(select(User).where(User.phone == phone, User.id != user.id))
    if old:
        old.phone = None
        await s.flush()
    user.phone = phone
    await s.commit()
    return phone


async def ask(event: Message | CallbackQuery, whose: str, optional: bool = False,
              own: bool = True) -> None:
    """`own=False`: birovning raqami, adashib o'zinikini yubormasligi uchun o'z raqami tugmasi yo'q."""
    rows = [[KeyboardButton(text=OWN, request_contact=True)]] if own else []
    # Tashlab o'tsa bo'ladigan savolda bekor qilish kerak emas: hamkor allaqachon saqlangan.
    rows.append([KeyboardButton(text=SKIP if optional else CANCEL)])
    m = event if isinstance(event, Message) else event.message
    sent = await m.answer(
        f"{whose}\n\n"
        + ("• Ўзингизники бўлса: пастдаги «Менинг рақамимни юбориш» тугмасини босинг.\n" if own else "") +
        "• 📎 → Контакт орқали одамни танлаб юборинг.\n"
        "• Ёки рақамни ёзинг: +998901234567",
        reply_markup=ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=True))
    LAST[sent.chat.id] = sent.message_id
    if isinstance(event, CallbackQuery):
        # Kiritish paytida bosilgan menyu ko'rinib turmasin.
        await drop(m.bot or event.bot, m.chat.id, m.message_id)
        await event.answer()


def step(r: Router, state_, whose: str, done, optional: bool = False, confirm: bool = True,
         own: bool = True) -> None:
    """`done(event, phone, s, user, state)` raqam tasdiqlangach chaqiriladi. Huquqni u qayta tekshiradi."""
    STATES.add(state_.state)

    @r.message(state_, F.text == CANCEL)
    async def cancel(m: Message, s, user, is_owner, state: FSMContext):
        from .start import home

        await state.clear()
        await m.answer("Бекор қилинди.", reply_markup=ReplyKeyboardRemove())
        await home(m, s, user, is_owner)

    @r.message(state_, F.text | F.contact)
    async def got(m: Message, s, user, state: FSMContext):
        if m.contact:
            phone = await verify_own(s, user, m) if is_own(m) else norm_phone(m.contact.phone_number)
        elif optional and m.text.strip() in (SKIP, "-"):
            phone = None
        else:
            phone = norm_phone(m.text)
        await m.answer(f"Қабул қилинди: {phone or 'рақамсиз'}", reply_markup=ReplyKeyboardRemove())
        if phone is None or not confirm:
            await done(m, phone, s, user, state)
            return
        await state.update_data(pending=phone)
        # Raqam tugmada ham bor: eski tasdiq tugmasi yangi raqamni tasdiqlab qo'ymaydi.
        await show(m, f"Рақам тўғрими?\n<b>{phone}</b>", kb(
            [btn("✅ Тўғри", "phok", arg=phone), btn("✏️ Бошқа рақам", "phno")]))

    @r.callback_query(state_, Cb.filter(F.do == "phok"))
    async def ok(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        phone = (await state.get_data()).get("pending")
        if not phone or phone != callback_data.arg:
            raise InputError("Бу тугма эскирган")
        await done(c, phone, s, user, state)

    @r.callback_query(state_, Cb.filter(F.do == "phno"))
    async def again(c: CallbackQuery, state: FSMContext):
        await state.update_data(pending=None)
        await ask(c, whose, optional, own)
