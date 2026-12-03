"""Do'kon sozlamalari, tarix, hamkor raqami va hamkor savoli."""

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select

from ..access import Denied, Perm, partner_document, require_member, require_partner, shop_partner
from ..config import TZ, local, now
from ..models import Audit, Member, Role, ShopZone
from ..money import InputError
from ..shops import audit, clean_name, registered, set_partner_phone
from . import phone
from .shop import partner_card
from .ui import PAGE, Cb, btn, esc, kb, page_row, show



class Edit(StatesGroup):
    name = State()
    requisites = State()
    phone = State()
    question = State()


ZONES = {
    "Asia/Tashkent": "Тошкент", "Asia/Seoul": "Сеул", "Europe/Moscow": "Москва", "Asia/Almaty": "Алмати",
    "Asia/Bishkek": "Бишкек", "Asia/Dushanbe": "Душанбе", "Europe/Istanbul": "Истанбул", "Asia/Dubai": "Дубай",
}


def zone_name(zone: str | None) -> str:
    return ZONES.get(zone or TZ.key, zone or TZ.key)


async def settings(event, s, user, shop_id: int) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.manage)
    await show(event, f"⚙️ <b>Созламалар</b>\n\nНоми: {esc(shop.name)}\n"
               f"Реквизитлар (PDF учун): {esc(shop.requisites or 'ёзилмаган')}\n"
               f"Вақт: {zone_name(shop.zone)}, ҳозир {local(now()):%d.%m.%Y %H:%M}\n"
               f"Обуна: {shop.paid_until:%d.%m.%Y} гача", kb(
                   [btn("✏️ Номи", "sedit", shop.id, arg="name"),
                    btn("✏️ Реквизитлар", "sedit", shop.id, arg="requisites")],
                   [btn("🕐 Вақт минтақаси", "szone", shop.id)],
                   [btn("🕘 Ўзгаришлар тарихи", "hist", shop.id)],
                   [btn("⬅️ Орқага", "sh", shop.id)]))


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "set"))
    async def open_(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await settings(c, s, user, callback_data.shop)

    @r.callback_query(Cb.filter(F.do == "sedit"))
    async def edit(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await require_member(s, user, callback_data.shop, Perm.manage)
        asks = {"name": "Дўконнинг янги номини ёзинг:",
                "requisites": "Реквизитларни ёзинг (манзил, телефон, СТИР):"}
        if callback_data.arg not in asks:
            raise Denied("Бундай амал йўқ")
        await state.set_state(getattr(Edit, callback_data.arg))
        await state.set_data({"shop": callback_data.shop})
        await show(c, asks[callback_data.arg], kb([btn("Бекор қилиш", "set", callback_data.shop)]))

    @r.message(Edit.name, F.text)
    @r.message(Edit.requisites, F.text)
    async def save(m: Message, s, user, state: FSMContext):
        is_name = await state.get_state() == Edit.name.state
        shop, _ = await require_member(s, user, (await state.get_data())["shop"], Perm.manage)
        if is_name:
            shop.name = clean_name(m.text)
            audit(s, shop.id, user, f"Дўкон номи: {shop.name}")
        else:
            if len(m.text) > 500:
                raise InputError("Реквизит 500 белгидан ошмасин")
            shop.requisites = m.text.strip()
            audit(s, shop.id, user, "Реквизитлар ўзгарди")
        await state.clear()
        await s.commit()
        await settings(m, s, user, shop.id)

    @r.callback_query(Cb.filter(F.do == "szone"))
    async def zone(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.manage)
        names = list(ZONES)
        if not callback_data.arg:
            await show(c, "🕐 Дўкон қайси шаҳар вақти билан ишлайди?\n\nЁзувлардаги соат шу вақтда кўринади.", kb(
                *[[btn(f"{'✅ ' if z == (shop.zone or TZ.key) else ''}{t}", "szone", shop.id, arg=str(n))]
                  for n, (z, t) in enumerate(ZONES.items())], [btn("⬅️ Орқага", "set", shop.id)]))
            return
        if callback_data.arg not in map(str, range(len(names))):
            raise Denied("Бундай вақт минтақаси йўқ")
        z = names[int(callback_data.arg)]
        await s.merge(ShopZone(shop_id=shop.id, zone=z))
        audit(s, shop.id, user, f"Вақт минтақаси: {ZONES[z]}")
        await s.commit()
        await s.refresh(shop, ["zone"])
        await settings(c, s, user, shop.id)

    @r.callback_query(Cb.filter(F.do == "hist"))
    async def history(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.manage)
        page = max(callback_data.id, 0)
        total = await s.scalar(select(func.count(Audit.id)).where(Audit.shop_id == shop.id))
        rows = await s.scalars(select(Audit).where(Audit.shop_id == shop.id)
                               .order_by(Audit.id.desc()).offset(page * PAGE).limit(PAGE))
        lines = [f"{local(a.created_at):%d.%m.%Y %H:%M} {esc(a.user_name[:40])}: {esc(a.text[:200])}" for a in rows]
        await show(c, "🕘 <b>Тарих</b>\n\n" + "\n\n".join(lines), kb(
            page_row("hist", shop.id, page, total), [btn("⬅️ Орқага", "set", shop.id)]))

    # --- hamkor raqami ---
    @r.callback_query(Cb.filter(F.do == "pphone"))
    async def change_phone(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        p = await shop_partner(s, shop.id, callback_data.id)
        await state.set_state(Edit.phone)
        await state.set_data({"shop": shop.id, "partner": p.id})
        await phone.ask(c, f"{esc(p.name)} учун янги рақамни юборинг. Ҳисобни энди фақат шу рақам эгаси кўради.", own=False)

    async def save_phone(event, number, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        p = await shop_partner(s, shop.id, d["partner"])
        await set_partner_phone(s, user, p, number)
        await state.clear()
        await s.commit()
        await partner_card(event, s, user, shop.id, p.id)

    phone.step(r, Edit.phone, "Янги рақамни юборинг.", save_phone, own=False)

    # --- hamkor savoli ---
    @r.callback_query(Cb.filter(F.do == "ask"))
    async def ask(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        _, p = await require_partner(s, user, callback_data.shop)
        doc = await partner_document(s, p, callback_data.id)
        await state.set_state(Edit.question)
        await state.set_data({"partner": p.id, "doc": doc.id})
        await show(c, f"{doc.number} бўйича саволингизни ёзинг:", kb([btn("Бекор қилиш", "cd", p.id, doc.id)]))

    @r.message(Edit.question, F.text)
    async def question(m: Message, s, user, state: FSMContext):
        if len(m.text) > 1000:
            raise InputError("Савол 1000 белгидан ошмасин")
        d = await state.get_data()
        shop, p = await require_partner(s, user, d["partner"])
        doc = await partner_document(s, p, d["doc"])
        await state.clear()
        phone_ = await s.scalar(select(Member.phone).where(
            Member.shop_id == shop.id, Member.role == Role.main, Member.active))
        boss = await registered(s, phone_)
        try:
            if not boss:
                raise InputError("Админ ҳали ботга кирмаган. Унга қўнғироқ қилинг.")
            await m.bot.send_message(
                boss.telegram_id, f"❓ <b>{esc(p.name)}</b> ({p.phone}), {doc.number} бўйича савол:\n\n{esc(m.text)}",
                reply_markup=kb([btn("Ҳужжатни очиш", "d", shop.id, doc.id)]))
        except TelegramAPIError:
            raise InputError("Савол юборилмади. Админга қўнғироқ қилинг.") from None
        await show(m, "✅ Саволингиз админга юборилди.", kb([btn("⬅️ Ҳужжат", "cd", p.id, doc.id)]))

    return r
