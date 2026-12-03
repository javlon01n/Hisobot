"""Kirim, chiqim, to'lov va qaytarish."""
import logging
import re
from collections import Counter
from dataclasses import asdict
from datetime import date, timedelta
from uuid import uuid4

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from .. import documents as D
from .. import ledger, returns, sides
from .. import profit as P
from ..access import (
    ROLE_PERMS, Denied, Perm, can_cancel, can_write, memberships, partner_document, require_member, require_partner,
    shop_document, shop_partner,
)
from ..config import local, today
from ..models import Document, Kind, Member, Role
from ..money import InputError, fmt_money, fmt_qty, fmt_som, parse_discount, parse_money, parse_qty
from ..paid import shares
from ..parse import parse_amount_note, parse_line, qty_for, unit_for_new
from ..shops import WALK_IN, registered, walk_in
from . import cal
from .ui import PAGE, Cb, amount as money_line, btn, esc, kb, page_row, share, show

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
    ret_find = State()
    ret_qty = State()
    old_price = State()


class Quick(StatesGroup):
    text = State()  # menyudan tashqarida yozilgan "Гўшт 2 кг 145000"


class Paid(StatesGroup):
    amount = State()
    who = State()  # qarzga olgan oddiy xaridorning ismi


METHODS = ("Нақд", "Карта", "Ҳисоб рақам")
METHOD_LABELS = ("💵 Нақд", "💳 Карта", "🏦 Ҳисоб рақам")
LIST = 5  # ro'yxatda bir betdagi hujjatlar
EXAMPLE = "Масалан: <b>Гўшт 2 кг 145000</b>"


def items_text(items) -> str:
    return "\n\n".join(
        f"{n}. {esc(i.name)}\n{fmt_qty(i.qty, i.unit)} × {fmt_money(i.price)}\n<b>{fmt_som(i.total)}</b>"
        for n, i in enumerate(items, 1))


def doc_text(doc, shop_name: str, for_partner: bool) -> str:
    names = D.PARTNER_NAMES if for_partner else D.SHOP_NAMES
    out = [f"🏪 {esc(shop_name)}"] if for_partner else [f"👤 {esc(doc.partner.name)}"]
    out.append(f"🧾 <b>{doc.number}</b>, {D.stamp(doc)}\n<b>{names[Kind(doc.kind)]}</b>")
    if doc.cancelled_at:
        out.append(f"❌ <b>БЕКОР ҚИЛИНГАН</b> ({local(doc.cancelled_at):%d.%m.%Y %H:%M})")
    if doc.edited_at:
        out.append(f"✏️ Таҳрирланган: {local(doc.edited_at):%d.%m.%Y %H:%M}")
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
    if Kind(d["kind"]) in D.ADJUST:
        await require_member(s, user, shop.id, Perm.catalog)
    partner = await shop_partner(s, shop.id, d["partner"])
    return d, shop, member, partner


def items_of(d) -> list[D.Item]:
    return [D.Item(**i) for i in d["items"]]


def lot_label(b, x, opts) -> str:
    from .profit import came

    age = "" if len(opts) < 2 else " (эски)" if x is opts[0] else " (янги)" if x is opts[-1] else ""
    return f"{b.products[x.product_id].name} · {came(x)[:5] + came(x)[10:]}{age}"


async def ask_lot(event, s, state: FSMContext, d: dict, m) -> bool:
    """Bir nechta ochiq partiya bo'lsa, sotilgan tovar qaysi biridan ekanini so'raydi. Bitta bo'lsa o'zi yoziladi."""
    if Kind(d["kind"]) != Kind.sale or all(i["lot"] for i in d["items"]):
        return False
    b, force = await P.book(s, d["shop"]), d.get("relot")
    for n, i in enumerate(d["items"]):
        opts = b.options(i["product_id"], bool(force))[-8:]
        if i["lot"] or len(opts) < (1 if force else 2):
            continue
        await state.set_state(Draft.edit)
        price = ""
        if Perm.reports in ROLE_PERMS[Role(m.role)]:  # kassir olingan narxni ko'rmaydi
            old = b.old_cost.get(i["product_id"])
            price = f": {fmt_money(old)} дан олганман" if old else ": қанчага олганимни ёзаман"
        await show(event, f"🧺 <b>{esc(i['name'])}</b>, {fmt_qty(i['qty'], i['unit'])}\n\nҚайси партиядан сотилди?", kb(
            *[[btn(lot_label(b, x, opts), "dlot", arg=f"{n}-{x.doc_id}-{x.product_id}")] for x in opts],
            [btn(f"💵 Бу партиялардан эмас{price}", "dlot", arg=f"{n}-0-0")]))
        return True
    if force:
        await state.update_data(relot=False)
    return False


async def lot_lines(s, d: dict) -> tuple[str, bool]:
    """Tanlangan partiyalar matni va tanlasa bo'ladimi."""
    if Kind(d["kind"]) != Kind.sale or not d["items"]:
        return "", False
    b = await P.book(s, d["shop"])
    out = []
    for i in d["items"]:
        if i["lot"] == "0-0":
            out.append(f"💵 {esc(i['name'])}: партиядан эмас")
        for x in b.lots:
            if f"{x.doc_id}-{x.product_id}" == i["lot"]:
                out.append(f"🧺 {esc(i['name'])}: {esc(lot_label(b, x, []))}")
    return "\n".join(out), any(b.options(i["product_id"], True) for i in d["items"])


