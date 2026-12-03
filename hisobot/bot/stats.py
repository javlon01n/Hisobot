"""Hisobotlar, solishtirma dalolatnoma va PDF tugmalari."""
import asyncio
import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from .. import documents as D
from .. import ledger, numbers, pdf, sides, xlsx
from .. import reports as R
from ..access import (
    Perm, partner_document, require_member, require_partner, shop_document, shop_partner,
)
from ..config import local, now, today
from ..models import Kind
from ..money import fmt_money, fmt_qty, fmt_som
from ..shops import lock_shop
from . import cal
from .docs import home_btn
from .ui import amount, Cb, btn, esc, kb, show

PERIODS = {"day": "Бугун", "week": "7 кун", "month": "Бу ой", "prev": "Ўтган ой", "year": "Йил бошидан"}


PICK = r"own([0-9]{6})?|s[0-9]{8}([0-9]{6})?"  # taqvim: boshini, keyin oxirini tanlash


async def pick_dates(c: CallbackQuery, cb: Cb, title: str, back) -> None:
    """own[oy] - boshlanish kuni, s<boshi>[oy] - tugash kuni, so'ng 16 raqamli tayyor davr."""
    a, (do, shop, pid) = cb.arg, (cb.do, cb.shop, cb.id)
    if a.startswith("own"):
        month, low, head = a[3:], cal.FIRST, "Қайси кундан?"

        def pick(d):
            return btn(str(d.day), do, shop, pid, f"s{d:%Y%m%d}")

        prefix, extra = "own", []
    else:
        start, month = cal.day_of(a[1:9]), a[9:]
        low, head = start, f"Бошланиши: <b>{start:%d.%m.%Y}</b>\n\nҚайси кунгача?"

        def pick(d):
            return btn(f"•{d.day}•" if d == start else str(d.day), do, shop, pid, f"{start:%Y%m%d}{d:%Y%m%d}")

        prefix = f"s{start:%Y%m%d}"
        extra = [[btn("✅ Бугунгача", do, shop, pid, f"{start:%Y%m%d}{today():%Y%m%d}")],
                 [btn("↩️ Бошқа кундан бошлаш", do, shop, pid, f"own{start:%Y%m}")]]
    await show(c, f"{title}\n\n{head}", cal.grid(
        cal.day_of(month) if month else (low if prefix != "own" else today()), pick,
        lambda text, m: btn(text, do, shop, pid, f"{prefix}{m:%Y%m}"), low, *extra, [back]))


async def send_pdf(event, data: bytes, name: str) -> None:
    m = event if isinstance(event, Message) else event.message
    # Har safar yangi nom: telefon eski nusxani (ba'zan chala yuklanganini) ochib qo'ymasin.
    stem, ext = name.rsplit(".", 1)
    await m.answer_document(BufferedInputFile(data, f"{stem}-{local(now()):%H%M%S}.{ext}"))
    if isinstance(event, CallbackQuery):
        await event.answer()


def period_kb(do: str, shop: int, pid: int, back):
    return kb(*[[btn(t, do, shop, pid, k)] for k, t in PERIODS.items()],
              [btn("📅 Санани танлаш", do, shop, pid, "own")], [back])


async def send_akt(event, shop, p, dates, for_partner: bool) -> None:
    s, start, end = dates
    st = await R.statement(s, p, start, end)
    word = ledger.balance_for_partner if for_partner else ledger.balance_for_shop
    do, shop_id, back = ("cakf", 0, btn("⬅️ Орқага", "cl", id=p.id)) if for_partner else (
        "akf", shop.id, btn("⬅️ Орқага", "p", shop.id, p.id))
    dates_ = f"{start:%Y%m%d}{end:%Y%m%d}"
    await show(
        event,
        f"📊 <b>Солиштирма далолатнома</b>, {esc(shop.name if for_partner else p.name)}\n"
        f"{start:%d.%m.%Y} – {end:%d.%m.%Y}\n\nБошида: {amount(word(st.opening))}\n\n"
        f"Дўкон берди:\n<b>{fmt_som(st.given)}</b>\n\nДўкон олди:\n<b>{fmt_som(st.taken)}</b>\n\n"
        f"Охирида: {amount(word(st.closing))}\n\nҲужжатлар: {len(st.docs)}",
        kb([btn("📥 PDF", do, shop_id, p.id, f"p{dates_}")],
           [btn("📗 Excel", do, shop_id, p.id, f"x{dates_}")], [back]))


