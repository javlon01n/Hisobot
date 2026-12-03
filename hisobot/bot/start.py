from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from .. import documents as D
from .. import ledger
from ..access import memberships, partnerships, require_partner
from ..models import Role
from ..money import InputError
from ..shops import ROLE_NAMES
from .docs import LIST, Draft, list_text
from .phone import STATES, is_own, not_in_step, verify_own
from .owner import panel as owner_panel
from .shop import panel as shop_panel
from .ui import CONTACT_KB, Cb, amount, btn, esc, kb, show


async def partner_panel(event, s, user, partner_id: int) -> None:
    shop, p = await require_partner(s, user, partner_id)
    b = await ledger.balance(s, p)
    docs, _ = await D.listing(s, p, 0, LIST)
    await show(
        event,
        f"🏪 <b>{esc(shop.name)}</b>\n{esc(p.name)}\n\n{amount(ledger.balance_for_partner(b))}"
        + ("\n\n🧾 <b>Охирги ёзувлар</b>" + list_text(docs, D.PARTNER_NAMES) if docs else ""),
        kb([btn("🧾 Ҳамма ёзувлар", "cdl", id=p.id), btn("📊 Далолатнома: PDF, Excel", "cak", id=p.id)], [btn("🔄 Янгилаш", "cl", id=p.id)], [btn("🏠 Бош саҳифа", "home")]),
    )


async def home(event, s, user, is_owner: bool) -> None:
    shops, accounts = await memberships(s, user), await partnerships(s, user)
    rows = []
    for shop, m in shops:
        rows.append([btn(f"🏪 {shop.name}", "sh", shop.id)])
    for shop, p in accounts:
        rows.append([btn(f"📒 {shop.name}", "cl", id=p.id)])
    if not rows and is_owner:
        await owner_panel(event, s)
    elif len(rows) == 1:
        if shops:
            await shop_panel(event, s, user, shops[0][0].id)
        else:
            await partner_panel(event, s, user, accounts[0][1].id)
    elif rows:
        out = ["Танланг:"]
        out += [f"🏪 {esc(shop.name)}: {ROLE_NAMES[Role(m.role)]}" for shop, m in shops]
        out += [f"📒 {esc(shop.name)}: менинг ҳисобим" for shop, _ in accounts]
        await show(event, "\n\n".join(out), kb(*rows))
    elif not user.phone:
        message = event if isinstance(event, Message) else event.message
        await message.answer(
            "Ассалому алайкум! Кириш учун рақамингизни улашинг: пастдаги «📱 Рақамни улашиш» тугмасини босинг.",
            reply_markup=CONTACT_KB,
        )
    else:
        await show(event, f"{user.phone} рақамига ҳисоб топилмади. Дўкон админига мурожаат қилинг.")


def make() -> Router:
    r = Router()

    @r.message(CommandStart())
    async def start(m: Message, s, user, is_owner, state: FSMContext):
        d = await state.get_data()
        if d.get("items") and not d.get("doc"):
            # Yozilgan tovarlar /start bosilgani uchun yo'qolib qolmasin.
            await state.set_state(Draft.edit)
            await show(m, f"📝 Сақланмаган ёзув бор: {len(d['items'])} та товар.", kb(
                [btn("▶️ Давом эттириш", "dback")], [btn("🗑 Ташлаб, менюга ўтиш", "home")]))
            return
        if await state.get_state() in STATES:  # raqam so'ragan pastki tugmalar yopiladi
            await m.answer("🏠", reply_markup=ReplyKeyboardRemove())
        await state.clear()
        await home(m, s, user, is_owner)

    @r.message(Command("platforma"))
    async def platform(m: Message, s, is_owner, state: FSMContext):
        # Obuna bo'limi menyuda yo'q: savdo yozayotgan odam adashib kirib qolmasin.
        await state.clear()
        if is_owner:
            await owner_panel(m, s)
        else:
            await m.answer("Тушунмадим. Бош саҳифа учун /start босинг.")

    @r.message(Command("raqam"))
    async def ask_phone(m: Message, state: FSMContext):
        await state.clear()
        await m.answer("Рақамингизни улашинг.", reply_markup=CONTACT_KB)

    @r.message(F.contact, not_in_step)
    async def contact(m: Message, s, user, is_owner, state: FSMContext):
        # Faqat Telegram tasdiqlagan o'z raqami: birovning kontakti o'tmaydi.
        if not is_own(m):
            raise InputError("Фақат ўз рақамингизни тугма орқали улашинг")
        await verify_own(s, user, m)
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