async def draft(event, s, user, state: FSMContext) -> None:
    d, _, m, p = await load(s, user, state)
    if not d.get("doc") and Kind(d["kind"]) not in D.MONEY and not d["items"]:
        await pick(event, s, user, state)  # bo'sh ro'yxatda qoladigan joy yo'q: tovar so'raladi
        return
    if await ask_lot(event, s, state, d, m):
        return
    await state.set_state(Draft.note if Kind(d["kind"]) in D.FIXES and not d["note"] else Draft.edit)
    editing = d.get("doc")
    kind, items = Kind(d["kind"]), items_of(d)
    out = [f"📝 <b>{'Таҳрирлаш: ' if editing else ''}{D.SHOP_NAMES[kind]}</b>\n👤 {esc(p.name)}, {date.fromisoformat(d['day']):%d.%m.%Y}"]
    if kind in D.MONEY:
        out.append(money_line(f"Сумма: {fmt_som(d['amount'])}"))
        total = d["amount"]
    elif items:
        sub, off, total = D.totals(items, d["discount"])
        out.append(items_text(items[-20:]))
        if off:
            out.append(money_line(f"Оралиқ жами: {fmt_som(sub)}") + "\n" + money_line(f"Чегирма: {fmt_som(off)}"))
        out.append(money_line(f"Жами: {fmt_som(total)}"))
    else:
        out.append("Товар қўшинг.")
        total = 0
    if d["note"]:
        out.append(f"Изоҳ: {esc(d['note'])}")
    if total:
        before = await ledger.balance(s, p)
        if editing:
            before -= ledger.effect(await shop_document(s, d["shop"], editing))
        after = before + ledger.SIGN[kind] * total
        out.append(f"Олдин: {money_line(ledger.balance_for_shop(before))}\n"
                   f"Сақлангач: {money_line(ledger.balance_for_shop(after))}")
    if kind not in D.MONEY:
        out.append("Яна товар қайтган бўлса, «➕ Яна товар қўшиш»ни босинг." if in_return(d)
                   else f"Яна товар бўлса, шу ерга ёзинг. {EXAMPLE}")
    lots, can_pick = await lot_lines(s, d)
    if lots:
        out.append(lots)
    rows = []
    reason = kind in D.FIXES and not d["note"]
    if reason:
        out.append("Тузатиш сабабини ёзинг. Сабабсиз сақланмайди.")
    if total and not reason:
        rows.append([btn("💾 Сақлаш", "dsave")])
    if kind not in D.MONEY:
        rows.append([btn("➕ Яна товар қўшиш" if items else "➕ Товар қўшиш", "dpick")])
        if items and kind == Kind.purchase and items[-1].qty != 1000 and items[-1].total != items[-1].price:
            rows.append([btn(f"🔁 {fmt_money(items[-1].price)} ҳаммасининг нархи", "dtot", arg=str(len(items)))])
        if items:
            if can_pick:
                rows.append([btn("🧺 Партияни танлаш", "dlots")])
            rows.append([btn("➖ Товарни олиб ташлаш", "ddel")] + (
                [] if in_return(d) else [btn("🏷 Чегирма", "dask", arg="discount")]))
    else:
        if kind in D.PAYMENTS:
            rows += [[btn(("✅ " if d["note"] == x else "") + y, "dmeth", arg=str(n))]
                     for n, (x, y) in enumerate(zip(METHODS, METHOD_LABELS))]
        rows.append([btn("✏️ Суммани ўзгартириш", "dask", arg="amount")])
    rows.append([btn("🗒 Сабаби" if kind in D.FIXES else "🗒 Изоҳ", "dask", arg="note"), btn("📅 Сана", "dask", arg="day")])
    rows.append([btn("Ўзгаришсиз чиқиш", "d", d["shop"], editing) if editing
                 else btn("❌ Сақламасдан чиқиш", "sh", d["shop"])])
    await show(event, "\n\n".join(out), kb(*rows))


def in_return(d: dict) -> bool:
    """Qaytarishda tovar avvalgi savdodan tanlanadi, narxi ham o'shaniki."""
    return Kind(d["kind"]) in returns.ORIGIN and not d.get("free")


async def return_sources(s, d: dict, partner):
    """Qaytarsa bo'ladiganlar, shu yozuvga qo'shib bo'linganlari ayrilgan holda."""
    out = []
    for x in await returns.sources(s, partner, Kind(d["kind"]), d.get("doc") or 0):
        x.left -= sum(i["qty"] for i in d["items"] if (i["src"], i["product_id"]) == (x.doc_id, x.product_id))
        if x.left > 0:
            out.append(x)
    return out


async def pick_return(event, s, user, state: FSMContext, page: int = 0, find: str = "") -> None:
    d, shop, m, partner = await load(s, user, state)
    rows = [x for x in await return_sources(s, d, partner) if find.casefold() in x.name.casefold()]
    await state.set_state(Draft.ret_find)
    part = rows[page * LIST:(page + 1) * LIST]
    mine = Kind(d["kind"]) == Kind.return_in
    body = "\n\n".join(
        f"▫️ <b>{esc(x.name)}</b>\n{x.number} · {x.day:%d.%m.%Y}\n{fmt_qty(x.qty, x.unit)} × "
        f"{fmt_money(D.price_from_total(x.total, x.qty))}" + (f"\nҚайтарса бўлади: {fmt_qty(x.left, x.unit)}" if x.left < x.qty else "")
        for x in part)
    if rows:
        head = "Қайси товар қайтди? Босинг ёки номини ёзинг."
    elif find:
        head = f"«{esc(find)}» топилмади."
    else:
        head = "Бу ҳамкорга сотилган товар топилмади." if mine else "Бу ҳамкордан олинган товар топилмади."
    await show(event, f"<b>{D.SHOP_NAMES[Kind(d['kind'])]}</b>\n👤 {esc(partner.name)}\n\n{head}\n\n{body}".strip(), kb(
        *[[btn(f"{x.number} · {x.name}", "dret", shop.id, x.doc_id,
               str(x.product_id))] for x in part],
        page_row("dpick", 0, page, len(rows), LIST),
        [btn("📋 Ҳаммаси", "dpick")] if find else [],
        [btn("✏️ Ботга ёзилмаган савдодан", "dfree")],
        [btn("⬅️ Орқага", "dback")] if d["items"] or d.get("doc")
        else [btn("❌ Сақламасдан чиқиш", "sh", shop.id)]))


async def pick(event, s, user, state: FSMContext, page: int = 0) -> None:
    d, shop, m, partner = await load(s, user, state)
    if in_return(d):
        await pick_return(event, s, user, state, page)
        return
    kind = Kind(d["kind"])
    all_ = await D.products_for(s, shop.id, kind)
    example = "1 бош мол 15000000" if kind == Kind.purchase else "Гўшт 2 кг 145000"
    rows = [[btn(f"{p.name} ({p.unit})", "dprod", id=p.id)] for p in all_[page * PAGE:(page + 1) * PAGE]]
    can_add = Perm.catalog in ROLE_PERMS[Role(m.role)]
    await state.set_state(Draft.new_name)
    if not all_ and not can_add:
        text = "Ҳали товар йўқ. Админ қўшиши керак."
    else:
        text = ("Номи, миқдори ва 1 бирлик нархини <b>бирга ёзинг</b>:\n"
                f"<b>{example}</b>\n\n"
                "Бир нечта товарни ҳар бирини янги қаторга ёзинг.\n"
                + ("Фақат номини ёзсангиз ёки рўйхатдан танлассангиз, бот қолганини сўрайди.".replace("танлассангиз", "танласангиз")
                   if all_ else "Фақат номини ёзсангиз, бот қолганини сўрайди."))
    await show(event, f"<b>{D.SHOP_NAMES[Kind(d['kind'])]}</b>\n👤 {esc(partner.name)}\n\n"
                      f"Қайси товар?\n{text}", kb(
        *rows, page_row("dpick", 0, page, len(all_)),
        [btn("⬅️ Орқага", "dback")] if d["items"] or d.get("doc")
        else [btn("❌ Сақламасдан чиқиш", "sh", shop.id)]))


