"""Sof foyda, tovar qoldig'i va tannarx."""
import asyncio
import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from .. import documents as D
from .. import pdf, xlsx
from .. import profit as P
from .. import reports as R
from ..access import Perm, require_member
from ..money import fmt_qty, fmt_som, parse_money
from .stats import PICK, pick_dates, send_pdf
from .ui import PAGE, Cb, btn, esc, kb, page_row, show

NOTE = "Ижара, иш ҳақи каби харажатлар айрилмаган."
SHOWN = 12


class Cost(StatesGroup):
    price = State()


def total_text(t: P.Total) -> str:
    out = (f"Сотув: <b>{fmt_som(t.revenue)}</b>\nТаннарх: <b>{fmt_som(t.cost)}</b>\n"
           f"{'💹 Соф фойда' if t.profit >= 0 else '🔻 Зарар'}: <b>{fmt_som(abs(t.profit))}</b>")
    if t.unknown:
        out += f"\n\n⚠️ Таннархи номаълум сотув: <b>{fmt_som(t.unknown)}</b>\nУ фойдага қўшилмаган."
    return out


def doc_profit(b: P.Book, doc) -> str:
    if doc.cancelled_at:
        return ""
    t = b.total(doc_id=doc.id)
    if not t.qty and not t.revenue and not t.unknown:
        return ""
    return "\n\n" + total_text(t) + "\n<i>Фойдани ҳамкор кўрмайди.</i>"


