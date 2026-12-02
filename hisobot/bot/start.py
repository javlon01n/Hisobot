from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from sqlalchemy import select

from .. import ledger
from ..access import memberships, partnerships, require_partner
from ..models import Role, User
from ..money import InputError, norm_phone
from ..shops import ROLE_NAMES
from .owner import panel as owner_panel
from .shop import panel as shop_panel
from .ui import CONTACT_KB, Cb, btn, esc, kb, show


async def partner_panel(event, s, user, partner_id: int) -> None:
    shop, p = await require_partner(s, user, partner_id)
    b = await ledger.balance(s, p)
    await show(
        event,
        f"🏪 <b>{esc(shop.name)}</b>\n{esc(p.name)}\n\n<b>{ledger.balance_for_partner(b)}</b>",
        kb([btn("📄 Ҳужжатлар", "cdl", id=p.id), btn("📊 Далолатнома", "cak", id=p.id)], [btn("🔄 Янгилаш", "cl", id=p.id)], [btn("🏠 Бош саҳифа", "home")]),
    )


async def home(event, s, user, is_owner: bool) -> None:
    shops, accounts = await memberships(s, user), await partnerships(s, user)
    rows = []
    if is_owner:
        rows.append([btn("👑 Платформа", "own")])
    for shop, m in shops:
        rows.append([btn(f"🏪 {shop.name} ({ROLE_NAMES[Role(m.role)]})", "sh", shop.id)])
    for shop, p in accounts:
        rows.append([btn(f"📒 {shop.name}: менинг ҳисобим", "cl", id=p.id)])
    if len(rows) == 1:
        if is_owner:
            await owner_panel(event, s)
        elif shops:
            await shop_panel(event, s, user, shops[0][0].id)
        else:
            await partner_panel(event, s, user, accounts[0][1].id)
    elif rows:
        await show(event, "Дўконни танланг:", kb(*rows))
    elif not user.phone:
        message = event if isinstance(event, Message) else event.message
        await message.answer(
            "Ассалому алайкум! Ҳисобингизни кўриш учун рақамингизни улашинг.",
            reply_markup=CONTACT_KB,
        )
    else:
        await show(event, f"{user.phone} рақамига ҳисоб топилмади. Дўкон админига мурожаат қилинг.")


def make() -> Router:
    r = Router()

    @r.message(CommandStart())
    async def start(m: Message, s, user, is_owner, state: FSMContext):
        await state.clear()
        await home(m, s, user, is_owner)

    @r.message(Command("raqam"))
    async def ask_phone(m: Message, state: FSMContext):
        await state.clear()
        await m.answer("Рақамингизни улашинг.", reply_markup=CONTACT_KB)

    @r.message(F.contact)
    async def contact(m: Message, s, user, is_owner, state: FSMContext):
        # Faqat Telegram tasdiqlagan o'z raqami: birovning kontakti o'tmaydi.
        if m.contact.user_id != m.from_user.id or m.forward_origin:
            raise InputError("Фақат ўз рақамингизни тугма орқали улашинг")
        phone = norm_phone("+" + m.contact.phone_number.lstrip("+"))
        old = await s.scalar(select(User).where(User.phone == phone, User.id != user.id))
        if old:
            old.phone = None
            await s.flush()
        user.phone = phone
        await s.commit()
        await state.clear()
        await m.answer("Рақамингиз тасдиқланди.", reply_markup=ReplyKeyboardRemove())
        await home(m, s, user, is_owner)

    @r.callback_query(Cb.filter(F.do == "home"))
    async def go_home(c: CallbackQuery, s, user, is_owner, state: FSMContext):
        await state.clear()
        await home(c, s, user, is_owner)

    @r.callback_query(Cb.filter(F.do == "cl"))
    async def client(c: CallbackQuery, callback_data: Cb, s, user):
        await partner_panel(c, s, user, callback_data.id)

    return r