async def ask_qty(event, state: FSMContext, p) -> None:
    await state.update_data(product=p.id)
    await state.set_state(Draft.qty)
    hint = "\nГраммда ҳам бўлади: 750 г" if p.unit == "кг" else ""
    await show(event, f"📦 <b>{esc(p.name)}</b>\n\nҚанча? ({p.unit})\nФақат сонни ёзинг. Масалан: 25,15{hint}", kb([btn("⬅️ Орқага", "dback")]))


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


class NeedUnit(Exception):
    """Yangi tovarning o'lchovi yozilmagan, so'rash kerak."""


async def enter(event, s, user, state: FSMContext, text: str) -> bool:
    """Yozilgan matnni qo'shadi. Yangi xarid tovarining o'lchovi noma'lum bo'lsa, tugma bilan so'raydi."""
    try:
        if not await add_text(s, user, state, text):
            return False
    except NeedUnit as e:
        await state.update_data(pending=text[:2000], new_name=str(e))
        await state.set_state(Draft.new_unit)
        await show(event, f"🆕 <b>{esc(str(e))}</b>\n\nНимада ўлчанади? Бутун мол, қўй бўлса «бош» ни танланг.",
                   kb(*[[btn(u, "dunit", arg=u)] for u in D.UNITS], [btn("⬅️ Орқага", "dback")]))
        return True
    await state.update_data(pending="", units={})
    await draft(event, s, user, state)
    return True


async def add_text(s, user, state: FSMContext, text: str) -> bool:
    """«Гўшт 2 кг 145000» qatorlarini yozuvga qo'shadi. Tushunarsiz bo'lsa False, hech narsa qo'shilmaydi."""
    lines = [x for x in text.splitlines() if x.strip()]
    entries = [parse_line(x) for x in lines]
    if not any(entries):
        return False
    for line, e in zip(lines, entries):
        if not e:
            raise InputError(f"Бу қаторни тушунмадим: {line[:60]}\nШундай ёзинг: Гўшт 2 кг 145000")
    d, shop, _, _ = await load(s, user, state)
    if in_return(d):
        raise InputError("Қайтаришда товарни рўйхатдан танланг: нархи савдодагидек бўлади")
    items = list(d["items"])
    if len(items) + len(entries) > D.MAX_LINES:
        raise InputError(f"Бир ҳужжатда {D.MAX_LINES} тагача товар бўлади")
    known = {p.name.casefold(): p for p in await D.products(s, shop.id)}
    units = d.get("units") or {}
    for e in entries:
        key = D.clean_name(e.name, 60).casefold()
        if Kind(d["kind"]) == Kind.purchase and not e.unit and not e.counted and key not in known and key not in units:
            await require_member(s, user, shop.id, Perm.catalog)
            raise NeedUnit(D.clean_name(e.name, 60))
    for e in entries:
        name = D.clean_name(e.name, 60)
        p = known.get(name.casefold())
        if not p:
            await require_member(s, user, shop.id, Perm.catalog)
            p = known[name.casefold()] = await D.add_product(s, user, shop, name, units.get(name.casefold()) or unit_for_new(e))
        q = qty_for(e, p.unit)
        items.append(asdict(D.Item.by_total(p, q, e.price) if e.is_total else D.Item.by_price(p, q, e.price)))
    D.totals([D.Item(**i) for i in items], d["discount"])
    await s.commit()
    await state.update_data(items=items)
    return True


async def view(event, s, user, shop_id: int, doc_id: int) -> None:
    shop, m = await require_member(s, user, shop_id)
    doc = await shop_document(s, shop.id, doc_id)
    extra = ""
    if Perm.reports in ROLE_PERMS[Role(m.role)] and Kind(doc.kind) in (Kind.sale, Kind.return_in):
        from .profit import doc_profit

        extra = doc_profit(await P.book(s, shop.id), doc)
    await show(event, doc_text(doc, shop.name, False) + extra, kb(
        [btn("💰 Пулини ёзиш", "dpart", shop.id, doc.id)]
        if not doc.cancelled_at and Kind(doc.kind) in (Kind.sale, Kind.purchase) and can_write(shop)
        and not await s.scalar(select(Document.id).where(Document.request_key == f"pay-{doc.id}")) else [],
        [btn("📥 PDF", "dpdf", shop.id, doc.id)],
        [btn("✏️ Таҳрирлаш", "dedit", shop.id, doc.id),
         btn("❌ Бекор қилиш", "dcan", shop.id, doc.id)] if can_cancel(m, user, doc) else [],
        [btn("👤 Ҳамкор ҳисоби", "p", shop.id, doc.partner_id)],
        [btn("🏠 Бош саҳифа", "sh", shop.id)]))


def list_rows(docs, do: str, shop: int):
    return [[btn(f"{'❌ ' if x.cancelled_at else ''}{x.number} · {fmt_money(x.total)}", do, shop, x.id)]
            for x in docs]


def entry(x, names, who: bool = False, limit: int = 4) -> str:
    """Ro'yxatdagi bitta yozuv: raqami, sanasi, turi, tovarlari va jami."""
    out = [f"{'❌ ' if x.cancelled_at else ''}<b>{x.number}</b> · {D.stamp(x)}", names[Kind(x.kind)]]
    if who:
        out.append(f"👤 {esc(x.partner.name)}")
    # Bir bet 4096 belgidan oshmasligi uchun tovarlar va izoh qisqartiriladi.
    out += [f"▫️ {esc(i.name)}: {fmt_qty(i.qty, i.unit)} × {fmt_money(i.price)} = {fmt_money(i.total)}"
            for i in x.lines[:limit]]
    if len(x.lines) > limit:
        out.append(f"... яна {len(x.lines) - limit} та товар")
    if x.discount:
        out.append(f"Чегирма: {fmt_money(x.discount)}")
    if x.note:
        out.append(f"💬 {esc(x.note[:80])}{'...' if len(x.note) > 80 else ''}")
    out.append(f"<b>Жами: {fmt_som(x.total)}</b>")
    return "\n".join(out)


def list_text(docs, names, who: bool = False) -> str:
    return "\n\n" + ("\n\n".join(entry(x, names, who) for x in docs) or "Ҳали ёзув йўқ.")