async def screen(event, s, user, shop_id: int, code: str) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    start, end = R.period(code)
    b = await P.book(s, shop.id)
    rows = b.by_product(start, end)
    out = [f"💹 <b>Соф фойда</b>\n{esc(shop.name)}\n{start:%d.%m.%Y} – {end:%d.%m.%Y}",
           total_text(b.total(start, end)) + f"\n\n<i>{NOTE}</i>"]
    for p, t in rows[:SHOWN]:
        money = (f"таннархи номаълум, сотув {fmt_som(t.unknown)}" if t.unknown and not t.revenue else
                 f"{fmt_som(t.revenue)} − {fmt_som(t.cost)}\n"
                 f"{'Фойда' if t.profit >= 0 else 'Зарар'}: <b>{fmt_som(abs(t.profit))}</b>")
        out.append(f"▫️ {esc(p.name)}, {fmt_qty(t.qty, p.unit) if t.qty >= 0 else '−' + fmt_qty(-t.qty, p.unit)}\n{money}")
    if len(rows) > SHOWN:
        out.append(f"... яна {len(rows) - SHOWN} та товар, тўлиғи PDF ва Excelда")
    await show(event, "\n\n".join(out), kb(
        [btn("7 кун", "prof", shop.id, arg="week")],
        [btn("Бугун", "prof", shop.id, arg="day"), btn("Бу ой", "prof", shop.id, arg="month")],
        [btn("Ўтган ой", "prof", shop.id, arg="prev"), btn("Йил бошидан", "prof", shop.id, arg="year")],
        [btn("📅 Санани танлаш", "prof", shop.id, arg="own")],
        [btn("📥 PDF", "profp", shop.id, arg=code), btn("📗 Excel", "profx", shop.id, arg=code)],
        [btn("📦 Товарлар: қолдиқ ва таннарх", "stock", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


def cost_text(b: P.Book, p) -> str:
    c = b.unit_cost(p.id)
    return f"Таннарх: 1 {p.unit} = <b>{fmt_som(c)}</b>" if c is not None else "Таннарх: <b>номаълум</b> ⚠️"


def stock_text(b: P.Book, p) -> str:
    if b.root(p.id) != p.id:
        return f"🔗 «{esc(b.products[b.root(p.id)].name)}» дан олинади"
    pool = b.pools.get(p.id)
    if not pool or not pool.rate:
        return "Қолдиқ: харид ёзилмаган"
    if pool.qty < 0:
        return f"Қолдиқ: ⚠️ ёзилган хариддан {fmt_qty(-pool.qty, p.unit)} кўп сотилган"
    return f"Қолдиқ: <b>{fmt_qty(pool.qty, p.unit)}</b>"


async def product_card(event, s, user, shop_id: int, pid: int) -> None:
    shop, m = await require_member(s, user, shop_id, Perm.reports)
    p = await D.product(s, shop.id, pid)
    b = await P.book(s, shop.id)
    if p.id in b.manual:
        how = "қўлда ёзилган"
    elif p.id in b.sources:
        how = f"«{esc(b.products[b.sources[p.id]].name)}» хариди ўртача нархи"
    else:
        how = "шу товар хариди ўртача нархи"
    await show(event, f"📦 <b>{esc(p.name)}</b>\n\n{stock_text(b, p)}\n\n{cost_text(b, p)}\n<i>Қаердан: {how}</i>\n\n"
                      "Бутун олиб, майдалаб сотсангиз (масалан мол олиб, лаҳм сотсангиз), "
                      "«Бошқа товардан» ни босиб, олинган товарни танланг.", kb(
        [btn("🔗 Бошқа товардан олинади", "psrc", shop.id, p.id)],
        [btn("✏️ Таннархни ўзим ёзаман", "pcost", shop.id, p.id)],
        [btn("🔄 Ўз харидидан ҳисобланг", "pauto", shop.id, p.id)] if p.id in b.manual or p.id in b.sources else [],
        [btn("📦 Товарлар", "stock", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


def make() -> Router:
    r = Router()

    @r.callback_query(Cb.filter(F.do == "prof"))
    async def open_(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        if re.fullmatch(PICK, callback_data.arg):
            shop, _ = await require_member(s, user, callback_data.shop, Perm.reports)
            await pick_dates(c, callback_data, "💹 <b>Соф фойда</b>", btn("⬅️ Орқага", "prof", shop.id, arg="month"))
            return
        await screen(c, s, user, callback_data.shop, callback_data.arg)

    @r.callback_query(Cb.filter(F.do.in_({"profp", "profx"})))
    async def file(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.reports)
        start, end = R.period(callback_data.arg)
        b = await P.book(s, shop.id)
        make_, ext = (pdf.profit, "pdf") if callback_data.do == "profp" else (xlsx.profit, "xlsx")
        data = await asyncio.to_thread(make_, shop, start, end, b.by_product(start, end), b.total(start, end))
        await send_pdf(c, data, f"foyda-{start:%Y%m%d}-{end:%Y%m%d}.{ext}")

    @r.callback_query(Cb.filter(F.do == "stock"))
    async def stock(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop, Perm.reports)
        b = await P.book(s, shop.id)
        rows, page = sorted(b.products.values(), key=lambda p: p.name.casefold()), max(callback_data.id, 0)
        part = rows[page * PAGE:(page + 1) * PAGE]
        body = "\n\n".join(f"▫️ <b>{esc(p.name)}</b>\n{stock_text(b, p)}\n{cost_text(b, p)}" for p in part)
        await show(c, f"📦 <b>Товарлар</b> ({len(rows)})\n\n{body or 'Ҳали товар йўқ.'}", kb(
            *[[btn(f"📦 {p.name}", "prod", shop.id, p.id)] for p in part], page_row("stock", shop.id, page, len(rows)),
            [btn("💹 Соф фойда", "prof", shop.id, arg="month")], [btn("🏠 Бош саҳифа", "sh", shop.id)]))

    @r.callback_query(Cb.filter(F.do == "prod"))
    async def one(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await product_card(c, s, user, callback_data.shop, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "pcost"))
    async def ask(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        p = await D.product(s, shop.id, callback_data.id)
        await state.set_state(Cost.price)
        await state.set_data({"shop": shop.id, "product": p.id})
        await show(c, f"📦 {esc(p.name)}\n\n1 {p.unit} сизга қанчага тушади? Суммани ёзинг.\nМасалан: 90 000",
                   kb([btn("❌ Бекор қилиш", "prod", shop.id, p.id)]))

    @r.message(Cost.price, F.text)
    async def price(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        await P.set_cost(s, user, shop, d["product"], price=parse_money(m.text))
        await state.clear()
        await s.commit()
        await product_card(m, s, user, shop.id, d["product"])

    @r.callback_query(Cb.filter(F.do == "psrc"))
    async def source(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        p = await D.product(s, shop.id, callback_data.id)
        if callback_data.arg.isdecimal() and len(callback_data.arg) < 12:
            await P.set_cost(s, user, shop, p.id, source=int(callback_data.arg))
            await s.commit()
            await product_card(c, s, user, shop.id, p.id)
            return
        b = await P.book(s, shop.id)
        # Faqat o'zi xarid qilingan, o'lchovi bir xil tovarlar.
        rows = sorted((x for x in b.products.values() if x.id != p.id and x.unit == p.unit and x.id not in b.sources
                       and x.id in b.pools and b.pools[x.id].rate), key=lambda x: x.name.casefold())[:40]
        head = (f"📦 {esc(p.name)}\n\nУ қайси олинган товардан чиқади?" if rows else
                f"📦 {esc(p.name)}\n\nҲали ўлчови «{p.unit}» бўлган бошқа товар хариди йўқ. Аввал «📥 Харид бўлими»да харид ёзинг.")
        await show(c, head, kb(*[[btn(x.name, "psrc", shop.id, p.id, str(x.id))] for x in rows],
                               [btn("⬅️ Орқага", "prod", shop.id, p.id)]))

    @r.callback_query(Cb.filter(F.do == "pauto"))
    async def auto(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        await P.set_cost(s, user, shop, callback_data.id)
        await s.commit()
        await product_card(c, s, user, shop.id, callback_data.id)

    return r
