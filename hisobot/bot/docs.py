"""Kirim, chiqim, to'lov va qaytarish."""
import logging
import re
from collections import Counter
from dataclasses import asdict
from datetime import date
from uuid import uuid4

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from .. import documents as D
from .. import ledger
from ..access import (
    ROLE_PERMS, Denied, Perm, can_cancel, partner_document, require_member, require_partner,
    shop_document, shop_partner,
)
from ..config import local, today
from ..models import Kind, Member, Role
from ..money import InputError, fmt_money, fmt_qty, fmt_som, parse_discount, parse_money, parse_qty
from ..shops import registered
from .ui import PAGE, Cb, amount as money_line, btn, esc, kb, page_row, show

log = logging.getLogger(__name__)


class Draft(StatesGroup):
    edit = State()
    new_name = State()
    new_unit = State()
    qty = State()
    price = State()
    total = State()
    discount = State()
    note = State()
    day = State()
    amount = State()


def items_text(items) -> str:
    return "\n\n".join(
        f"{n}. {esc(i.name)}\n{fmt_qty(i.qty, i.unit)} × {fmt_money(i.price)}\n<b>{fmt_som(i.total)}</b>"
        for n, i in enumerate(items, 1))


def doc_text(doc, shop_name: str, for_partner: bool) -> str:
    names = D.PARTNER_NAMES if for_partner else D.SHOP_NAMES
    out = [f"🏪 {esc(shop_name)}"] if for_partner else [f"👤 {esc(doc.partner.name)}"]
    out.append(f"📄 <b>{doc.number}</b>, {doc.doc_date:%d.%m.%Y}\n<b>{names[Kind(doc.kind)]}</b>")
    if doc.cancelled_at:
        out.append(f"❌ <b>БЕКОР ҚИЛИНГАН</b> ({local(doc.cancelled_at):%d.%m.%Y %H:%M})")
    if doc.lines:
        # Telegram xabari 4096 belgidan oshmasin, qolgani PDF da to'liq bo'ladi.
        out.append(items_text(doc.lines[:20]))
        if len(doc.lines) > 20:
            out.append(f"... яна {len(doc.lines) - 20} та товар")
    if doc.discount:
        out.append(money_line(f"Чегирма: {fmt_som(doc.discount)}"))
    out.append(money_line(f"Жами: {fmt_som(doc.total)}"))
    if doc.note:
        out.append(f"Изоҳ: {esc(doc.note)}")
    out.append(f"Ёзган: {esc(doc.author.name)}")
    return "\n\n".join(out)


def state_of(doc) -> dict:
    """Tahrirdan oldingi va keyingi holatni solishtirish uchun nusxa."""
    return {
        "Сана": f"{doc.doc_date:%d.%m.%Y}", "Чегирма": fmt_som(doc.discount),
        "Жами": fmt_som(doc.total), "Изоҳ": doc.note or "йўқ",
        "lines": [f"{x.name}: {fmt_qty(x.qty, x.unit)} × {fmt_money(x.price)} = {fmt_money(x.total)}"
                  for x in doc.lines]}


def changes(old: dict, new: dict) -> str:
    removed = list((Counter(old["lines"]) - Counter(new["lines"])).elements())
    added = list((Counter(new["lines"]) - Counter(old["lines"])).elements())
    out = [f"➖ {esc(x)}" for x in removed] + [f"➕ {esc(x)}" for x in added]
    if len(out) > 12:
        out = out[:12] + [f"... яна {len(out) - 12} та қатор"]
    out += [f"{k}: {esc(old[k])} → {esc(new[k])}" for k in ("Сана", "Чегирма", "Изоҳ", "Жами")
            if old[k] != new[k]]
    return "\n".join(out)