def page_buttons(do: str, shop: int, pid: int, page: int, total: int):
    row = []
    if page > 0:
        row.append(btn("◀️", do, shop, pid, str(page - 1)))
    if (page + 1) * LIST < total:
        row.append(btn("▶️", do, shop, pid, str(page + 1)))
    return row


def page_of(cb: Cb) -> int:
    return int(cb.arg) if re.fullmatch(r"[0-9]{1,6}", cb.arg) else 0


TITLES = {"sale": "📤 Сотув (чиқим)", "purchase": "📥 Харид (кирим)",
          "pay": "💵 Мижоз: пул олдим / бердим", "ret": "↩️ Мижоз товар қайтарди",
          "spay": "💵 Таъминотчи: пул бердим / олдим", "sret": "↩️ Таъминотчига қайтариш"}
ADJUST = "⚖️ Эски қарз ва тузатиш"
WHOM = {"purchase": "Кимдан олдингиз?", "sale": "Кимга сотдингиз?", "pay": "Қайси мижоз?", "ret": "Қайси мижоз?",
        "spay": "Қайси таъминотчи?", "sret": "Қайси таъминотчи?"}
# Har bo'limning o'z amallari va o'z hamkorlari.
ACTIONS = {sides.CUSTOMER: ("sale", "pay", "ret"), sides.SUPPLIER: ("purchase", "spay", "sret")}
SECTION = {what: side for side, all_ in ACTIONS.items() for what in all_}
NEW = {sides.CUSTOMER: "➕ Янги мижоз", sides.SUPPLIER: "➕ Янги таъминотчи", "": "➕ Янги ҳамкор"}
PEOPLE = {sides.CUSTOMER: "👥 Мижозлар", sides.SUPPLIER: "🚚 Таъминотчилар", "": "👥 Ҳамкорлар"}


def home_btn(shop_id: int, side: str = ""):
    return (btn("📥 Харид бўлими", "buy", shop_id) if side == sides.SUPPLIER
            else btn("🏠 Бош саҳифа", "sh", shop_id))


def owed(b: int) -> str:
    """Tugmadagi qarz: 🟢 u qarzdor, 🔴 men qarzdorman."""
    return f"{'🟢' if b > 0 else '🔴'} {fmt_money(abs(b))}"


class Find(StatesGroup):
    text = State()


async def choose_partner(event, s, user, state: FSMContext, shop_id: int, what: str, page: int = 0,
                         find: str = "") -> None:
    """Menyudan boshlangan yozuv: avval hamkor tanlanadi yoki shu yerda qo'shiladi."""
    shop, m = await require_member(s, user, shop_id, Perm.write)
    if what not in TITLES:
        raise Denied("Бундай ҳужжат йўқ")
    side = SECTION[what]
    all_ = sides.members(await ledger.shop_balances(s, shop.id), await sides.sides(s, shop.id), side)
    rows = [p for p, _ in all_ if p.name != WALK_IN]
    money = {p.id: b for p, b in all_ if b} if what in ("pay", "spay") else {}
    walk = "🛒 Оддий харидор" + next((f" · {owed(b)}" for p, b in all_ if p.name == WALK_IN and p.id in money), "")
    await state.set_state(Find.text)
    await state.update_data(shop=shop.id, what=what)
    if find:
        rows = [p for p in rows if find.casefold() in p.name.casefold()]
    nav = [btn(t, "go", shop.id, n, what) for t, n, ok in (
        ("◀️", page - 1, page > 0), ("▶️", page + 1, (page + 1) * PAGE < len(rows))) if ok]
    can_add = Perm.catalog in ROLE_PERMS[Role(m.role)]
    if rows:
        hint = "\n\nРўйхатдан танланг ёки исмини ёзинг."
    elif find:
        hint = f"\n\n«{esc(find)}» топилмади."
    else:
        who = "таъминотчи" if side == sides.SUPPLIER else "мижоз"
        hint = f"\n\nҲали {who} йўқ. " + ("Янгисини қўшинг." if can_add else "Админ қўшиши керак.")
    await show(event, f"<b>{TITLES[what]}</b>\n\n{WHOM[what]}{hint}", kb(
        [btn(walk, "dwalk", shop.id, arg=what)] if what in ("sale", "ret", "pay") else [],
        *[[btn(p.name + (f" · {owed(money[p.id])}" if p.id in money else ""), "dnew", shop.id, p.id, what)] for p in rows[page * PAGE:(page + 1) * PAGE]], nav,
        [btn(NEW[side], "pnew", shop.id, arg=what)] if can_add else [],
        [btn("⬅️ Орқага", "buy" if side == sides.SUPPLIER else "sh", shop.id)]))


async def unpaid(s, shop, p):
    """Oddiy xaridorlar bitta hisobda: kimniki ekani adashmasligi uchun qarzga ketgan savdolar alohida chiqadi."""
    part = await shares(s, shop.id)
    done = set(await s.scalars(select(Document.request_key).where(
        Document.shop_id == shop.id, Document.request_key.like("pay-%"))))
    docs = await s.scalars(select(Document).where(
        Document.partner_id == p.id, Document.kind == Kind.sale, Document.cancelled_at.is_(None))
        .order_by(Document.doc_date.desc(), Document.id.desc()))
    left = [(d, part[d.id].total - part[d.id].got) for d in docs if f"pay-{d.id}" not in done]
    return [[btn(f"{D.debtor(d) or d.number} · {d.doc_date:%d.%m} · {fmt_money(v)}", "dpart", shop.id, d.id)] for d, v in left if v > 0][:10]