async def target(s, user, client: bool, shop_id: int, pid: int):
    if client:
        return await require_partner(s, user, pid)
    shop, _ = await require_member(s, user, shop_id)
    return shop, await shop_partner(s, shop.id, pid)


SIDES = {1: sides.CUSTOMER, 2: sides.SUPPLIER}  # hisobot bo'limi, 0 - umumiy


async def report(event, s, user, shop_id: int, code: str, n: int = 0) -> None:
    side = SIDES.get(n, "")
    kinds = sides.KINDS.get(side, tuple(Kind))
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    start, end = R.period(code)
    t = await R.turnover(s, shop.id, start, end)
    out = [f"📈 <b>{REPORTS[side]}</b>\n{esc(shop.name)}\n{start:%d.%m.%Y} – {end:%d.%m.%Y}",
           "\n\n".join(f"{D.SHOP_NAMES[k]}:\n<b>{fmt_som(v)}</b>" for k, v in t.items() if k in kinds and (v or k not in D.ADJUST))]
    for kind, title in ((Kind.sale, "Нима сотилди"), (Kind.purchase, "Нима олинди")):
        if kind not in kinds:
            continue
        top = await R.top_products(s, shop.id, kind, start, end)
        if top:
            out.append(f"<b>{title}:</b>\n\n" + "\n\n".join(
                f"{esc(n)}, {fmt_qty(q, u)}\n<b>{fmt_money(v)} сўм</b>" for n, u, q, v in top))
    for kind, title in ((Kind.sale, "Кимга сотилди"), (Kind.purchase, "Кимдан олинди")):
        if kind not in kinds:
            continue
        top = await R.top_partners(s, shop.id, kind, start, end)
        if top:
            out.append(f"<b>{title}:</b>\n\n" + "\n\n".join(f"👤 {esc(n)}\n<b>{fmt_som(v)}</b>" for n, v in top))
    await show(event, "\n\n".join(out), kb(
        [btn("7 кун", "rep", shop.id, n, "week")],
        [btn("Бугун", "rep", shop.id, n, "day"), btn("Бу ой", "rep", shop.id, n, "month")],
        [btn("Ўтган ой", "rep", shop.id, n, "prev"), btn("Йил бошидан", "rep", shop.id, n, "year")],
        [btn("📅 Санани танлаш", "rep", shop.id, n, "own")],
        [btn("📥 PDF", "repp", shop.id, n, code), btn("📗 Excel", "repx", shop.id, n, code)],
        [btn("💰 Қарзлар", "debt", shop.id, n)],
        [btn("📊 Умумий ҳисобот: сотув ва харид", "rep", shop.id, 0, "month")] if side else [],
        [home_btn(shop.id, side)]))


REPORTS = {sides.CUSTOMER: "Сотув ҳисоботи", sides.SUPPLIER: "Харид ҳисоботи", "": "Умумий ҳисобот"}
DEBTS = {sides.CUSTOMER: "Мижозлар қарзи", sides.SUPPLIER: "Таъминотчилар қарзи", "": "Қарзлар"}