async def notify(bot, s, shop, doc, actor, event: str, old_effect: int = 0) -> bool:
    """Hamkorga (va boshqa admin yozgan bo'lsa bosh adminga) xabar. Bazaga yozilgandan keyin chaqiriladi."""
    p = doc.partner
    b = await ledger.balance(s, p)
    delivered = False
    client = await registered(s, p.phone)
    main_phone = await s.scalar(select(Member.phone).where(
        Member.shop_id == shop.id, Member.role == Role.main, Member.active))
    boss = await registered(s, main_phone)
    targets = []
    if client:
        if doc.cancelled_at:
            before = b + ledger.SIGN[Kind(doc.kind)] * doc.total
        else:
            before = b - ledger.effect(doc) + old_effect
        targets.append((client, True, f"{event}\n\n{doc_text(doc, shop.name, True)}\n\n"
                        f"Олдин: {money_line(ledger.balance_for_partner(before))}\n\n"
                        f"Энди: {money_line(ledger.balance_for_partner(b))}",
                        kb([btn("📥 PDF", "cdpdf", p.id, doc.id)],
                           [btn("📒 Менинг ҳисобим", "cl", id=p.id)])))
    if boss and boss.id != actor.id and (not client or boss.id != client.id):
        targets.append((boss, False, f"{event}\n\n{doc_text(doc, shop.name, False)}",
                        kb([btn("Очиш", "d", shop.id, doc.id)])))
    for user, is_client, text, markup in targets:
        try:
            await bot.send_message(user.telegram_id, text, reply_markup=markup)
            delivered = delivered or is_client
        except TelegramAPIError:
            log.warning("Xabar yetmadi: user %s", user.id)
    return delivered


async def load(s, user, state: FSMContext):
    d = await state.get_data()
    shop, member = await require_member(s, user, d["shop"], Perm.write)
    partner = await shop_partner(s, shop.id, d["partner"])
    return d, shop, member, partner


def items_of(d) -> list[D.Item]:
    return [D.Item(**i) for i in d["items"]]


async def draft(event, s, user, state: FSMContext) -> None:
    d, _, _, p = await load(s, user, state)
    await state.set_state(Draft.edit)
    editing = d.get("doc")
    kind, items = Kind(d["kind"]), items_of(d)
    out = [f"📝 <b>{'Таҳрирлаш: ' if editing else ''}{D.SHOP_NAMES[kind]}</b>\n👤 {esc(p.name)}, {date.fromisoformat(d['day']):%d.%m.%Y}"]
    if kind in D.PAYMENTS:
        out.append(money_line(f"Сумма: {fmt_som(d['amount'])}"))
    elif items:
        sub, off, total = D.totals(items, d["discount"])
        out.append(items_text(items[-20:]))
        if off:
            out.append(money_line(f"Оралиқ жами: {fmt_som(sub)}") + "\n" + money_line(f"Чегирма: {fmt_som(off)}"))
        out.append(money_line(f"Жами: {fmt_som(total)}"))
    else:
        out.append("Товар қўшинг.")
    if d["note"]:
        out.append(f"Изоҳ: {esc(d['note'])}")
    rows = []
    if kind not in D.PAYMENTS:
        rows.append([btn("➕ Яна товар қўшиш" if items else "➕ Товар қўшиш", "dpick")])
        if items:
            rows.append([btn("➖ Товарни олиб ташлаш", "ddel"), btn("🏷 Чегирма", "dask", arg="discount")])
    elif editing:
        rows.append([btn("💵 Суммани ўзгартириш", "dask", arg="amount")])
    rows.append([btn("🗒 Изоҳ", "dask", arg="note"), btn("📅 Сана", "dask", arg="day")])
    if items or d["amount"]:
        rows.append([btn("✅ Сақлаш", "dsave")])
    rows.append([btn("Ўзгаришсиз чиқиш", "d", d["shop"], editing) if editing
                 else btn("Бекор қилиш", "p", d["shop"], d["partner"])])
    await show(event, "\n\n".join(out), kb(*rows))