async def begin(event, s, user, state: FSMContext, shop_id: int, partner_id: int, what: str) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.write)
    p = await shop_partner(s, shop.id, partner_id)
    what = {"ret": "return_in", "sret": "return_out"}.get(what, what)
    if what == "adj" or what in D.ADJUST:
        await require_member(s, user, shop.id, Perm.catalog)
    if what == "adj":
        await state.clear()
        await show(event, f"<b>{ADJUST}</b>\n👤 {esc(p.name)}\n\nЭски қарз: ботдан олдинги қарзни ёзиш.\n\n"
                          "Тузатиш: ҳисобдаги хатони тўғрилаш, сабаби ёзилади.", kb(
            *[[btn(D.SHOP_NAMES[k], "dnew", shop.id, p.id, k)] for k in D.ADJUST],
            [btn("⬅️ Орқага", "p", shop.id, p.id)]))
        return
    if what in ("pay", "spay"):
        kinds = D.PAYMENTS
        if what[0] == "s":
            kinds = kinds[::-1]
        await state.clear()
        text, rows = f"<b>{TITLES[what]}</b>\n👤 {esc(p.name)}\n\n{money_line(ledger.balance_for_shop(await ledger.balance(s, p)))}", []
        if p.name == WALK_IN:
            rows = await unpaid(s, shop, p)
            if rows:
                text += "\n\nҚайси савдонинг пули? Босинг.\nЁки пастдан умумий тўловни танланг."
        await show(event, text, kb(
            *rows,
            *[[btn(D.SHOP_NAMES[k], "dnew", shop.id, p.id, k)] for k in kinds],
            [btn("⬅️ Орқага", "p", shop.id, p.id)]))
        return
    if what not in list(Kind):
        raise Denied("Бундай ҳужжат йўқ")
    kind = Kind(what)
    quick = (await state.get_data()).get("quick")
    await state.set_data({
        "shop": shop.id, "partner": p.id, "kind": kind.value, "key": uuid4().hex, "items": [],
        "amount": 0, "discount": "", "note": "", "day": today().isoformat()})
    if kind in D.MONEY:
        await state.set_state(Draft.amount)
        opening = (f"\n\n⚠️ Бу ҳамкорда эски қарз аввал ёзилган: {ledger.balance_for_shop(p.opening)}. "
                   "Уни қайта ёзманг." if kind in D.DEBTS and p.opening else "")
        hint = "Сумма ва сабабини ёзинг.\nМасалан: 50000 нотўғри ёзилган" if kind in D.FIXES else (
            "Қанча? Суммани ёзинг.\nМасалан: 140000" if kind in D.DEBTS else "Қанча пул? Суммани ёзинг.\nМасалан: 140000")
        await show(event, f"<b>{D.SHOP_NAMES[kind]}</b>\n👤 {esc(p.name)}\n\n{hint}{opening}",
                   kb([btn("Бекор қилиш", "p", shop.id, p.id)]))
    elif quick:
        await state.set_state(Draft.edit)
        try:
            added = await enter(event, s, user, state, quick)
        except InputError:
            await draft(event, s, user, state)
            raise
        if not added:
            await draft(event, s, user, state)
    else:
        await pick(event, s, user, state)


async def after_save(event, s, shop, doc, balance: int, tail: str) -> None:
    """Saqlangandan keyin: puli darrov to'landimi?"""
    ask = ""
    kind, rows = Kind(doc.kind), []
    if kind in (Kind.sale, Kind.purchase):
        q = "Пулини олдингизми?" if kind == Kind.sale else "Пулини бердингизми?"
        ask = f"\n\n💰 <b>{q}</b>"
        rows = [[btn("✅ Ҳа, ҳаммасини", "dpay", shop.id, doc.id, str(doc.total))],
                [btn("✏️ Бир қисмини", "dpart", shop.id, doc.id)],
                [btn("📒 Йўқ, қарзга", "dwho", shop.id, doc.id) if kind == Kind.sale and doc.partner.name == WALK_IN
                 else btn("📒 Йўқ, қарзга", "buy" if kind == Kind.purchase else "sh", shop.id)]]
    p, invite = doc.partner, []
    lots = []
    if kind == Kind.purchase:
        tail += "\n\n🧺 Янги партия очилди: сотилгани ва фойдаси «Партиялар»да кўринади."
        lots = [btn(f"🧺 Партия: {x.name}", "lot", shop.id, doc.id, str(x.product_id)) for x in doc.lines[:3]]
    if p.phone and not await registered(s, p.phone):
        tail += "\n\n📭 Ҳамкор ҳали ботга кирмаган, хабар бормади. Унга ҳавола юборинг."
        me = await event.bot.me()
        invite = [share("📨 Ҳамкорга ҳавола юбориш", me.username, "p", f"{shop.name}: ҳисобингизни шу ботда кўринг")]
    what = kind.value if kind in (Kind.sale, Kind.purchase) else "pay" if kind in D.PAYMENTS else "ret"
    if kind in sides.KINDS[sides.SUPPLIER] and what in ("pay", "ret"):
        what = f"s{what}"
    if kind in D.ADJUST:
        what, side = "", await sides.side_of(s, p)
    else:
        side = SECTION[what]
    await show(event, f"✅ <b>Сақланди</b>\n\n{doc_text(doc, shop.name, False)}\n\n"
                      f"{money_line(ledger.balance_for_shop(balance))}{tail}{ask}",
               kb(*rows, invite, *[[x] for x in lots], [btn(f"➕ Яна: {TITLES[what][2:].strip() if what else ''}", "go", shop.id, arg=what)] if what and not rows else [],
                  [btn("📥 PDF", "dpdf", shop.id, doc.id)] if not rows else [],
                  [btn("👤 Ҳамкор ҳисоби", "p", shop.id, doc.partner_id)],
                  [home_btn(shop.id, side)]))


async def payable(s, user, shop_id: int, doc_id: int):
    shop, m = await require_member(s, user, shop_id, Perm.write)
    doc = await shop_document(s, shop.id, doc_id)
    if doc.cancelled_at or Kind(doc.kind) not in (Kind.sale, Kind.purchase):
        raise InputError("Бу ҳужжатга тўлов ёзиб бўлмайди")
    return shop, doc


async def ask_day(c: CallbackQuery, month: date) -> None:
    t = today()
    await show(c, "📅 Ҳужжат санасини танланг:", cal.grid(
        month, lambda d: btn(str(d.day), "dday", arg=f"{d:%Y%m%d}"),
        lambda text, m: btn(text, "dday", arg=f"{m:%Y%m}"), cal.FIRST,
        [btn("Бугун", "dday", arg=f"{t:%Y%m%d}"), btn("Кеча", "dday", arg=f"{t - timedelta(days=1):%Y%m%d}")],
        [btn("⬅️ Орқага", "dback")]))


async def ask_who(event, state: FSMContext, shop, doc, head: str = "") -> None:
    """Oddiy xaridor qarzga oldi: kimligi keyin adashmasin."""
    await state.set_state(Paid.who)
    await state.set_data({"shop": shop.id, "doc": doc.id})
    await show(event, f"{head}📒 {doc.number}\n\nКим қарзга олди? Исмини ёзинг.\nМасалан: Али, 3-уй",
               kb([btn("⏭ Исмсиз", "sh", shop.id)]))


async def ask_method(event, shop, doc, value: int) -> None:
    await show(event, f"💰 Тўлов, {doc.number}:\n<b>{fmt_som(value)}</b>\n\nПул қандай тўланди?", kb(
        *[[btn(x, "dpay2", shop.id, doc.id, f"{value}-{n}")] for n, x in enumerate(METHOD_LABELS)],
        [btn("⬅️ Орқага", "d", shop.id, doc.id)]))


