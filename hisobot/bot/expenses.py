"""Xarajatlar: yozish, ko'rish, bekor qilish."""
from datetime import date, timedelta
from uuid import uuid4

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from .. import expenses as E
from .. import reports as R
from ..access import Perm, can_write, require_member
from ..config import local, today
from ..documents import parse_date
from ..money import fmt_money, fmt_som
from ..parse import parse_amount_note
from . import cal
from .ui import Cb, btn, esc, kb, page_row, show

LIST = 5


class Spend(StatesGroup):
    amount = State()
    ready = State()


def text_of(x) -> str:
    out = [f"{'❌ ' if x.cancelled_at else ''}<b>{x.number}</b> · {x.day:%d.%m.%Y}", esc(x.kind)]
    if x.note:
        out.append(f"💬 {esc(x.note)}")
    out.append(f"<b>{fmt_som(x.total)}</b>")
    return "\n".join(out)


async def both(s, user, shop_id: int):
    """Xarajatni kassir yozmaydi va ko'rmaydi."""
    await require_member(s, user, shop_id, Perm.reports)
    return await require_member(s, user, shop_id, Perm.catalog)


async def screen(event, s, user, shop_id: int, page: int = 0) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    month = await E.by_kind(s, shop.id, *R.period("month"))
    rows, n = await E.recent(s, shop.id, page, LIST)
    out = [f"💸 <b>Харажатлар</b>\n{esc(shop.name)}", f"Бу ой:\n<b>{fmt_som(sum(v for _, v in month))}</b>"]
    if month:
        out.append("\n".join(f"▫️ {esc(k)}: {fmt_money(v)}" for k, v in month))
    out.append(f"🧾 <b>Ёзувлар</b> ({n})\n\n" + ("\n\n".join(text_of(x) for x in rows) or "Ҳали ёзув йўқ."))
    await show(event, "\n\n".join(out), kb(
        [btn("➕ Харажат ёзиш", "xnew", shop.id)] if can_write(shop) else [],
        *[[btn(f"{'❌ ' if x.cancelled_at else ''}{x.number} · {fmt_money(x.total)}", "xone", shop.id, x.id)] for x in rows],
        page_row("exp", shop.id, page, n, LIST),
        [btn("💹 Соф фойда", "prof", shop.id, arg="month")], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


async def card(event, s, user, shop_id: int, id_: int, head: str = "") -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    x = await E.get(s, shop.id, id_)
    out = f"{head}💸 {text_of(x)}\n\nЁзган: {esc(x.author.name)}, {local(x.created_at):%d.%m.%Y %H:%M}"
    if x.cancelled_at:
        out += f"\n\n❌ <b>БЕКОР ҚИЛИНГАН</b> ({local(x.cancelled_at):%d.%m.%Y %H:%M})"
    await show(event, out, kb(
        [btn("❌ Бекор қилиш", "xcan", shop.id, x.id)] if not x.cancelled_at and can_write(shop) else [],
        [btn("➕ Яна харажат", "xnew", shop.id)] if head else [],
        [btn("💸 Харажатлар", "exp", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


async def draft(event, state: FSMContext) -> None:
    d = await state.get_data()
    await state.set_state(Spend.ready)
    note = f"\n💬 {esc(d['note'])}" if d["note"] else ""
    await show(event, f"💸 <b>{esc(d['kind'])}</b>\n{date.fromisoformat(d['day']):%d.%m.%Y}{note}\n\n"
                      f"<b>{fmt_som(d['amount'])}</b>\n\nСумма нотўғри бўлса, қайта ёзинг.", kb(
        [btn("💾 Сақлаш", "xsave")], [btn("📅 Сана", "xday")], [btn("❌ Сақламасдан чиқиш", "exp", d["shop"])]))


async def ask_day(c: CallbackQuery, month: date) -> None:
    t = today()
    await show(c, "📅 Харажат санасини танланг:", cal.grid(
        month, lambda d: btn(str(d.day), "xday", arg=f"{d:%Y%m%d}"),
        lambda text, m: btn(text, "xday", arg=f"{m:%Y%m}"), cal.FIRST,
        [btn("Бугун", "xday", arg=f"{t:%Y%m%d}"), btn("Кеча", "xday", arg=f"{t - timedelta(days=1):%Y%m%d}")]))


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "exp"))
    async def open_(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await screen(c, s, user, callback_data.shop, max(callback_data.id, 0))

    @r.callback_query(Cb.filter(F.do == "xone"))
    async def one(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await card(c, s, user, callback_data.shop, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "xnew"))
    async def new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await both(s, user, callback_data.shop)
        await state.clear()
        n = callback_data.arg
        if n.isascii() and n.isdigit() and int(n) < len(E.TYPES):
            await state.set_state(Spend.amount)
            await state.set_data({"shop": shop.id, "kind": E.TYPES[int(n)], "day": today().isoformat(),
                                  "amount": 0, "note": "", "key": uuid4().hex})
            await show(c, f"💸 <b>{E.TYPES[int(n)]}</b>\n\nСуммани ёзинг. Изоҳ ҳам қўшса бўлади.\n"
                          "Масалан: 500000 дўкон ижараси", kb([btn("⬅️ Орқага", "xnew", shop.id)]))
            return
        await show(c, "💸 <b>Харажат ёзиш</b>\n\nНима учун?", kb(
            *[[btn(x, "xnew", shop.id, arg=str(i))] for i, x in enumerate(E.TYPES)], [btn("⬅️ Орқага", "exp", shop.id)]))

    @r.message(Spend.amount, F.text)
    @r.message(Spend.ready, F.text)
    async def amount(m: Message, state: FSMContext):
        value, note = parse_amount_note(m.text)
        await state.update_data(amount=value, **({"note": note} if note else {}))
        await draft(m, state)

    @r.callback_query(Spend.ready, Cb.filter((F.do == "xday") & F.arg.regexp(r"^([0-9]{6}([0-9]{2})?)?$")))
    async def day(c: CallbackQuery, callback_data: Cb, state: FSMContext):
        a = callback_data.arg
        if len(a) < 8:
            await ask_day(c, cal.day_of(a) if a else date.fromisoformat((await state.get_data())["day"]))
            return
        await state.update_data(day=parse_date(f"{cal.day_of(a):%d.%m.%Y}").isoformat())
        await draft(c, state)

    @r.callback_query(Spend.ready, Cb.filter(F.do == "xsave"))
    async def save(c: CallbackQuery, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await both(s, user, d["shop"])
        x = await E.create(s, user, shop, d["kind"], d["amount"], d["note"], date.fromisoformat(d["day"]), d["key"])
        await s.commit()
        await state.clear()
        await card(c, s, user, shop.id, x.id, "✅ <b>Сақланди</b>\n\n")

    @r.callback_query(Cb.filter(F.do == "xcan"))
    async def ask_cancel(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await both(s, user, callback_data.shop)
        x = await E.get(s, shop.id, callback_data.id)
        await show(c, f"{x.number} бекор қилинсинми?\n\n<b>{fmt_som(x.total)}</b>\n\nЁзув тарихда қолади.", kb(
            [btn("Ҳа, бекор қилинсин", "xcan2", shop.id, x.id)], [btn("Йўқ", "xone", shop.id, x.id)]))

    @r.callback_query(Cb.filter(F.do == "xcan2"))
    async def cancel(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await both(s, user, callback_data.shop)
        await E.cancel(s, user, shop, callback_data.id)
        await s.commit()
        await card(c, s, user, shop.id, callback_data.id)

    return r