async def pick(event, s, user, state: FSMContext, page: int = 0) -> None:
    d, shop, m, partner = await load(s, user, state)
    all_ = await D.products(s, shop.id)
    rows = [[btn(f"{p.name} ({p.unit})", "dprod", id=p.id)] for p in all_[page * PAGE:(page + 1) * PAGE]]
    can_add = Perm.catalog in ROLE_PERMS[Role(m.role)]
    await state.set_state(Draft.new_name)
    if not all_ and not can_add:
        text = "Ҳали товар йўқ. Админ қўшиши керак."
    else:
        text = "Товар <b>номини ёзинг</b>" + (" ёки рўйхатдан танланг." if all_ else ".") + "\nМасалан: Орқа сон лаҳм"
    await show(event, f"<b>{D.SHOP_NAMES[Kind(d['kind'])]}</b>\n👤 {esc(partner.name)}\n\n"
                      f"1️⃣ Қайси товар?\n{text}", kb(
        *rows, page_row("dpick", 0, page, len(all_)), [btn("⬅️ Орқага", "dback")]))


async def ask_qty(event, state: FSMContext, p) -> None:
    await state.update_data(product=p.id)
    await state.set_state(Draft.qty)
    hint = "\nГраммда ҳам бўлади: 750 г" if p.unit == "кг" else ""
    await show(event, f"📦 <b>{esc(p.name)}</b>\n\n2️⃣ Қанча? ({p.unit})\nФақат сонни ёзинг. Масалан: 25,15{hint}", kb([btn("⬅️ Орқага", "dback")]))


async def put(event, s, user, state: FSMContext, *, price=None, total=None) -> None:
    d, shop, _, _ = await load(s, user, state)
    if len(d["items"]) >= D.MAX_LINES:
        raise InputError(f"Бир ҳужжатда {D.MAX_LINES} тагача товар бўлади")
    p = await D.product(s, shop.id, d["product"])
    item = D.Item.by_total(p, d["qty"], total) if total else D.Item.by_price(p, d["qty"], price)
    items = d["items"] + [asdict(item)]
    D.totals([D.Item(**i) for i in items], d["discount"])
    await state.update_data(items=items)
    await draft(event, s, user, state)


async def view(event, s, user, shop_id: int, doc_id: int) -> None:
    shop, m = await require_member(s, user, shop_id)
    doc = await shop_document(s, shop.id, doc_id)
    await show(event, doc_text(doc, shop.name, False), kb(
        [btn("📥 PDF", "dpdf", shop.id, doc.id)],
        [btn("✏️ Таҳрирлаш", "dedit", shop.id, doc.id),
         btn("❌ Бекор қилиш", "dcan", shop.id, doc.id)] if can_cancel(m, user, doc) else [],
        [btn("⬅️ Ҳужжатлар", "dl", shop.id, doc.partner_id)]))


def list_rows(docs, names, do: str, shop: int):
    return [[btn(f"{n}. {x.doc_date:%d.%m}, {fmt_money(x.total)}", do, shop, x.id)]
            for n, x in enumerate(docs, 1)]


def list_text(docs, names) -> str:
    # To'liq nomlar matnda, chunki uzun yozuv tugmaga sig'maydi.
    return "\n\n" + "\n\n".join(
        f"{n}. {'❌ ' if x.cancelled_at else ''}{x.doc_date:%d.%m} {names[Kind(x.kind)]}:\n<b>{fmt_money(x.total)}</b>"
        for n, x in enumerate(docs, 1))


def page_buttons(do: str, shop: int, pid: int, page: int, total: int):
    row = []
    if page > 0:
        row.append(btn("◀️", do, shop, pid, str(page - 1)))
    if (page + 1) * PAGE < total:
        row.append(btn("▶️", do, shop, pid, str(page + 1)))
    return row


def page_of(cb: Cb) -> int:
    return int(cb.arg) if re.fullmatch(r"[0-9]{1,6}", cb.arg) else 0


TITLES = {"purchase": "📥 Кирим: товар олдим", "sale": "📤 Чиқим: товар сотдим",
          "pay": "💵 Пул бердим ёки олдим", "ret": "↩️ Товар қайтариш"}