async def offer(m: Message, s, user, state: FSMContext, text: str) -> bool:
    """Menyuda turib yozilgan «Гўшт 2 кг 145000»: sotuvmi yoki xaridmi?"""
    try:
        entry = parse_line(text.splitlines()[0])
    except InputError:
        entry = None
    shops = [x for x, _ in await memberships(s, user) if can_write(x)]
    if not entry or not shops:
        return False
    await state.clear()
    await state.set_state(Quick.text)
    await state.set_data({"quick": text[:2000]})
    many = len(shops) > 1
    rows = [[btn(TITLES[k] + (f", {x.name}" if many else ""), "go", x.id, arg=k)]
            for x in shops for k in ("sale", "purchase")]
    await show(m, f"✍️ <b>{esc(text[:500])}</b>\n\nБу сотувми ёки харидми?",
               kb(*rows, [btn("❌ Бекор қилиш", "home")]))
    return True


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "go"))
    async def whom(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        quick = (await state.get_data()).get("quick")
        await state.clear()
        if quick:
            await state.update_data(quick=quick)
        await choose_partner(c, s, user, state, callback_data.shop, callback_data.arg, callback_data.id)

    @r.message(Find.text, F.text)
    async def find(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        name = m.text.strip()
        if parse_line(name):
            # Hamkor o'rniga tovar yozilgan: eslab qolinadi, hamkor baribir so'raladi.
            await state.update_data(quick=m.text[:2000])
            name = ""
        await choose_partner(m, s, user, state, d["shop"], d["what"], find=name[:60])

    @r.callback_query(Cb.filter(F.do == "dwalk"))
    async def walk(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.write)
        p = await walk_in(s, user, shop)
        await s.commit()
        await begin(c, s, user, state, shop.id, p.id, callback_data.arg if callback_data.arg in ("ret", "pay") else "sale")

    # --- saqlangan sotuv yoki xaridning puli ---
    @r.callback_query(Cb.filter((F.do == "dpay") & F.arg.regexp(r"^[0-9]{1,16}$")))
    async def pay_method(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, doc = await payable(s, user, callback_data.shop, callback_data.id)
        await ask_method(c, shop, doc, int(callback_data.arg))

    @r.callback_query(Cb.filter(F.do == "dpart"))
    async def pay_part(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, doc = await payable(s, user, callback_data.shop, callback_data.id)
        await state.set_state(Paid.amount)
        await state.set_data({"shop": shop.id, "doc": doc.id})
        await show(c, f"Ҳужжат жами:\n<b>{fmt_som(doc.total)}</b>\n\nҚанча тўланди? Суммани ёзинг.\nМасалан: 100000",
                   kb([btn("⬅️ Орқага", "d", shop.id, doc.id)]))

    @r.message(Paid.amount, F.text)
    async def paid_amount(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, doc = await payable(s, user, d["shop"], d["doc"])
        value, _ = parse_amount_note(m.text)
        if value > doc.total:
            raise InputError(f"Сумма ҳужжат жамидан катта. Кўпи билан {fmt_som(doc.total)}")
        await state.clear()
        await ask_method(m, shop, doc, value)

    @r.callback_query(Cb.filter(F.do == "dwho"))
    async def who(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, doc = await payable(s, user, callback_data.shop, callback_data.id)
        await ask_who(c, state, shop, doc)

    @r.message(Paid.who, F.text)
    async def who_name(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, doc = await payable(s, user, d["shop"], d["doc"])
        if Kind(doc.kind) != Kind.sale or doc.partner.name != WALK_IN:
            raise InputError("Бу савдо оддий харидорники эмас")
        await D.set_debtor(s, user, shop, doc, m.text)
        await s.commit()
        await state.clear()
        await view(m, s, user, shop.id, doc.id)

    @r.callback_query(Cb.filter((F.do == "dpay2") & F.arg.regexp(r"^[0-9]{1,16}-[0-2]$")))
    async def pay_save(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, doc = await payable(s, user, callback_data.shop, callback_data.id)
        value, n = (int(x) for x in callback_data.arg.split("-"))
        if not 0 < value <= doc.total:
            raise InputError("Ҳужжат суммаси ўзгарган, қайта ёзинг")
        kind = Kind.pay_in if Kind(doc.kind) == Kind.sale else Kind.pay_out
        # Bitta hujjatga bu yerdan bitta to'lov: tugma ikki marta bosilsa ham takror yozilmaydi.
        paid, created = await D.create(s, user, shop, doc.partner, kind, f"pay-{doc.id}", (), value, "",
                                       f"{METHODS[n]}, {doc.number} учун")
        await s.commit()
        if not created:
            raise InputError("Бу ҳужжатнинг тўлови аввал ёзилган. Яна тўлов: «Пул олдим / бердим»")
        sent = await notify(c.bot, s, shop, paid, user, "🔔 Янги ҳужжат")
        if value < doc.total and Kind(doc.kind) == Kind.sale and doc.partner.name == WALK_IN and not D.debtor(doc):
            await ask_who(c, state, shop, doc, f"✅ {fmt_som(value)} сақланди. Қолгани қарзда.\n\n")
            return
        await after_save(c, s, shop, paid, await ledger.balance(s, doc.partner),
                         "\n\n📨 Ҳамкорга хабар юборилди" if sent else "")

    @r.callback_query(Cb.filter(F.do == "dnew"))
    async def new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await begin(c, s, user, state, callback_data.shop, callback_data.id, callback_data.arg)

    @r.message(Draft.amount, F.text)
    async def amount(m: Message, s, user, state: FSMContext):
        value, note = parse_amount_note(m.text)
        await state.update_data(amount=value, **({"note": note} if note else {}))
        await draft(m, s, user, state)

    @r.message(Draft.edit, F.text)
    async def more(m: Message, s, user, state: FSMContext):
        """Yozuv ekranida yozilgan matn: yana tovar yoki yangi summa."""
        d = await state.get_data()
        if Kind(d["kind"]) in D.MONEY:
            await amount(m, s, user, state)
        elif in_return(d):
            await pick_return(m, s, user, state, find=m.text.strip()[:60])
        elif not await enter(m, s, user, state, m.text):
            await product_name(m, s, user, state)

    @r.callback_query(Draft.edit, Cb.filter((F.do == "dmeth") & F.arg.in_({"0", "1", "2"})))
    async def method(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.update_data(note=METHODS[int(callback_data.arg)])
        await draft(c, s, user, state)

    in_draft = r.callback_query

    @in_draft(StateFilter(Draft), Cb.filter((F.do == "dlot") & F.arg.regexp(r"^[0-9]{1,2}-[0-9]{1,12}-[0-9]{1,12}$")))
    async def choose_lot(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d, shop, member, _ = await load(s, user, state)
        n, doc, pid = (int(x) for x in callback_data.arg.split("-"))
        items = d["items"]
        if n >= len(items) or items[n]["lot"]:
            raise InputError("Бу тугма эскирган")
        b = await P.book(s, shop.id)
        if doc and (doc, pid) not in {(x.doc_id, x.product_id) for x in b.options(items[n]["product_id"], True)}:
            raise InputError("Бу партия топилмади, қайта танланг")
        items[n]["lot"] = f"{doc}-{pid}"
        await state.update_data(items=items)
        x = items[n]
        if not doc and x["product_id"] not in b.old_cost and {Perm.reports, Perm.catalog} <= ROLE_PERMS[Role(member.role)]:
            await state.set_state(Draft.old_price)
            await state.update_data(old_for=x["product_id"])
            await show(c, f"💵 <b>{esc(x['name'])}</b>\n\nЎзингиз қанчага олгансиз? 1 {x['unit']} нархини ёзинг.\n"
                          "Масалан: 90 000\n\nФойда шундан ҳисобланади, ҳамкор кўрмайди.",
                       kb([btn("⏭ Билмайман", "dback")]))
            return
        await draft(c, s, user, state)

    @r.message(Draft.old_price, F.text)
    async def old_price(m: Message, s, user, state: FSMContext):
        d, shop, _, _ = await load(s, user, state)
        await require_member(s, user, shop.id, Perm.reports)
        await require_member(s, user, shop.id, Perm.catalog)
        await P.set_old_cost(s, user, shop, d["old_for"], parse_money(m.text))
        await s.commit()
        await draft(m, s, user, state)

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dlots"))
    async def change_lots(c: CallbackQuery, s, user, state: FSMContext):
        d = await state.get_data()
        await state.update_data(items=[{**i, "lot": ""} for i in d["items"]], relot=True)
        await draft(c, s, user, state)

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dback"))
    async def back(c: CallbackQuery, s, user, state: FSMContext):
        await draft(c, s, user, state)

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dfree"))
    async def free(c: CallbackQuery, s, user, state: FSMContext):
        """Botdan oldingi savdo: narxini bilmaymiz, odatdagidek so'raladi."""
        await state.update_data(free=True)
        await pick(c, s, user, state)

    @r.message(Draft.ret_find, F.text)
    async def return_find(m: Message, s, user, state: FSMContext):
        await pick_return(m, s, user, state, find=m.text.strip()[:60])

    async def return_source(s, user, state: FSMContext, doc_id: int, pid: int):
        d, _, _, partner = await load(s, user, state)
        for x in await return_sources(s, d, partner):
            if (x.doc_id, x.product_id) == (doc_id, pid):
                return d, x
        raise InputError("Бу товарни қайтариб бўлмайди, рўйхатдан қайта танланг")

    @in_draft(StateFilter(Draft), Cb.filter((F.do == "dret") & F.arg.regexp(r"^[0-9]{1,12}$")))
    async def return_qty(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d, x = await return_source(s, user, state, callback_data.id, int(callback_data.arg))
        if not in_return(d):
            raise InputError("Бу тугма эскирган")
        await state.set_state(Draft.ret_qty)
        await state.update_data(ret=[x.doc_id, x.product_id])
        await show(c, f"↩️ <b>{esc(x.name)}</b>\n{x.number} · {x.day:%d.%m.%Y}\n"
                      f"Нархи: <b>{fmt_som(D.price_from_total(x.total, x.qty))}</b>\n\n"
                      f"Қанча қайтди? ({x.unit})\nКўпи билан {fmt_qty(x.left, x.unit)}. Фақат сонни ёзинг.",
                   kb([btn(f"✅ Ҳаммаси: {fmt_qty(x.left, x.unit)}", "dretall", arg=str(x.left))],
                      [btn("⬅️ Орқага", "dpick")]))

    async def put_return(event, s, user, state: FSMContext, qty: int):
        d = await state.get_data()
        d, x = await return_source(s, user, state, *d["ret"])
        if qty > x.left:
            raise InputError(f"Кўпи билан {fmt_qty(x.left, x.unit)} қайтариш мумкин")
        if len(d["items"]) >= D.MAX_LINES:
            raise InputError(f"Бир ҳужжатда {D.MAX_LINES} тагача товар бўлади")
        total = x.value(qty)
        item = D.Item(x.product_id, x.name, x.unit, qty, D.price_from_total(total, qty), total, x.doc_id)
        if total <= 0:
            raise InputError("Қатор суммаси нолдан катта бўлсин")
        await state.update_data(items=d["items"] + [asdict(item)])
        await draft(event, s, user, state)

    @r.message(Draft.ret_qty, F.text)
    async def return_typed(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        _, x = await return_source(s, user, state, *d["ret"])
        await put_return(m, s, user, state, parse_qty(m.text, x.unit))

    @in_draft(Draft.ret_qty, Cb.filter((F.do == "dretall") & F.arg.regexp(r"^[0-9]{1,15}$")))
    async def return_all(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await put_return(c, s, user, state, int(callback_data.arg))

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
        await show(c, "Қайси товар олиб ташлансин?\n\n" + "\n\n".join(
            f"{n}. {esc(i['name'][:45])}\n<b>{fmt_money(i['total'])}</b>" for n, i in enumerate(items, 1)), kb(
            *[[btn(f"{n}. {i['name']}", "dpop", arg=f"{n - 1}-{len(items)}")]
              for n, i in enumerate(items, 1)], [btn("⬅️ Орқага", "dback")]))

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dtot"))
    async def as_total(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        """«10 қоп ун 6 000 000»: yozilgan summa bir qopniki emas, hammasiniki."""
        d = await state.get_data()
        items = list(d["items"])
        if callback_data.arg != str(len(items)) or not items:
            raise InputError("Рўйхат ўзгарган, қайта танланг")
        x = D.Item(**items[-1])
        x.total, x.price = x.price, D.price_from_total(x.price, x.qty)
        if x.price <= 0:
            raise InputError("Сумма жуда кичик")
        items[-1] = asdict(x)
        await state.update_data(items=items, discount="")
        await draft(c, s, user, state)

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
        if await enter(m, s, user, state, m.text):
            return
        d, shop, _, _ = await load(s, user, state)
        if not re.search(r"[^\W\d]", m.text):
            raise InputError("Товар номини ҳам ёзинг. Масалан: Гўшт 2 кг 145000")
        name = D.clean_name(m.text, 60)
        # Ro'yxatda bor nom yozilsa, o'sha tovar olinadi.
        for p in await D.products(s, shop.id):
            if p.name.casefold() == name.casefold():
                await ask_qty(m, state, p)
                return
        await require_member(s, user, d["shop"], Perm.catalog)
        await state.update_data(new_name=name, pending="")
        await state.set_state(Draft.new_unit)
        await show(m, f"🆕 Янги товар: <b>{esc(name)}</b>\n\nНимада ўлчанади?",
                   kb(*[[btn(u, "dunit", arg=u)] for u in D.UNITS], [btn("⬅️ Орқага", "dpick")]))

    @in_draft(Draft.new_unit, Cb.filter(F.do == "dunit"))
    async def product_unit(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        if d.get("pending"):
            if callback_data.arg not in D.UNITS:
                raise InputError("Бундай ўлчов бирлиги йўқ")
            await state.update_data(units={**(d.get("units") or {}), d["new_name"].casefold(): callback_data.arg})
            await state.set_state(Draft.edit)
            await enter(c, s, user, state, d["pending"])
            return
        p = await D.add_product(s, user, shop, d["new_name"], callback_data.arg)
        await s.commit()
        await ask_qty(c, state, p)

    # --- miqdor va narx ---
    @r.message(Draft.qty, F.text)
    async def qty(m: Message, s, user, state: FSMContext):
        d, shop, _, partner = await load(s, user, state)
        p = await D.product(s, shop.id, d["product"])
        try:
            q = parse_qty(m.text, p.unit)
        except InputError:
            # "2 кг 145000" deb narxi bilan yozgan bo'lishi mumkin.
            e = parse_line(f"{p.name} {m.text}")
            if not e or e.qty is None or e.name.casefold() != p.name.casefold():
                raise
            q = qty_for(e, p.unit)
            await state.update_data(qty=q)
            await put(m, s, user, state, **({"total": e.price} if e.is_total else {"price": e.price}))
            return
        await state.update_data(qty=q)
        await state.set_state(Draft.price)
        last = await D.last_price(s, partner, p.id, Kind(d["kind"]))
        await show(
            m, f"📦 <b>{esc(p.name)}</b>, {fmt_qty(q, p.unit)}\n\n1 {p.unit} нархи қанча?\nМасалан: 145000", kb(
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
            "note": "Изоҳни ёзинг. Олиб ташлаш учун «-»:"}

    @in_draft(StateFilter(Draft), Cb.filter(F.do == "dask"))
    async def ask(c: CallbackQuery, callback_data: Cb, state: FSMContext):
        if callback_data.arg == "day":
            await state.set_state(Draft.day)
            await ask_day(c, date.fromisoformat((await state.get_data())["day"]))
            return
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

    @in_draft(Draft.day, Cb.filter((F.do == "dday") & F.arg.regexp(r"^[0-9]{6}([0-9]{2})?$")))
    async def day_button(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = cal.day_of(callback_data.arg)
        if len(callback_data.arg) == 6:
            await ask_day(c, d)
            return
        await state.update_data(day=D.parse_date(f"{d:%d.%m.%Y}").isoformat())
        await draft(c, s, user, state)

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
        await after_save(c, s, shop, doc, b, "\n\n📨 Ҳамкорга хабар юборилди" if sent else "")
        if created and doc.kind == Kind.purchase and Perm.catalog in ROLE_PERMS[Role(member.role)] and isinstance(c.message, Message):
            from .profit import after_purchase
            await after_purchase(c.message, s, shop.id, doc)

    @r.callback_query(Cb.filter(F.do == "all"))
    async def all_docs(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop)
        side = callback_data.arg if callback_data.arg in sides.KINDS else ""
        rows, total_ = await D.recent(s, shop.id, callback_data.id, LIST, sides.KINDS.get(side, tuple(Kind)))
        title = {sides.CUSTOMER: "Сотув ёзувлари", sides.SUPPLIER: "Харид ёзувлари"}.get(side, "Ҳамма ёзувлар")
        await show(c, f"🧾 <b>{title}</b> ({total_})" + list_text(rows, D.SHOP_NAMES, True), kb(
            *list_rows(rows, "d", shop.id), page_row("all", shop.id, callback_data.id, total_, LIST, side),
            [btn("📋 Ҳаммаси: сотув ва харид", "all", shop.id)] if side else [], [home_btn(shop.id, side)]))

    # --- ko'rish va bekor qilish ---
    @r.callback_query(Cb.filter(F.do == "dl"))
    async def docs(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop)
        p = await shop_partner(s, shop.id, callback_data.id)
        page = page_of(callback_data)
        rows, total_ = await D.listing(s, p, page, LIST)
        await show(c, f"🧾 <b>{esc(p.name)}</b>: ёзувлар ({total_})" + list_text(rows, D.SHOP_NAMES), kb(
            *list_rows(rows, "d", shop.id), page_buttons("dl", shop.id, p.id, page, total_),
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
        links, lots = await returns.links_of(s, doc), await D.lots_of(s, doc)
        await state.set_data({
            "shop": shop.id, "partner": doc.partner_id, "kind": Kind(doc.kind).value, "doc": doc.id,
            "seen": D.fingerprint(doc), "day": doc.doc_date.isoformat(), "note": doc.note or "",
            "amount": doc.total if Kind(doc.kind) in D.MONEY else 0,
            "discount": fmt_money(doc.discount) if doc.discount else "",
            "items": [asdict(D.Item(x.product_id, x.name, x.unit, x.qty, x.price, x.total, links.get(n, 0), lots.get(n, "auto")))
                      for n, x in enumerate(doc.lines)], "free": not links})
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
        rows, total_ = await D.listing(s, p, page, LIST)
        # shop o'rnida hamkor id si: hujjat aynan shu hisobdan tekshiriladi.
        await show(c, f"🧾 <b>{esc(shop.name)}</b>: ёзувлар ({total_})" + list_text(rows, D.PARTNER_NAMES), kb(
            *list_rows(rows, "cd", p.id), page_buttons("cdl", 0, p.id, page, total_),
            [btn("⬅️ Орқага", "cl", id=p.id)]))

    @r.callback_query(Cb.filter(F.do == "cd"))
    async def client_doc(c: CallbackQuery, callback_data: Cb, s, user):
        shop, p = await require_partner(s, user, callback_data.shop)
        doc = await partner_document(s, p, callback_data.id)
        await show(c, doc_text(doc, shop.name, True), kb(
            [btn("📥 PDF", "cdpdf", p.id, doc.id), btn("❓ Савол", "ask", p.id, doc.id)], [btn("⬅️ Ҳужжатлар", "cdl", id=p.id)]))

    return r
