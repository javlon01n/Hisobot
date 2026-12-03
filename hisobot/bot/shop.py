"""Do'kon paneli: hamkorlar va adminlar."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from .. import ledger
from ..access import ROLE_PERMS, Perm, in_grace, can_write, require_member, shop_partner
from ..models import Role
from ..money import fmt_som, parse_money
from ..shops import (
    ROLE_NAMES, add_member, add_partner, clean_name, members, registered, remove_member,
)
from . import phone
from .docs import TITLES, begin
from .ui import PAGE, Cb, amount, btn, esc, kb, page_row, show


PARTNER_PHONE = "Ҳамкорнинг телефон рақамини юборинг."
MEMBER_PHONE = "Янги админнинг телефон рақамини юборинг."


class Add(StatesGroup):
    p_name = State()
    p_phone = State()
    p_side = State()
    p_opening = State()
    m_phone = State()
    m_role = State()


async def panel(event, s, user, shop_id: int) -> None:
    shop, m = await require_member(s, user, shop_id)
    perms = ROLE_PERMS[Role(m.role)]
    text = f"🏪 <b>{esc(shop.name)}</b>\n{ROLE_NAMES[Role(m.role)]}"
    if Perm.reports in perms:
        balances = [b for _, b in await ledger.shop_balances(s, shop.id)]
        text += (f"\n\n🔴 Мен қарздорман:\n<b>{fmt_som(-sum(b for b in balances if b < 0))}</b>"
                 f"\n\n🟢 Менга қарздор:\n<b>{fmt_som(sum(b for b in balances if b > 0))}</b>")
    if in_grace(shop):
        text += f"\n\n⚠️ Обуна {shop.paid_until:%d.%m.%Y} да тугаган. Тез орада ёзиш ёпилади."
    elif not can_write(shop):
        text += "\n\n⛔️ Янги ёзув киритиш ёпилган. Эски маълумотлар кўринади."
    await show(event, text, kb(
        *([[btn(t, "go", shop.id, arg=k)] for k, t in TITLES.items()] if can_write(shop) else []),
        [btn("👥 Ҳамкорлар ва қарзлар", "pl", shop.id)],
        [btn("📈 Ҳисобот", "rep", shop.id, arg="month")] if Perm.reports in perms else [],
        [btn("🔑 Админлар", "ml", shop.id)] if Perm.manage in perms else [],
        [btn("⚙️ Созламалар", "set", shop.id)] if Perm.manage in perms else [],
        [btn("🏠 Бош саҳифа", "home")],
    ))


async def partner_list(event, s, user, shop_id: int, page: int = 0) -> None:
    shop, m = await require_member(s, user, shop_id)
    rows = await ledger.shop_balances(s, shop.id)
    buttons, lines = [], []
    for p, b in rows[page * PAGE:(page + 1) * PAGE]:
        mark = "⚪️" if b == 0 else ("🟢" if b > 0 else "🔴")
        buttons.append([btn(f"{mark} {p.name}", "p", shop.id, p.id)])
        lines.append(f"{mark} {esc(p.name)}\n<b>{fmt_som(abs(b))}</b>")
    await show(event, "👥 <b>Ҳамкорлар</b>\n🔴 мен қарздорман, 🟢 у қарздор\n\n" + "\n\n".join(lines), kb(
        *buttons, page_row("pl", shop.id, page, len(rows)),
        [btn("➕ Янги ҳамкор", "pnew", shop.id)] if Perm.catalog in ROLE_PERMS[Role(m.role)] else [],
        [btn("⬅️ Орқага", "sh", shop.id)],
    ))


async def partner_card(event, s, user, shop_id: int, partner_id: int) -> None:
    shop, m = await require_member(s, user, shop_id)
    p = await shop_partner(s, shop.id, partner_id)
    b = await ledger.balance(s, p)
    if not p.phone:
        status = "Рақами ёзилмаган"
    elif await registered(s, p.phone):
        status = f"{p.phone}, ботга кирган ✅"
    else:
        me = await event.bot.me()
        status = f"{p.phone}, ҳали кирмаган. Ҳавола:\nhttps://t.me/{me.username}?start=p"
    await show(event, f"👤 <b>{esc(p.name)}</b>\n\n{amount(ledger.balance_for_shop(b))}\n\n{status}",
               kb(
        *([[btn(t, "dnew", shop.id, p.id, k)] for k, t in TITLES.items()] if can_write(shop) else []),
        [btn("📱 Рақамни ўзгартириш", "pphone", shop.id, p.id)]
        if can_write(shop) and Perm.catalog in ROLE_PERMS[Role(m.role)] else [],
        [btn("📄 Ҳужжатлар", "dl", shop.id, p.id), btn("📊 Далолатнома", "ak", shop.id, p.id)], [btn("⬅️ Орқага", "pl", shop.id)]))


async def member_list(event, s, user, shop_id: int) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.manage)
    lines, rows = [], []
    for m in await members(s, shop.id):
        u = await registered(s, m.phone)
        lines.append(f"{ROLE_NAMES[Role(m.role)]}: {m.phone} {esc(u.name) + ' ✅' if u else '(кирмаган)'}")
        if m.role != Role.main:
            rows.append([btn(f"❌ {m.phone}", "mdel", shop.id, m.id)])
    me = await event.bot.me()
    await show(event, "🔑 <b>Админлар</b>\n\n" + "\n".join(lines)
               + f"\n\nЯнги админга ҳавола: https://t.me/{me.username}?start=a",
               kb(*rows, [btn("➕ Админ қўшиш", "mnew", shop.id)], [btn("⬅️ Орқага", "sh", shop.id)]))


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "sh"))
    async def open_panel(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await panel(c, s, user, callback_data.shop)

    @r.callback_query(Cb.filter(F.do == "pl"))
    async def partners(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await partner_list(c, s, user, callback_data.shop, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "p"))
    async def partner(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await partner_card(c, s, user, callback_data.shop, callback_data.id)

    # --- hamkor qo'shish ---
    @r.callback_query(Cb.filter(F.do == "pnew"))
    async def p_new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await require_member(s, user, callback_data.shop, Perm.catalog)
        await state.set_state(Add.p_name)
        await state.set_data({"shop": callback_data.shop, "then": callback_data.arg})
        await show(c, "Ҳамкор номини ёзинг (масалан: Қассоб Сардор):",
                   kb([btn("Бекор қилиш", "go" if callback_data.arg else "pl", callback_data.shop, arg=callback_data.arg)]))

    @r.message(Add.p_name, F.text)
    async def p_name(m: Message, state: FSMContext):
        await state.update_data(name=clean_name(m.text))
        await state.set_state(Add.p_phone)
        await phone.ask(m, PARTNER_PHONE, optional=True)

    async def p_phone(event, number, s, user, state: FSMContext):
        await state.update_data(phone=number)
        await state.set_state(Add.p_side)
        await show(event, "Бошланғич ҳисоб қандай?", kb(
            [btn("Ҳисоб тенг", "pside", arg="0")],
            [btn("Мен қарздорман", "pside", arg="-"), btn("У қарздор", "pside", arg="+")],
        ))

    phone.step(r, Add.p_phone, PARTNER_PHONE, p_phone, optional=True)

    async def finish(event, s, user, state: FSMContext, opening: int):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        p = await add_partner(s, user, shop, d["name"], d["phone"], opening)
        await state.clear()
        await s.commit()
        if d.get("then"):  # yozuv o'rtasida qo'shilgan hamkor: yozuv davom etadi
            await begin(event, s, user, state, shop.id, p.id, d["then"])
            return
        await partner_card(event, s, user, shop.id, p.id)

    @r.callback_query(Add.p_side, Cb.filter(F.do == "pside"))
    async def p_side(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        if callback_data.arg == "0":
            await finish(c, s, user, state, 0)
            return
        await state.update_data(sign=-1 if callback_data.arg == "-" else 1)
        await state.set_state(Add.p_opening)
        await show(c, "Қарз суммасини ёзинг:")

    @r.message(Add.p_opening, F.text)
    async def p_opening(m: Message, s, user, state: FSMContext):
        sign = (await state.get_data())["sign"]
        await finish(m, s, user, state, sign * parse_money(m.text))

    # --- adminlar ---
    @r.callback_query(Cb.filter(F.do == "ml"))
    async def m_list(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await member_list(c, s, user, callback_data.shop)

    @r.callback_query(Cb.filter(F.do == "mnew"))
    async def m_new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await require_member(s, user, callback_data.shop, Perm.manage)
        await state.set_state(Add.m_phone)
        await state.set_data({"shop": callback_data.shop})
        await phone.ask(c, MEMBER_PHONE)

    async def m_phone(event, number, s, user, state: FSMContext):
        await state.update_data(phone=number)
        await state.set_state(Add.m_role)
        await show(event, "Ролини танланг:", kb(
            [btn(ROLE_NAMES[x], "mrole", arg=x) for x in (Role.admin, Role.cashier)]))

    phone.step(r, Add.m_phone, MEMBER_PHONE, m_phone)

    @r.callback_query(Add.m_role, Cb.filter(F.do == "mrole"))
    async def m_role(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.manage)
        await add_member(s, user, shop, d["phone"], Role(callback_data.arg))
        await state.clear()
        await s.commit()
        await member_list(c, s, user, shop.id)

    @r.callback_query(Cb.filter(F.do == "mdel"))
    async def m_del(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.manage)
        await remove_member(s, user, shop, callback_data.id)
        await s.commit()
        await member_list(c, s, user, shop.id)

    return r