async def debts(event, s, user, shop_id: int, n: int = 0) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    side = SIDES.get(n, "")
    rows = sides.owing(await ledger.shop_balances(s, shop.id), await sides.sides(s, shop.id), side)
    out = [f"💰 <b>{DEBTS[side]}</b>"]
    for title, sign in (("Менга қарздор", 1), ("Мен қарздорман", -1)):
        part = sorted(((b * sign, p) for p, b in rows if b * sign > 0), key=lambda x: -x[0])
        out.append(f"{title}, жами:\n<b>{fmt_som(sum(b for b, _ in part))}</b>\n\n" + "\n\n".join(
            [f"👤 {esc(p.name)}\n<b>{fmt_money(b)}</b>" for b, p in part[:15]]
            + ([f"... яна {len(part) - 15} та"] if len(part) > 15 else [])))
    await show(event, "\n\n".join(out), kb([btn("⬅️ Орқага", "rep", shop.id, n, "month")]))


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "nop"))
    async def nop(c: CallbackQuery):
        await c.answer()

    @r.callback_query(Cb.filter(F.do == "rep"))
    async def rep(c: CallbackQuery, callback_data: Cb, s, user):
        if re.fullmatch(PICK, callback_data.arg):
            shop, _ = await require_member(s, user, callback_data.shop, Perm.reports)
            await pick_dates(c, callback_data, f"📈 <b>{esc(shop.name)}</b>",
                             btn("⬅️ Орқага", "rep", shop.id, callback_data.id, "month"))
            return
        await report(c, s, user, callback_data.shop, callback_data.arg, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "debt"))
    async def debt(c: CallbackQuery, callback_data: Cb, s, user):
        await debts(c, s, user, callback_data.shop, callback_data.id)

    @r.callback_query(Cb.filter(F.do.in_({"ak", "cak"})))
    async def akt(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        client = callback_data.do == "cak"
        shop, p = await target(s, user, client, callback_data.shop, callback_data.id)
        back = btn("⬅️ Орқага", "cl", id=p.id) if client else btn("⬅️ Орқага", "p", shop.id, p.id)
        if not callback_data.arg:
            await state.clear()
            await show(c, f"📊 Солиштирма далолатнома: {esc(shop.name if client else p.name)}\nДаврни танланг:",
                       period_kb(callback_data.do, callback_data.shop, p.id, back))
        elif re.fullmatch(PICK, callback_data.arg):
            await pick_dates(c, callback_data, f"📊 <b>{esc(shop.name if client else p.name)}</b>", back)
        else:
            await send_akt(c, shop, p, (s, *R.period(callback_data.arg)), client)

    @r.callback_query(Cb.filter(F.do.in_({"akf", "cakf"}) & F.arg.regexp(r"^[px][0-9]{16}$")))
    async def akt_file(c: CallbackQuery, callback_data: Cb, s, user):
        client = callback_data.do == "cakf"
        shop, p = await target(s, user, client, callback_data.shop, callback_data.id)
        a = callback_data.arg
        start, end = R.period(a[1:])
        st = await R.statement(s, p, start, end)
        await lock_shop(s, shop.id)
        number = await numbers.act(s, p, start, end)
        await s.commit()
        name = f"{number}-{start:%Y%m%d}-{end:%Y%m%d}"
        if a[0] == "p":
            await send_pdf(c, await asyncio.to_thread(pdf.akt, shop, p, st, number), f"{name}.pdf")
        else:
            await send_pdf(c, await asyncio.to_thread(xlsx.statement, shop, p, st, client, number), f"{name}.xlsx")

    @r.callback_query(Cb.filter(F.do.in_({"repp", "repx"})))
    async def report_file(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.reports)
        start, end = R.period(callback_data.arg)
        kinds = sides.KINDS.get(SIDES.get(callback_data.id, ""), tuple(Kind))
        docs = await R.deals(s, shop.id, start, end, kinds)
        make_, ext = (pdf.deals, "pdf") if callback_data.do == "repp" else (xlsx.deals, "xlsx")
        await send_pdf(c, await asyncio.to_thread(make_, shop, start, end, docs, kinds),
                       f"hisobot-{start:%Y%m%d}-{end:%Y%m%d}.{ext}")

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
        await send_pdf(c, data, f"{doc.number}.pdf")

    return r


