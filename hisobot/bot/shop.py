"""Do'kon paneli: hamkorlar va adminlar."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from .. import documents as D
from .. import ledger, paid, sides
from .. import profit as P
from .. import reports as R
from ..access import (
    ROLE_PERMS, Perm, can_write, in_grace, memberships, partnerships, require_member, shop_partner,
)
from ..models import Kind, Role
from ..money import InputError, fmt_money, fmt_som, norm_phone, parse_money, words
from ..parse import parse_line, split_phone
from ..shops import (
    ROLE_NAMES, add_member, add_partner, clean_name, member, members, partner_by_name, registered,
    remove_member, rename_member, rename_partner, set_opening, set_partner_phone,
)
from . import phone
from .docs import ACTIONS, ADJUST, LIST, NEW, PEOPLE, SECTION, TITLES, begin, home_btn, list_text, offer
from .ui import PAGE, Cb, amount, btn, esc, invite_text, kb, share, show


PARTNER_PHONE = ("📱 Энди ҳамкорнинг телефон рақамини юборинг.\n"
                 "Шу рақам билан ботга кирса, фақат сиз билан ҳисобини кўради.")
MEMBER_PHONE = "Янги админнинг телефон рақамини юборинг."


class Add(StatesGroup):
    p_name = State()
    p_phone = State()
    p_side = State()
    p_opening = State()
    p_rename = State()
    p_find = State()
    m_name = State()
    m_rename = State()
    m_phone = State()
    m_role = State()


CARD = {"pay": "💵 Пул олдим / бердим", "spay": "💵 Пул бердим / олдим",
        "ret": "↩️ У товар қайтарди", "sret": "↩️ Мен товар қайтардим"}


def mark(b: int) -> str:
    return "⚪️" if b == 0 else ("🟢" if b > 0 else "🔴")


async def panel(event, s, user, shop_id: int, side: str = sides.CUSTOMER) -> None:
    """Bosh sahifa sotuv uchun, xaridning alohida oynasi bor."""
    shop, m = await require_member(s, user, shop_id)
    perms, buy = ROLE_PERMS[Role(m.role)], side == sides.SUPPLIER
    text = f"📥 <b>Харид бўлими</b>\n{esc(shop.name)}" if buy else f"🏪 <b>{esc(shop.name)}</b>\n{ROLE_NAMES[Role(m.role)]}"
    if Perm.reports in perms:
        book = None if buy else await P.book(s, shop.id)
        for title, code in (("Бугун", "day"), ("Бу ой", "month")):
            t = await R.turnover(s, shop.id, *R.period(code))
            text += f"\n\n📅 <b>{title}</b>\n" + (
                f"Харид: <b>{fmt_money(t[Kind.purchase])}</b>\nПул бердим: <b>{fmt_money(t[Kind.pay_out])}</b>" if buy else
                f"Сотув: <b>{fmt_money(t[Kind.sale])}</b>\nПул олдим: <b>{fmt_money(t[Kind.pay_in])}</b>")
            if book:
                got = await paid.summary(s, shop.id, *R.period(code), book)
                if got.spent:
                    text += f"\nХаражат: <b>{fmt_money(got.spent_total)}</b>"
                text += f"\n{'Соф фойда' if got.net >= 0 else 'Зарар'}: <b>{fmt_money(abs(got.net))}</b>"
                if got.gain_debt > 0:
                    text += f"\n⏳ Фойданинг қарздаги қисми: <b>{fmt_money(got.gain_debt)}</b>"
                if got.known.unknown:
                    text += f"\n⚠️ Таннархи номаълум сотув: {fmt_money(got.known.unknown)}"
        rows = sides.owing(await ledger.shop_balances(s, shop.id), await sides.sides(s, shop.id), side)
        for title, sign in (("🟢 Менга қарздор", 1), ("🔴 Мен қарздорман", -1))[::-1 if buy else 1]:
            total = sum(b * sign for _, b in rows if b * sign > 0)
            if total or (sign < 0) == buy:
                text += f"\n\n{title}:\n<b>{fmt_som(total)}</b>"
        top = sorted(rows, key=lambda x: -abs(x[1]))[:5]
        if top:
            text += "\n\n👥 <b>Энг катта қарзлар</b>\n\n" + "\n\n".join(
                f"{mark(b)} {esc(p.name)}\n<b>{fmt_money(abs(b))}</b>" for p, b in top)
    if in_grace(shop):
        text += f"\n\n⚠️ Обуна {shop.paid_until:%d.%m.%Y} да тугаган. Тез орада ёзиш ёпилади."
    elif not can_write(shop):
        text += "\n\n⛔️ Янги ёзув киритиш ёпилган. Эски маълумотлар кўринади."
    if can_write(shop):
        text += "\n\n✍️ Тез ёзиш учун шу ерга ёзинг: <b>Гўшт 2 кг 145000</b>"
    write = can_write(shop)
    if buy:
        rows = [*([[btn(TITLES[k], "go", shop.id, arg=k)] for k in ACTIONS[side]] if write else []),
                [btn(f"{PEOPLE[side]} ва қарзлар", "pl", shop.id, arg=side)],
                [btn("🧾 Харид ёзувлари", "all", shop.id, arg=side)],
                [btn("📈 Харид ҳисоботи", "rep", shop.id, 2, "month")] if Perm.reports in perms else [],
                [btn("🧺 Партиялар", "lots", shop.id)] if Perm.reports in perms else [],
                [btn("🏠 Бош саҳифа", "sh", shop.id)]]
    else:
        rows = [[btn("📤 Сотув", "go", shop.id, arg="sale")] if write else [],
                [btn("📥 Харид", "buy", shop.id)],
                [btn("💵 Пул", "go", shop.id, arg="pay")] if write else [],
                [btn("↩️ Қайтариш", "go", shop.id, arg="ret")] if write else [],
                [btn("👥 Мижозлар ва қарзлар", "pl", shop.id, arg=side)],
                [btn("☰ Яна", "more", shop.id)]]
    await show(event, text, kb(*rows))


async def more(event, s, user, shop_id: int) -> None:
    """Bosh sahifaga sig'magan, kamroq ishlatiladigan bo'limlar."""
    shop, m = await require_member(s, user, shop_id)
    perms = ROLE_PERMS[Role(m.role)]
    see, manage = Perm.reports in perms, Perm.manage in perms
    await show(event, f"☰ <b>Яна</b>\n{esc(shop.name)}", kb(
        [btn("🧾 Сотув ёзувлари", "all", shop.id, arg=sides.CUSTOMER)],
        *([[btn("📈 Сотув ҳисоботи", "rep", shop.id, 1, "month")], [btn("💹 Соф фойда", "prof", shop.id, arg="month")],
           [btn("💸 Харажатлар", "exp", shop.id)], [btn("🧺 Партиялар", "lots", shop.id)],
           [btn("📦 Товарлар: қолдиқ ва таннарх", "stock", shop.id)]] if see else []),
        *([[btn("🔑 Админлар", "ml", shop.id)], [btn("⚙️ Созламалар", "set", shop.id)]] if manage else []),
        [btn("🔄 Бошқа дўкон", "home")] if len(await memberships(s, user)) + len(await partnerships(s, user)) > 1 else [],
        [btn("🏠 Бош саҳифа", "sh", shop.id)]))


async def partner_list(event, s, user, shop_id: int, page: int = 0, only: str = "", find: str = "") -> None:
    """`only`: bo'lim (c yoki s), oxirida d bo'lsa faqat qarzi borlar."""
    shop, m = await require_member(s, user, shop_id)
    side = only[:1] if only[:1] in ACTIONS else ""
    debt = only in ("debt", f"{side}d")
    where = await sides.sides(s, shop.id)
    rows = sides.members(await ledger.shop_balances(s, shop.id), where, side)
    if debt:
        rows = sorted(sides.owing(rows, where, side), key=lambda x: -abs(x[1]))
    if find:
        rows = [x for x in rows if find.casefold() in x[0].name.casefold()]
    buttons, lines = [], []
    for p, b in rows[page * PAGE:(page + 1) * PAGE]:
        buttons.append([btn(f"{mark(b)} {p.name}", "p", shop.id, p.id)])
        lines.append(f"{mark(b)} {esc(p.name)}\n<b>{fmt_som(abs(b))}</b>")
    nav = [btn(t, "pl", shop.id, n, only) for t, n, ok in (
        ("◀️", page - 1, page > 0), ("▶️", page + 1, (page + 1) * PAGE < len(rows))) if ok]
    body = "\n\n".join(lines) or ("Топилмади." if find or debt else "Ҳали ҳеч ким йўқ.")
    title, name = PEOPLE[side].split(" ", 1)
    await show(event, f"{title} <b>{name}</b> ({len(rows)})\n🟢 у қарздор, 🔴 мен қарздорман\n"
                      f"Қидириш учун исмини ёзинг.\n\n{body}", kb(
        *buttons, nav,
        [btn("📋 Ҳаммаси", "pl", shop.id, arg=side)] if debt or find
        else [btn("💰 Фақат қарзи борлар", "pl", shop.id, arg=f"{side}d" if side else "debt")],
        [btn(NEW[side], "pnew", shop.id, arg=side)] if Perm.catalog in ROLE_PERMS[Role(m.role)] else [],
        [home_btn(shop.id, side)],
    ))


async def partner_card(event, s, user, shop_id: int, partner_id: int) -> None:
    shop, m = await require_member(s, user, shop_id)
    p = await shop_partner(s, shop.id, partner_id)
    b = await ledger.balance(s, p)
    invite = []
    if not p.phone:
        status = "📱 Рақами ёзилмаган"
    elif await registered(s, p.phone):
        status = f"📱 {p.phone}, ботга кирган ✅"
    else:
        me = await event.bot.me()
        status = f"📱 {p.phone}, ҳали ботга кирмаган"
        invite = [share("📨 Ҳамкорга ҳавола юбориш", me.username, "p", f"{shop.name}: ҳисобингизни шу ботда кўринг")]
    side = await sides.side_of(s, p)
    section = "" if side == sides.BOTH else side
    todo = ACTIONS.get(section) or ("sale", "purchase", "pay", "ret", "sret")
    text = f"👤 <b>{esc(p.name)}</b>\n🏷 {sides.NAMES[side]}\n{status}\n\n{amount(ledger.balance_for_shop(b))}"
    if b:
        text += f"\n<i>{words(b)}</i>"
    docs, _ = await D.listing(s, p, 0, LIST)
    if docs:
        text += "\n\n🧾 <b>Охирги ёзувлар</b>" + list_text(docs, D.SHOP_NAMES)
    await show(event, text, kb(
        *([[btn(CARD.get(k) or TITLES[k], "dnew", shop.id, p.id, k)] for k in todo] if can_write(shop) else []),
        invite,
        [btn("🧾 Ҳамма ёзувлар", "dl", shop.id, p.id)],
        [btn("📊 Далолатнома: PDF, Excel", "ak", shop.id, p.id)],
        [btn(ADJUST, "dnew", shop.id, p.id, "adj")] if can_write(shop) and Perm.catalog in ROLE_PERMS[Role(m.role)] else [],
        [btn("✏️ Исми, рақами, тури, эски қарзи", "pinfo", shop.id, p.id)]
        if can_write(shop) and Perm.catalog in ROLE_PERMS[Role(m.role)] else [],
        [btn(PEOPLE[section], "pl", shop.id, arg=section)], [home_btn(shop.id, section)]))


async def member_list(event, s, user, shop_id: int) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.manage)
    lines, rows = [], []
    for m in await members(s, shop.id):
        u = await registered(s, m.phone)
        name = m.name or (u.name if u else "")
        lines.append(f"👤 <b>{esc(name or 'исми ёзилмаган')}</b>\n{ROLE_NAMES[Role(m.role)]}, {m.phone}\n"
                     f"{'✅ ботга кирган' if u else '⏳ ҳали кирмаган'}")
        rows.append([btn(f"👤 {name or m.phone}", "mone", shop.id, m.id)])
    await show(event, "🔑 <b>Админлар</b>\n\n" + "\n\n".join(lines),
               kb(*rows, [btn("➕ Админ қўшиш", "mnew", shop.id)], [btn("⬅️ Орқага", "sh", shop.id)]))


async def member_card(event, s, user, shop_id: int, member_id: int, head: str = "") -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.manage)
    m = await member(s, shop.id, member_id)
    u = await registered(s, m.phone)
    name = m.name or (u.name if u else "")
    rows, hint = [], ""
    if not u:
        me = await event.bot.me()
        rows.append([share("📨 Админга ҳавола юбориш", me.username, "a", invite_text(shop.name, m.name))])
        hint = ("\n\nПастдаги «📨 Админга ҳавола юбориш» тугмасини босиб, ўша одамни танланг. "
                f"У ҳаволани очиб, {m.phone} рақамини тугма билан тасдиқласа, иш панели очилади.")
    rows.append([btn("✏️ Исмини ёзиш" if not m.name else "✏️ Исмини ўзгартириш", "mname", shop.id, m.id)])
    if m.role != Role.main:
        rows.append([btn("❌ Олиб ташлаш", "mdel", shop.id, m.id)])
    await show(event, f"{head}👤 <b>{esc(name or 'исми ёзилмаган')}</b>\n{ROLE_NAMES[Role(m.role)]}, {m.phone}\n"
               f"{'✅ ботга кирган' if u else '⏳ ҳали кирмаган'}{hint}",
               kb(*rows, [btn("🔑 Админлар", "ml", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


phone.STATES |= {Add.m_name.state, Add.p_name.state}  # bu yerda yuborilgan kontakt ro'yxatdan o'tish emas


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "sh"))
    async def open_panel(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await panel(c, s, user, callback_data.shop)

    @r.callback_query(Cb.filter(F.do == "more"))
    async def open_more(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await more(c, s, user, callback_data.shop)

    @r.callback_query(Cb.filter(F.do == "buy"))
    async def open_buy(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await panel(c, s, user, callback_data.shop, sides.SUPPLIER)

    @r.callback_query(Cb.filter(F.do == "pl"))
    async def partners(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.set_state(Add.p_find)
        await state.set_data({"shop": callback_data.shop, "only": callback_data.arg[:1]})
        await partner_list(c, s, user, callback_data.shop, callback_data.id, callback_data.arg)

    @r.message(Add.p_find, F.text)
    async def p_find(m: Message, s, user, state: FSMContext):
        if parse_line(m.text):  # tovar yozilgan: qidiruv emas, tez yozuv
            await offer(m, s, user, state, m.text)
            return
        d = await state.get_data()
        await partner_list(m, s, user, d["shop"], only=d["only"] if d["only"] in ACTIONS else "", find=m.text.strip()[:60])

    @r.callback_query(Cb.filter(F.do == "p"))
    async def partner(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await partner_card(c, s, user, callback_data.shop, callback_data.id)

    # --- hamkor qo'shish: ismi yozilishi bilan saqlanadi ---
    @r.callback_query(Cb.filter(F.do == "pnew"))
    async def p_new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await require_member(s, user, callback_data.shop, Perm.catalog)
        quick = (await state.get_data()).get("quick")
        await state.set_state(Add.p_name)
        arg = callback_data.arg
        side = arg if arg in ACTIONS else SECTION.get(arg, "")
        await state.set_data({"shop": callback_data.shop, "then": arg if arg in TITLES else "", "quick": quick,
                              "phone": None, "side": side})
        title, name = NEW[side].split(" ", 1)
        await show(c, f"{title} <b>{name}</b>\n\nИсмини ёзинг. Масалан: <b>Қассоб Сардор</b>\n\n"
                      "Рақамини ҳам ёзсангиз бўлади: Сардор +998901234567\nЁки 📎 → Контакт орқали юборинг.",
                   kb([btn("❌ Бекор қилиш", "go" if arg in TITLES else "pl", callback_data.shop, arg=arg)]))

    @r.message(Add.p_name, F.text | F.contact)
    async def p_name(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        if m.contact:
            number = norm_phone(m.contact.phone_number)
            name = " ".join(x for x in (m.contact.first_name, m.contact.last_name) if x)
        else:
            name, number = split_phone(m.text)
            number = number or d["phone"]
            if not name:
                await state.update_data(phone=number)
                await show(m, f"📱 {number}\n\nБу телефон рақами. Энди <b>исмини ёзинг</b>.",
                           kb([btn("❌ Бекор қилиш", "go" if d["then"] else "pl", shop.id, arg=d["then"] or d["side"])]))
                return
        name = clean_name(name)
        p = await partner_by_name(s, shop.id, name)
        if p and number and p.phone != number:
            raise InputError("Бу номли ҳамкор бор. Бошқа ном ёзинг")
        new = not p
        if new:
            p = await add_partner(s, user, shop, name, number, 0)
        if d["side"]:
            await sides.join_side(s, user, p, d["side"], new)
        await s.commit()
        if not p.phone:
            # Hamkor saqlandi. Raqam alohida so'raladi: /start bosilsa ham hamkor yo'qolmaydi.
            await state.set_state(Add.p_phone)
            await state.update_data(partner=p.id)
            await phone.ask(m, f"✅ <b>{esc(p.name)}</b> сақланди.\n\n{PARTNER_PHONE}", optional=True, own=False)
            return
        await added(m, s, user, state, d, p.id)

    async def added(event, s, user, state: FSMContext, d: dict, pid: int):
        await state.clear()
        if d["then"]:  # yozuv o'rtasida qo'shilgan hamkor: yozuv davom etadi
            if d["quick"]:
                await state.update_data(quick=d["quick"])
            await begin(event, s, user, state, d["shop"], pid, d["then"])
            return
        await partner_card(event, s, user, d["shop"], pid)

    async def p_phone(event, number, s, user, state: FSMContext):
        d = await state.get_data()
        _, p = await catalog_partner(s, user, d["shop"], d["partner"])
        if number:
            await set_partner_phone(s, user, p, number)
            await s.commit()
        await added(event, s, user, state, d, p.id)

    phone.step(r, Add.p_phone, PARTNER_PHONE, p_phone, optional=True, own=False)

    # --- hamkor ma'lumoti ---
    async def catalog_partner(s, user, shop_id, pid):
        shop, _ = await require_member(s, user, shop_id, Perm.catalog)
        return shop, await shop_partner(s, shop.id, pid)

    @r.callback_query(Cb.filter(F.do == "pinfo"))
    async def info(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, p = await catalog_partner(s, user, callback_data.shop, callback_data.id)
        await show(c, f"👤 <b>{esc(p.name)}</b>\n📱 {p.phone or 'рақами ёзилмаган'}\n"
                      f"🏷 {sides.NAMES[await sides.side_of(s, p)]}\n\n"
                      f"Эски қарз (ботдан олдинги): {amount(ledger.balance_for_shop(p.opening))}", kb(
            [btn("✏️ Исмини ўзгартириш", "pname", shop.id, p.id)],
            [btn("📱 Рақамини ёзиш", "pphone", shop.id, p.id)],
            [btn("🏷 Турини ўзгартириш", "ptype", shop.id, p.id)],
            [btn("💰 Эски қарзини ўзгартириш", "popen", shop.id, p.id)] if p.opening
            else [btn("💰 Эски қарзини ёзиш", "dnew", shop.id, p.id, "adj")],
            [btn("⬅️ Орқага", "p", shop.id, p.id)]))

    @r.callback_query(Cb.filter(F.do == "ptype"))
    async def change_side(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, p = await catalog_partner(s, user, callback_data.shop, callback_data.id)
        if callback_data.arg:
            await sides.set_side(s, user, p, callback_data.arg)
            await s.commit()
            await partner_card(c, s, user, shop.id, p.id)
            return
        now_ = await sides.side_of(s, p)
        await show(c, f"👤 {esc(p.name)}\n\nБу ҳамкор сизга ким?", kb(
            *[[btn(f"{'✅ ' if k == now_ else ''}{t}", "ptype", shop.id, p.id, k)] for k, t in sides.NAMES.items()],
            [btn("⬅️ Орқага", "pinfo", shop.id, p.id)]))

    @r.callback_query(Cb.filter(F.do == "pname"))
    async def rename(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, p = await catalog_partner(s, user, callback_data.shop, callback_data.id)
        await state.set_state(Add.p_rename)
        await state.set_data({"shop": shop.id, "partner": p.id})
        await show(c, f"👤 {esc(p.name)}\n\nЯнги исмини ёзинг:", kb([btn("❌ Бекор қилиш", "pinfo", shop.id, p.id)]))

    @r.message(Add.p_rename, F.text)
    async def renamed(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, p = await catalog_partner(s, user, d["shop"], d["partner"])
        await rename_partner(s, user, p, m.text)
        await state.clear()
        await s.commit()
        await partner_card(m, s, user, shop.id, p.id)

    @r.callback_query(Cb.filter(F.do == "popen"))
    async def opening(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, p = await catalog_partner(s, user, callback_data.shop, callback_data.id)
        await state.set_state(Add.p_side)
        await state.set_data({"shop": shop.id, "partner": p.id})
        await show(c, f"👤 {esc(p.name)}\n\nБотга ёзишни бошлашдан олдин ким кимдан қарз эди?", kb(
            [btn("⚪️ Ҳеч ким, ҳисоб тенг", "pside", arg="0")],
            [btn("🟢 У менга қарз эди", "pside", arg="+")],
            [btn("🔴 Мен унга қарз эдим", "pside", arg="-")],
            [btn("⬅️ Орқага", "pinfo", shop.id, p.id)]))

    async def finish(event, s, user, state: FSMContext, value: int):
        d = await state.get_data()
        shop, p = await catalog_partner(s, user, d["shop"], d["partner"])
        await set_opening(s, user, p, value)
        await state.clear()
        await s.commit()
        await partner_card(event, s, user, shop.id, p.id)

    @r.callback_query(Add.p_side, Cb.filter(F.do == "pside"))
    async def p_side(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        if callback_data.arg == "0":
            await finish(c, s, user, state, 0)
            return
        d = await state.get_data()
        await state.update_data(sign=-1 if callback_data.arg == "-" else 1)
        await state.set_state(Add.p_opening)
        await show(c, "Эски қарз қанча? Суммани ёзинг.\nМасалан: 140000",
                   kb([btn("⬅️ Орқага", "pinfo", d["shop"], d["partner"])]))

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
        await state.set_state(Add.m_name)
        await state.set_data({"shop": callback_data.shop})
        await show(c, "Янги админнинг <b>исмини ёзинг</b>:\nМасалан: Алишер",
                   kb([btn("❌ Бекор қилиш", "ml", callback_data.shop)]))

    @r.message(Add.m_name, F.text | F.contact)
    async def m_name(m: Message, s, user, state: FSMContext):
        if m.contact:
            name, number = m.contact.first_name, norm_phone("+" + m.contact.phone_number.lstrip("+"))
        else:
            name, number = split_phone(m.text)
        if not name:
            raise InputError("Аввал исмини ёзинг, рақамини кейин сўрайман")
        await state.update_data(name=clean_name(name))
        if number:
            await m_phone(m, number, s, user, state)
            return
        await state.set_state(Add.m_phone)
        await phone.ask(m, f"👤 <b>{esc(clean_name(name))}</b>\n\n{MEMBER_PHONE}", own=False)

    async def m_phone(event, number, s, user, state: FSMContext):
        await state.update_data(phone=number)
        await state.set_state(Add.m_role)
        await show(event, "Ролини танланг:", kb(
            [btn(ROLE_NAMES[x], "mrole", arg=x) for x in (Role.admin, Role.cashier)]))

    phone.step(r, Add.m_phone, MEMBER_PHONE, m_phone, own=False)

    @r.callback_query(Add.m_role, Cb.filter(F.do == "mrole"))
    async def m_role(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.manage)
        new = await add_member(s, user, shop, d["phone"], Role(callback_data.arg), d["name"])
        await state.clear()
        await s.commit()
        await member_card(c, s, user, shop.id, new.id, "✅ Админ қўшилди\n\n")

    @r.callback_query(Cb.filter(F.do == "mone"))
    async def m_one(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await member_card(c, s, user, callback_data.shop, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "mname"))
    async def m_rename(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.manage)
        x = await member(s, shop.id, callback_data.id)
        await state.set_state(Add.m_rename)
        await state.set_data({"shop": shop.id, "member": x.id})
        await show(c, f"👤 {esc(x.name or x.phone)}\n\nИсмини ёзинг:",
                   kb([btn("❌ Бекор қилиш", "mone", shop.id, x.id)]))

    @r.message(Add.m_rename, F.text)
    async def m_renamed(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.manage)
        await rename_member(s, user, shop, d["member"], m.text)
        await state.clear()
        await s.commit()
        await member_card(m, s, user, shop.id, d["member"])

    @r.callback_query(Cb.filter(F.do == "mdel"))
    async def m_ask_del(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.manage)
        x = await member(s, shop.id, callback_data.id)
        await show(c, f"👤 <b>{esc(x.name or x.phone)}</b>\n{ROLE_NAMES[Role(x.role)]}, {x.phone}\n\n"
                      "Ростдан ўчирилсинми? У дўконга кира олмай қолади. Ёзган ҳужжатлари сақланади.", kb(
            [btn("❌ Ҳа, ўчирилсин", "mdel2", shop.id, x.id)], [btn("⬅️ Йўқ", "mone", shop.id, x.id)]))

    @r.callback_query(Cb.filter(F.do == "mdel2"))
    async def m_del(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.manage)
        await remove_member(s, user, shop, callback_data.id)
        await s.commit()
        await member_list(c, s, user, shop.id)

    return r