WHOM = {"purchase": "Кимдан олдингиз?", "sale": "Кимга сотдингиз?", "pay": "Ким билан?", "ret": "Ким билан?"}


async def choose_partner(event, s, user, shop_id: int, what: str, page: int = 0) -> None:
    """Menyudan boshlangan yozuv: avval hamkor tanlanadi yoki shu yerda qo'shiladi."""
    shop, m = await require_member(s, user, shop_id, Perm.write)
    if what not in TITLES:
        raise Denied("Бундай ҳужжат йўқ")
    rows = [p for p, _ in await ledger.shop_balances(s, shop.id)]
    nav = [btn(t, "go", shop.id, n, what) for t, n, ok in (
        ("◀️", page - 1, page > 0), ("▶️", page + 1, (page + 1) * PAGE < len(rows))) if ok]
    can_add = Perm.catalog in ROLE_PERMS[Role(m.role)]
    hint = "" if rows else ("\n\nҲали ҳамкор йўқ. Янгисини қўшинг." if can_add
                            else "\n\nҲали ҳамкор йўқ. Админ қўшиши керак.")
    await show(event, f"<b>{TITLES[what]}</b>\n\n{WHOM[what]}{hint}", kb(
        *[[btn(p.name, "dnew", shop.id, p.id, what)] for p in rows[page * PAGE:(page + 1) * PAGE]], nav,
        [btn("➕ Янги ҳамкор", "pnew", shop.id, arg=what)] if can_add else [],
        [btn("⬅️ Орқага", "sh", shop.id)]))


