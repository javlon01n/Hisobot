"""Hisobotlar, solishtirma dalolatnoma va PDF tugmalari."""
import asyncio

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from .. import documents as D
from .. import ledger, pdf
from .. import reports as R
from ..access import (
    Perm, partner_document, require_member, require_partner, shop_document, shop_partner,
)
from ..models import Kind
from ..money import fmt_money, fmt_qty, fmt_som
from .ui import amount, Cb, btn, esc, kb, show

PERIODS = {"month": "Бу ой", "prev": "Ўтган ой", "year": "Йил бошидан"}


class Ask(StatesGroup):
    dates = State()


async def send_pdf(event, data: bytes, name: str) -> None:
    m = event if isinstance(event, Message) else event.message
    await m.answer_document(BufferedInputFile(data, name))
    if isinstance(event, CallbackQuery):
        await event.answer()


def period_kb(do: str, shop: int, pid: int, back):
    return kb(*[[btn(t, do, shop, pid, k)] for k, t in PERIODS.items()],
              [btn("📅 Ўз санам", do, shop, pid, "own")], [back])


async def send_akt(event, shop, p, dates, for_partner: bool) -> None:
    s, start, end = dates
    st = await R.statement(s, p, start, end)
    data = await asyncio.to_thread(pdf.akt, shop, p, st)
    m = event if isinstance(event, Message) else event.message
    word = ledger.balance_for_partner if for_partner else ledger.balance_for_shop
    await m.answer(
        f"📊 <b>Солиштирма далолатнома</b>, {esc(shop.name if for_partner else p.name)}\n"
        f"{start:%d.%m.%Y} – {end:%d.%m.%Y}\n\nБошида: {amount(word(st.opening))}\n\n"
        f"Дўкон берди:\n<b>{fmt_som(st.given)}</b>\n\nДўкон олди:\n<b>{fmt_som(st.taken)}</b>\n\n"
        f"Охирида: {amount(word(st.closing))}\n\nҲужжатлар: {len(st.docs)}")
    await send_pdf(event, data, f"dalolatnoma-{start:%Y%m%d}-{end:%Y%m%d}.pdf")


async def target(s, user, client: bool, shop_id: int, pid: int):
    if client:
        return await require_partner(s, user, pid)
    shop, _ = await require_member(s, user, shop_id)
    return shop, await shop_partner(s, shop.id, pid)


async def report(event, s, user, shop_id: int, code: str) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    start, end = R.period(code)
    t = await R.turnover(s, shop.id, start, end)
    out = [f"📈 <b>{esc(shop.name)}</b>\n{start:%d.%m.%Y} – {end:%d.%m.%Y}",
           "\n\n".join(f"{D.SHOP_NAMES[k]}:\n<b>{fmt_som(v)}</b>" for k, v in t.items())]
    for kind, title in ((Kind.sale, "Нима сотилди"), (Kind.purchase, "Нима олинди")):
        top = await R.top_products(s, shop.id, kind, start, end)
        if top:
            out.append(f"<b>{title}:</b>\n" + "\n".join(
                f"{esc(n)}, {fmt_qty(q, u)}\n<b>{fmt_money(v)} сўм</b>" for n, u, q, v in top))
    for kind, title in ((Kind.sale, "Кимга сотилди"), (Kind.purchase, "Кимдан олинди")):
        top = await R.top_partners(s, shop.id, kind, start, end)
        if top:
            out.append(f"<b>{title}:</b>\n" + "\n".join(f"{esc(n)}\n<b>{fmt_som(v)}</b>" for n, v in top))
    await show(event, "\n\n".join(out), kb(
        [btn("7 кун", "rep", shop.id, arg="week")],
        [btn("Бугун", "rep", shop.id, arg="day"), btn("Бу ой", "rep", shop.id, arg="month")],
        [btn("Ўтган ой", "rep", shop.id, arg="prev"), btn("Йил бошидан", "rep", shop.id, arg="year")],
        [btn("💰 Қарздорлар", "debt", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


async def debts(event, s, user, shop_id: int) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    rows = await ledger.shop_balances(s, shop.id)
    out = ["💰 <b>Қарздорлар</b>"]
    for title, sign in (("Менга қарздор", 1), ("Мен қарздорман", -1)):
        part = sorted(((b * sign, p) for p, b in rows if b * sign > 0), key=lambda x: -x[0])
        out.append(f"{title}, жами:\n<b>{fmt_som(sum(b for b, _ in part))}</b>\n\n" + "\n".join(
            [f"{esc(p.name)}\n<b>{fmt_money(b)}</b>" for b, p in part[:15]]
            + ([f"... яна {len(part) - 15} та"] if len(part) > 15 else [])))
    await show(event, "\n\n".join(out), kb([btn("⬅️ Орқага", "rep", shop.id, arg="month")]))


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "rep"))
    async def rep(c: CallbackQuery, callback_data: Cb, s, user):
        await report(c, s, user, callback_data.shop, callback_data.arg)

    @r.callback_query(Cb.filter(F.do == "debt"))
    async def debt(c: CallbackQuery, callback_data: Cb, s, user):
        await debts(c, s, user, callback_data.shop)

    @r.callback_query(Cb.filter(F.do.in_({"ak", "cak"})))
    async def akt(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        client = callback_data.do == "cak"
        shop, p = await target(s, user, client, callback_data.shop, callback_data.id)
        back = btn("⬅️ Орқага", "cl", id=p.id) if client else btn("⬅️ Орқага", "p", shop.id, p.id)
        if not callback_data.arg:
            await state.clear()
            await show(c, f"📊 Солиштирма далолатнома: {esc(shop.name if client else p.name)}\nДаврни танланг:",
                       period_kb(callback_data.do, callback_data.shop, p.id, back))
        elif callback_data.arg == "own":
            await state.set_state(Ask.dates)
            await state.set_data({"client": client, "shop": callback_data.shop, "partner": p.id})
            await show(c, "Даврни ёзинг. Масалан: 01.12.2026-31.12.2026", kb([back]))
        else:
            await send_akt(c, shop, p, (s, *R.period(callback_data.arg)), client)

    @r.message(Ask.dates, F.text)
    async def own_dates(m: Message, s, user, state: FSMContext):
        start, end = R.parse_period(m.text)
        d = await state.get_data()
        shop, p = await target(s, user, d["client"], d["shop"], d["partner"])
        await state.clear()
        await send_akt(m, shop, p, (s, start, end), d["client"])

    @r.callback_query(Cb.filter(F.do.in_({"dpdf", "cdpdf"})))
    async def doc_pdf(c: CallbackQuery, callback_data: Cb, s, user):
        client = callback_data.do == "cdpdf"
        if client:
            shop, p = await require_partner(s, user, callback_data.shop)
            doc = await partner_document(s, p, callback_data.id)
        else:
            shop, _ = await require_member(s, user, callback_data.shop)
            doc = await shop_document(s, shop.id, callback_data.id)
        around = (None, None) if doc.cancelled_at else await ledger.around(s, doc)
        data = await asyncio.to_thread(pdf.invoice, shop, doc, *around, client)
        await send_pdf(c, data, f"hujjat-{doc.id}.pdf")

    return r