async def begin(event, s, user, state: FSMContext, shop_id: int, partner_id: int, what: str) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.write)
    p = await shop_partner(s, shop.id, partner_id)
    if what in ("pay", "ret"):
        kinds = D.PAYMENTS if what == "pay" else (Kind.return_in, Kind.return_out)
        await show(event, f"<b>{TITLES[what]}</b>\n👤 {esc(p.name)}", kb(
            *[[btn(D.SHOP_NAMES[k], "dnew", shop.id, p.id, k)] for k in kinds],
            [btn("⬅️ Орқага", "p", shop.id, p.id)]))
        return
    if what not in list(Kind):
        raise Denied("Бундай ҳужжат йўқ")
    kind = Kind(what)
    await state.set_data({
        "shop": shop.id, "partner": p.id, "kind": kind.value, "key": uuid4().hex, "items": [],
        "amount": 0, "discount": "", "note": "", "day": today().isoformat()})
    if kind in D.PAYMENTS:
        await state.set_state(Draft.amount)
        await show(event, f"<b>{D.SHOP_NAMES[kind]}</b>\n👤 {esc(p.name)}\n\nСуммани ёзинг. Масалан: 100000",
                   kb([btn("Бекор қилиш", "p", shop.id, p.id)]))
    else:
        await pick(event, s, user, state)


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "go"))
    async def whom(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await choose_partner(c, s, user, callback_data.shop, callback_data.arg, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "dnew"))
    async def new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await begin(c, s, user, state, callback_data.shop, callback_data.id, callback_data.arg)

    @r.message(Draft.amount, F.text)
    async def amount(m: Message, s, user, state: FSMContext):
        await state.update_data(amount=parse_money(m.text))
        await draft(m, s, user, state)

    in_draft = r.callback_query

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dback"))
    async def back(c: CallbackQuery, s, user, state: FSMContext):
        await draft(c, s, user, state)

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dpick"))
    async def choose(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await pick(c, s, user, state, callback_data.id)

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dprod"))
    async def chosen(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        _, shop, _, _ = await load(s, user, state)
        await ask_qty(c, state, await D.product(s, shop.id, callback_data.id))

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "ddel"))
    async def choose_delete(c: CallbackQuery, state: FSMContext):
        items = (await state.get_data())["items"]
        await show(c, "Қайси товар олиб ташлансин?\n\n" + "\n".join(
            f"{n}. {esc(i['name'][:45])}\n<b>{fmt_money(i['total'])}</b>" for n, i in enumerate(items, 1)), kb(
            *[[btn(f"{n}. {i['name']}", "dpop", arg=f"{n - 1}-{len(items)}")]
              for n, i in enumerate(items, 1)], [btn("⬅️ Орқага", "dback")]))

    @in_draft(StateFilter(Draft), Cb.filter((F.do == "dpop") & F.arg.regexp(r"^[0-9]{1,3}-[0-9]{1,3}$")))
    async def pop(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        # Tugmada qator raqami va jami ro'yxat uzunligi bor: eskirgan tugma boshqa qatorni o'chirmaydi.
        n, size = (int(x) for x in callback_data.arg.split("-"))
        if size != len(d["items"]) or not 0 <= n < size:
            raise InputError("Рўйхат ўзгарган, қайта танланг")
        items = d["items"][:n] + d["items"][n + 1:]
        # Chegirma qolgan summadan katta bo'lib qolsa, olib tashlanadi.
        try:
            D.totals([D.Item(**i) for i in items], d["discount"])
        except InputError:
            await state.update_data(discount="")
        await state.update_data(items=items, **({} if items else {"discount": ""}))
        await draft(c, s, user, state)

    # --- yangi tovar ---
    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dnewp"))
    async def new_product(c: CallbackQuery, s, user, state: FSMContext):
        d = await state.get_data()
        await require_member(s, user, d["shop"], Perm.catalog)
        await state.set_state(Draft.new_name)
        await show(c, "Товар номини ёзинг:", kb([btn("⬅️ Орқага", "dback")]))

    @r.message(Draft.new_name, F.text)
    async def product_name(m: Message, s, user, state: FSMContext):
        d, shop, _, _ = await load(s, user, state)
        name = D.clean_name(m.text, 60)
        # Ro'yxatda bor nom yozilsa, o'sha tovar olinadi.
        for p in await D.products(s, shop.id):
            if p.name.casefold() == name.casefold():
                await ask_qty(m, state, p)
                return
        await require_member(s, user, d["shop"], Perm.catalog)
        await state.update_data(new_name=name)
        await state.set_state(Draft.new_unit)
        await show(m, f"🆕 Янги товар: <b>{esc(name)}</b>\n\nНимада ўлчанади?",
                   kb([btn(u, "dunit", arg=u) for u in D.UNITS], [btn("⬅️ Орқага", "dpick")]))

    @in_draft(Draft.new_unit, Cb.filter(F.do == "dunit"))
    async def product_unit(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        p = await D.add_product(s, user, shop, d["new_name"], callback_data.arg)
        await s.commit()
        await ask_qty(c, state, p)

    # --- miqdor va narx ---
    @r.message(Draft.qty, F.text)
    async def qty(m: Message, s, user, state: FSMContext):
        d, shop, _, partner = await load(s, user, state)
        p = await D.product(s, shop.id, d["product"])
        q = parse_qty(m.text, p.unit)
        await state.update_data(qty=q)
        await state.set_state(Draft.price)
        last = await D.last_price(s, partner, p.id, Kind(d["kind"]))
        await show(
            m, f"📦 <b>{esc(p.name)}</b>, {fmt_qty(q, p.unit)}\n\n3️⃣ 1 {p.unit} нархи қанча?\nМасалан: 145000", kb(
                [btn(f"Охирги нарх: {fmt_som(last)}", "dlast", arg=str(last))] if last else [],
                [btn("Жами суммани ёзаман", "dtotal")], [btn("⬅️ Орқага", "dback")]))

    @r.message(Draft.price, F.text)
    async def price(m: Message, s, user, state: FSMContext):
        await put(m, s, user, state, price=parse_money(m.text))

    @in_draft(Draft.price, Cb.filter(F.do == "dlast"))
    async def use_last(c: CallbackQuery, s, user, state: FSMContext):
        d, _, _, partner = await load(s, user, state)
        last = await D.last_price(s, partner, d["product"], Kind(d["kind"]))
        if not last:
            raise InputError("Охирги нарх топилмади, нархни ёзинг")
        await put(c, s, user, state, price=last)

    @in_draft(Draft.price, Cb.filter(F.do == "dtotal"))
    async def total_mode(c: CallbackQuery, state: FSMContext):
        await state.set_state(Draft.total)
        await show(c, "Шу товарнинг жами суммасини ёзинг:", kb([btn("⬅️ Орқага", "dback")]))

    @r.message(Draft.total, F.text)
    async def total(m: Message, s, user, state: FSMContext):
        await put(m, s, user, state, total=parse_money(m.text))

    # --- chegirma, izoh, sana ---
    asks = {"amount": "Янги суммани ёзинг:", "discount": "Чегирмани ёзинг: сумма ёки фоиз (5%). Олиб ташлаш учун 0:",
            "note": "Изоҳни ёзинг. Олиб ташлаш учун «-»:", "day": "Санани ёзинг. Масалан: 03.12.2026"}

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dask"))
    async def ask(c: CallbackQuery, callback_data: Cb, state: FSMContext):
        if callback_data.arg not in asks:
            raise Denied("Бундай амал йўқ")
        await state.set_state(getattr(Draft, callback_data.arg))
        await show(c, asks[callback_data.arg], kb([btn("⬅️ Орқага", "dback")]))

    @r.message(Draft.discount, F.text)
    async def discount(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        value = parse_discount(m.text, sum(i["total"] for i in d["items"]))
        await state.update_data(discount=m.text.strip() if value else "")
        await draft(m, s, user, state)

    @r.message(Draft.note, F.text)
    async def note(m: Message, s, user, state: FSMContext):
        text = m.text.strip()
        if len(text) > 300:
            raise InputError("Изоҳ 300 белгидан ошмасин")
        await state.update_data(note="" if text == "-" else text)
        await draft(m, s, user, state)

    @r.message(Draft.day, F.text)
    async def day(m: Message, s, user, state: FSMContext):
        await state.update_data(day=D.parse_date(m.text).isoformat())
        await draft(m, s, user, state)

    @in_draft(Draft.edit, Cb.filter(F.do == "dsave"))
    async def save(c: CallbackQuery, s, user, state: FSMContext):
        d, shop, member, p = await load(s, user, state)
        if d.get("doc"):
            doc = await shop_document(s, shop.id, d["doc"])
            effect_old, old = ledger.effect(doc), state_of(doc)
            await D.update(
                s, user, member, shop, doc, d["seen"], items_of(d), d["amount"], d["discount"],
                d["note"] or None, date.fromisoformat(d["day"]))
            await s.commit()
            await state.clear()
            diff = changes(old, state_of(doc))
            if diff:  # hech narsa o'zgarmagan bo'lsa, hamkor bezovta qilinmaydi
                await notify(c.bot, s, shop, doc, user,
                             f"✏️ <b>Ҳужжат таҳрирланди</b>\n\n<b>Нима ўзгарди:</b>\n{diff}", effect_old)
            await view(c, s, user, shop.id, doc.id)
            return
        doc, created = await D.create(
            s, user, shop, p, Kind(d["kind"]), d["key"], items_of(d), d["amount"],
            d["discount"], d["note"] or None, date.fromisoformat(d["day"]))
        await s.commit()
        await state.clear()
        b = await ledger.balance(s, p)
        sent = created and await notify(c.bot, s, shop, doc, user, "🔔 Янги ҳужжат")
        tail = "\n\n📨 Ҳамкорга хабар юборилди" if sent else ""
        await show(c, f"✅ Сақланди\n\n{doc_text(doc, shop.name, False)}\n\n"
                   f"{money_line(ledger.balance_for_shop(b))}{tail}",
                   kb([btn("🏠 Бош саҳифа", "sh", shop.id)], [btn("👤 Ҳамкор ҳисоби", "p", shop.id, p.id)]))

    # --- ko'rish va bekor qilish ---
    @r.callback_query(Cb.filter(F.do == "dl"))
    async def docs(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop)
        p = await shop_partner(s, shop.id, callback_data.id)
        page = page_of(callback_data)
        rows, total_ = await D.listing(s, p, page, PAGE)
        await show(c, f"📄 <b>{esc(p.name)}</b>: ҳужжатлар ({total_})" + list_text(rows, D.SHOP_NAMES), kb(
            *list_rows(rows, D.SHOP_NAMES, "d", shop.id), page_buttons("dl", shop.id, p.id, page, total_),
            [btn("⬅️ Орқага", "p", shop.id, p.id)]))

    @r.callback_query(Cb.filter(F.do == "d"))
    async def one(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await view(c, s, user, callback_data.shop, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "dedit"))
    async def edit(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, m = await require_member(s, user, callback_data.shop, Perm.write)
        doc = await shop_document(s, shop.id, callback_data.id)
        if not can_cancel(m, user, doc):
            raise Denied("Бу ҳужжатни таҳрирлай олмайсиз")
        await state.set_data({
            "shop": shop.id, "partner": doc.partner_id, "kind": Kind(doc.kind).value, "doc": doc.id,
            "seen": D.fingerprint(doc), "day": doc.doc_date.isoformat(), "note": doc.note or "",
            "amount": doc.total if Kind(doc.kind) in D.PAYMENTS else 0,
            "discount": fmt_money(doc.discount) if doc.discount else "",
            "items": [asdict(D.Item(x.product_id, x.name, x.unit, x.qty, x.price, x.total))
                      for x in doc.lines]})
        await draft(c, s, user, state)

    @r.callback_query(Cb.filter(F.do == "dcan"))
    async def confirm(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.write)
        doc = await shop_document(s, shop.id, callback_data.id)
        await show(c, f"{doc.number} бекор қилинсинми?\n\n<b>{fmt_som(doc.total)}</b>\n\nҲужжат тарихда қолади.", kb(
            [btn("Ҳа, бекор қилинсин", "dcan2", shop.id, doc.id)], [btn("Йўқ", "d", shop.id, doc.id)]))

    @r.callback_query(Cb.filter(F.do == "dcan2"))
    async def cancel(c: CallbackQuery, callback_data: Cb, s, user):
        shop, m = await require_member(s, user, callback_data.shop, Perm.write)
        doc = await shop_document(s, shop.id, callback_data.id)
        await D.cancel(s, user, m, doc)
        await s.commit()
        await notify(c.bot, s, shop, doc, user, "❌ Ҳужжат бекор қилинди")
        await view(c, s, user, shop.id, doc.id)

    # --- hamkor tomoni: faqat ko'rish ---
    @r.callback_query(Cb.filter(F.do == "cdl"))
    async def client_docs(c: CallbackQuery, callback_data: Cb, s, user):
        shop, p = await require_partner(s, user, callback_data.id)
        page = page_of(callback_data)
        rows, total_ = await D.listing(s, p, page, PAGE)
        # shop o'rnida hamkor id si: hujjat aynan shu hisobdan tekshiriladi.
        await show(c, f"📄 <b>{esc(shop.name)}</b>: ҳужжатлар ({total_})" + list_text(rows, D.PARTNER_NAMES), kb(
            *list_rows(rows, D.PARTNER_NAMES, "cd", p.id), page_buttons("cdl", 0, p.id, page, total_),
            [btn("⬅️ Орқага", "cl", id=p.id)]))

    @r.callback_query(Cb.filter(F.do == "cd"))
    async def client_doc(c: CallbackQuery, callback_data: Cb, s, user):
        shop, p = await require_partner(s, user, callback_data.shop)
        doc = await partner_document(s, p, callback_data.id)
        await show(c, doc_text(doc, shop.name, True), kb(
            [btn("📥 PDF", "cdpdf", p.id, doc.id), btn("❓ Савол", "ask", p.id, doc.id)], [btn("⬅️ Ҳужжатлар", "cdl", id=p.id)]))

    return r
