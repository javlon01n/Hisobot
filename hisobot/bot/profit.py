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
from ..access import Perm, require_member, shop_document
from ..config import local
from ..money import InputError, fmt_qty, fmt_som, parse_money
from ..paid import Summary, summary
from .stats import PICK, pick_dates, send_pdf
from .ui import PAGE, Cb, btn, esc, kb, page_row, show

SHOWN = 12
LOTS = 5


class Cost(StatesGroup):
    price = State()
    old = State()
    parts = State()


def total_text(t: P.Total) -> str:
    out = (f"Сотув: <b>{fmt_som(t.revenue)}</b>\nТаннарх: <b>{fmt_som(t.cost)}</b>\n"
           f"{'💹 Фойда' if t.profit >= 0 else '🔻 Зарар'}: <b>{fmt_som(abs(t.profit))}</b>")
    if t.unknown:
        out += f"\n\n⚠️ Таннархи номаълум сотув: <b>{fmt_som(t.unknown)}</b>\nУ фойдага қўшилмаган."
    return out


def loss(v: int) -> str:
    """Manfiy summa «−» bilan."""
    return f"{'−' if v < 0 else ''}{fmt_som(abs(v))}"


def summary_text(x: Summary) -> str:
    out = [f"🛒 <b>Сотув</b>\nЖами: <b>{fmt_som(x.sales)}</b>\n✅ Олинган пул: <b>{loss(x.got)}</b>\n"
           f"⏳ Қарзда: <b>{loss(x.debt)}</b>"]
    if x.ready:
        out.append(f"📦 Таннарх: <b>{fmt_som(x.known.cost)}</b>")
        out.append(f"💹 <b>Фойда</b>\n✅ Олинган пулдан: <b>{loss(x.gain_got)}</b>\n"
                   f"⏳ Қарздаги: <b>{loss(x.gain_debt)}</b>\nЖами фойда: <b>{loss(x.gain)}</b>")
    if x.spent:
        out.append(f"💸 Харажатлар: <b>{fmt_som(x.spent_total)}</b>\n"
                   + "\n".join(f"▫️ {esc(k)}: {fmt_som(v)}" for k, v in x.spent))
    if x.ready:
        out.append(f"{'💰 Соф фойда' if x.net >= 0 else '🔻 Соф зарар'}: <b>{fmt_som(abs(x.net))}</b>")
    else:
        out.append("💰 Соф фойда: <b>ҳали ҳисоблаб бўлмайди</b>")
    if x.known.unknown:
        out.append(f"⚠️ {fmt_som(x.known.unknown)} сотувнинг таннархи йўқ, у фойдага қўшилмаган.\n"
                   "Сабаби: товар партияга боғланмаган ёки партия келмасдан олдин сотилган. "
                   "Пастдаги «🔗» тугмасида белгиланг.")
    return "\n\n".join(out)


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
           summary_text(await summary(s, shop.id, start, end, b))]
    for p, t in rows[:SHOWN]:
        money = (f"таннархи номаълум, сотув {fmt_som(t.unknown)}" if t.unknown and not t.revenue else
                 f"{fmt_som(t.revenue)} − {fmt_som(t.cost)}\n"
                 f"{'Фойда' if t.profit >= 0 else 'Зарар'}: <b>{fmt_som(abs(t.profit))}</b>")
        out.append(f"▫️ {esc(p.name)}, {fmt_qty(t.qty, p.unit) if t.qty >= 0 else '−' + fmt_qty(-t.qty, p.unit)}\n{money}")
    if len(rows) > SHOWN:
        out.append(f"... яна {len(rows) - SHOWN} та товар, тўлиғи PDF ва Excelда")
    unknown = [p for p, t in rows if t.unknown][:5]
    await show(event, "\n\n".join(out), kb(
        *[[btn(f"🔗 {p.name}: таннархи", "prod", shop.id, p.id)] for p in unknown],
        [btn("7 кун", "prof", shop.id, arg="week")],
        [btn("Бугун", "prof", shop.id, arg="day"), btn("Бу ой", "prof", shop.id, arg="month")],
        [btn("Ўтган ой", "prof", shop.id, arg="prev"), btn("Йил бошидан", "prof", shop.id, arg="year")],
        [btn("📅 Санани танлаш", "prof", shop.id, arg="own")],
        [btn("📥 PDF", "profp", shop.id, arg=code), btn("📗 Excel", "profx", shop.id, arg=code)],
        [btn("💸 Харажатлар", "exp", shop.id)],
        [btn("🧺 Партиялар", "lots", shop.id)],
        [btn("📦 Товарлар: қолдиқ ва таннарх", "stock", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


def cost_text(b: P.Book, p) -> str:
    c = b.unit_cost(p.id)
    if c is not None:
        return f"Таннарх: 1 {p.unit} = <b>{fmt_som(c)}</b>"
    if b.lots_of(p.id):
        return "Фойда партия бўйича ҳисобланади"
    return "Таннарх: <b>номаълум</b> ⚠️"


def source_names(b: P.Book, pid: int) -> str:
    return ", ".join(sorted(f"«{esc(b.products[x].name)}»" for x in b.sources[pid]))


def stock_text(b: P.Book, p) -> str:
    if p.id in b.sources:
        return f"🔗 {source_names(b, p.id)} дан олинади"
    if not b.lots_of(p.id, False):
        return "Қолдиқ: харид ёзилмаган"
    over = sum(x.qty for x in b.waiting if x.product_id == p.id and b.products[x.product_id].unit == p.unit)
    lots = b.lots_of(p.id)
    if over and not lots:
        return f"Қолдиқ: ⚠️ ёзилган хариддан {fmt_qty(over, p.unit)} кўп сотилган"
    if any(not x.by_weight for x in lots):
        return f"Очиқ партиялар: <b>{len(lots)}</b>"
    return f"Қолдиқ: <b>{fmt_qty(sum(x.left_qty for x in lots), p.unit)}</b>"


def lot_name(b: P.Book, x: P.Lot) -> str:
    return f"{b.products[x.product_id].name}, {fmt_qty(x.qty, x.unit)}"


def came(x: P.Lot) -> str:
    at = local(x.at)
    return f"{at:%d.%m.%Y %H:%M}" if at.date() == x.day else f"{x.day:%d.%m.%Y}"


def lot_text(b: P.Book, x: P.Lot) -> str:
    """Olindi, sotildi, qoldi, foyda."""
    out = [f"📦 <b>{esc(lot_name(b, x))}</b>", f"{came(x)}, {'🟢 очиқ' if x.open else '✅ тугаган'}",
           f"Олинди: <b>{fmt_som(x.cost)}</b>", f"Сотилди: <b>{fmt_som(x.sold)}</b>"]
    if x.profit >= 0:
        out.append(f"💹 {'Ҳозирча фойда' if x.open else 'Фойда'}: <b>{fmt_som(x.profit)}</b>")
    elif x.open:
        out.append(f"⏳ Пулини қоплашга яна: <b>{fmt_som(-x.profit)}</b>")
    else:
        out.append(f"🔻 Зарар: <b>{fmt_som(-x.profit)}</b>")
    if x.by_weight and x.open:
        out.append(f"Қолди: <b>{fmt_qty(x.left_qty, x.unit)}</b>")
    return "\n".join(out)


async def lot_list(event, s, user, shop_id: int, page: int, done: bool) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    b = await P.book(s, shop.id)
    rows = [x for x in reversed(b.lots) if x.open != done]
    part = rows[page * LOTS:(page + 1) * LOTS]
    body = "\n\n".join(lot_text(b, x) for x in part)
    empty = "Ҳали йўқ." if done else "Очиқ партия йўқ. «📥 Харид бўлими»да харид ёзсангиз, шу ерда чиқади."
    arg = "done" if done else ""
    await show(event, f"🧺 <b>{'Тугаган' if done else 'Очиқ'} партиялар</b> ({len(rows)})\n\n{body or empty}", kb(
        *[[btn(f"📦 {lot_name(b, x)}", "lot", shop.id, x.doc_id, str(x.product_id))] for x in part],
        page_row("lots", shop.id, page, len(rows), LOTS, arg),
        [btn("🟢 Очиқ партиялар", "lots", shop.id)] if done else [btn("✅ Тугаган партиялар", "lots", shop.id, arg="done")],
        [btn("💹 Соф фойда", "prof", shop.id, arg="month")], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


async def lot_card(event, s, user, shop_id: int, doc_id: int, pid: int) -> None:
    shop, _ = await require_member(s, user, shop_id, Perm.reports)
    b, x = await P.find_lot(s, shop.id, doc_id, pid)
    parts = "\n".join(f"▫️ {esc(b.products[k].name)}: {fmt_qty(max(q, 0), b.products[k].unit)} = {fmt_som(max(v, 0))}"
                      for k, (q, v) in sorted(x.parts.items(), key=lambda i: -i[1][1])[:20])
    early = (doc_id, pid) in b.early
    hint = f"\n\n🕐 {x.day:%d.%m.%Y} куни бошидан сотилгани ҳисобланади." if early else ""
    if len(b.rivals(x)) and x.open:
        hint += "\n\n🧺 Бошқа очиқ партия ҳам бор: сотувда қайси биридан экани сўралади."
    await show(event, f"{lot_text(b, x)}\n\n<b>Нима сотилди:</b>\n{parts or 'Ҳали сотув йўқ.'}{hint}", kb(
        [btn("🔗 Шундан чиқадиган товарлар", "lpart", shop.id, doc_id, f"{pid}")],
        [btn("✅ Партия тугади, ёпиш", "lclose", shop.id, doc_id, str(pid))] if not x.closed and x.open else [],
        [btn("↩️ Қайта очиш", "lopen", shop.id, doc_id, str(pid))] if x.closed else [],
        [btn("🕐 Партиядан олдин сотилганларни чиқариш", "learly", shop.id, doc_id, str(pid))] if early else [],
        [btn("📄 Харид ҳужжати", "d", shop.id, doc_id)],
        [btn("🧺 Партиялар", "lots", shop.id)], [btn("🏠 Бош саҳифа", "sh", shop.id)]))


def part_rows(b, pid: int):
    """Shu tovardan chiqishi mumkin bo'lganlar."""
    return sorted((p for p in b.products.values() if p.id != pid and not b.is_source(p.id)
                   and not b.bought(p.id) or pid in b.sources.get(p.id, ())), key=lambda p: p.name.casefold())[:60]


async def ask_parts(event, s, shop_id: int, doc_id: int, pid: int) -> None:
    """Xariddan keyin: bundan nima sotiladi?"""
    b, x = await P.find_lot(s, shop_id, doc_id, pid)
    name = b.products[x.product_id].name
    rows = part_rows(b, pid)
    on = [p for p in rows if pid in b.sources.get(p.id, ())]
    await show(event, f"📦 <b>{esc(name)}</b>\n\n<b>Бундан нима сотасиз?</b>\n"
                      "Майдалаб сотсангиз, чиқадиган товарларни белгиланг ёки янгисини ёзинг. "
                      "Шунда соф фойда ўзи ҳисобланади.", kb(
        *[[btn(f"{'✅' if p in on else '⬜️'} {p.name}", "wpart", shop_id, doc_id, f"{pid}-{p.id}")] for p in rows],
        [btn("✏️ Янги товар ёзиш", "wnew", shop_id, doc_id, str(pid))],
        [btn("✅ Тайёр", "wok", shop_id, doc_id, str(pid)) if on
         else btn("📦 Майдаламайман, ўзини сотаман", "wself", shop_id, doc_id, str(pid))]))


async def after_purchase(event, s, shop_id: int, doc) -> bool:
    left = await P.undecided(s, shop_id, doc)
    if left:
        await ask_parts(event, s, shop_id, doc.id, left[0])
    return bool(left)


async def product_card(event, s, user, shop_id: int, pid: int) -> None:
    shop, m = await require_member(s, user, shop_id, Perm.reports)
    p = await D.product(s, shop.id, pid)
    b = await P.book(s, shop.id)
    if p.id in b.manual:
        how = "қўлда ёзилган"
    elif p.id in b.sources:
        how = f"{source_names(b, p.id)} партияси нархи"
    else:
        how = "шу товар партияси нархи"
    old = [y for y in b.waiting if y.product_id == p.id]
    await show(event, f"📦 <b>{esc(p.name)}</b>\n\n{stock_text(b, p)}\n\n{cost_text(b, p)}\n<i>Қаердан: {how}</i>\n\n"
                      + (f"💵 Партияга ёзилмасдан сотилган: <b>{fmt_som(sum(y.revenue for y in old))}</b>\n"
                         f"Олинган нархи (1 {p.unit}): <b>{fmt_som(b.old_cost[p.id]) if p.id in b.old_cost else 'ёзилмаган'}</b>\n\n"
                         if old else "") +
                      "Бутун олиб, майдалаб сотсангиз (масалан мол олиб, лаҳм сотсангиз), "
                      "«Бошқа товардан» ни босиб, олинган товарни танланг.", kb(
        [btn("🔗 Бошқа товардан олинади", "psrc", shop.id, p.id)],
        [btn("✏️ Таннархни ўзим ёзаман", "pcost", shop.id, p.id)],
        [btn("💵 Қанчага олганимни ёзиш", "pold", shop.id, p.id)] if old else [],
        [btn("🔄 Ўз харидидан ҳисобланг", "pauto", shop.id, p.id)] if p.id in b.manual or p.id in b.sources else [],
        [btn(f"📏 Ўлчови: {p.unit}, ўзгартириш", "punit", shop.id, p.id)],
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
        data = await asyncio.to_thread(make_, shop, start, end, b.by_product(start, end),
                                       await summary(s, shop.id, start, end, b))
        await send_pdf(c, data, f"foyda-{start:%Y%m%d}-{end:%Y%m%d}.{ext}")

    @r.callback_query(Cb.filter(F.do == "lots"))
    async def lots(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await lot_list(c, s, user, callback_data.shop, max(callback_data.id, 0), callback_data.arg == "done")

    lot_arg = F.arg.regexp(r"^[0-9]{1,12}$")

    @r.callback_query(Cb.filter((F.do == "lot") & lot_arg))
    async def lot(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        await lot_card(c, s, user, callback_data.shop, callback_data.id, int(callback_data.arg))

    @r.callback_query(Cb.filter((F.do == "lclose") & lot_arg))
    async def ask_close(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        b, x = await P.find_lot(s, shop.id, callback_data.id, int(callback_data.arg))
        newer = [y for y in b.rivals(x) if b.lots.index(y) > b.lots.index(x)][:3]
        await show(c, f"{lot_text(b, x)}\n\n<b>Партия тугадими?</b>\nЁпилгач, кейинги сотувлар кейинги партияга ёзилади. "
                      + ("Қопланмай қолган пул зарар бўлиб ёзилади." if x.left_cost else "")
                      + ("\n\nЯнгиси келганда тугаган бўлса, ўшани босинг: ундан кейинги сотувлар янгисига ўтади." if newer else ""), kb(
            *[[btn(f"🕐 {came(y)} да тугаган", "lclose3", shop.id, x.doc_id, f"{callback_data.arg}-{y.doc_id}")] for y in newer],
            [btn("✅ Ҳозир тугади", "lclose2", shop.id, x.doc_id, callback_data.arg)],
            [btn("⬅️ Йўқ", "lot", shop.id, x.doc_id, callback_data.arg)]))

    @r.callback_query(Cb.filter(F.do.in_({"lclose2", "lopen"}) & lot_arg))
    async def close(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid = int(callback_data.arg)
        await P.set_closed(s, user, shop, callback_data.id, pid, callback_data.do == "lclose2")
        await s.commit()
        await lot_card(c, s, user, shop.id, callback_data.id, pid)

    @r.callback_query(Cb.filter((F.do == "lclose3") & F.arg.regexp(r"^[0-9]{1,12}-[0-9]{1,12}$")))
    async def close_at(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid, newer = (int(x) for x in callback_data.arg.split("-"))
        await P.set_closed(s, user, shop, callback_data.id, pid, True, newer)
        await s.commit()
        await lot_card(c, s, user, shop.id, callback_data.id, pid)

    @r.callback_query(Cb.filter((F.do == "learly") & lot_arg))
    async def early(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid = int(callback_data.arg)
        await P.drop_early(s, user, shop, callback_data.id, pid)
        await s.commit()
        await lot_card(c, s, user, shop.id, callback_data.id, pid)

    @r.callback_query(Cb.filter((F.do == "lpart") & F.arg.regexp(r"^[0-9]{1,12}(-[0-9]{1,12})?$")))
    async def parts(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid, _, pressed = callback_data.arg.partition("-")
        pid = int(pid)
        b, x = await P.find_lot(s, shop.id, callback_data.id, pid)
        if pressed:
            n = int(pressed)
            await P.set_source(s, user, shop, n, pid, pid not in b.sources.get(n, ()))
            await s.commit()
            b = await P.book(s, shop.id)
        rows = part_rows(b, pid)
        await show(c, f"📦 <b>{esc(lot_name(b, x))}</b>\n\nШу партияни майдалаб нималар сотасиз? Уларни босиб белгиланг. "
                      "Янги товар бўлса, аввал сотувда ёзинг." + ("" if rows else "\n\nҲали белгилайдиган товар йўқ."), kb(
            *[[btn(f"{'✅' if pid in b.sources.get(p.id, ()) else '⬜️'} {p.name}", "lpart", shop.id, x.doc_id, f"{pid}-{p.id}")]
              for p in rows], [btn("⬅️ Тайёр", "lot", shop.id, x.doc_id, str(pid))]))

    # --- xariddan keyingi savol ---
    @r.callback_query(Cb.filter((F.do == "wpart") & F.arg.regexp(r"^[0-9]{1,12}-[0-9]{1,12}$")))
    async def w_part(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid, n = map(int, callback_data.arg.split("-"))
        b, _ = await P.find_lot(s, shop.id, callback_data.id, pid)
        await P.set_source(s, user, shop, n, pid, pid not in b.sources.get(n, ()))
        await s.commit()
        await ask_parts(c, s, shop.id, callback_data.id, pid)

    @r.callback_query(Cb.filter((F.do == "wnew") & lot_arg))
    async def w_new(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid = int(callback_data.arg)
        b, x = await P.find_lot(s, shop.id, callback_data.id, pid)
        await state.clear()
        await state.set_state(Cost.parts)
        await state.update_data(shop=shop.id, doc=x.doc_id, pid=pid)
        await show(c, f"📦 <b>{esc(b.products[pid].name)}</b>\n\nБундан чиқадиган товарларни вергул билан ёзинг.\n"
                      "Масалан: лаҳм гўшт, қовурға, калла\n\nУлар килограммда сотилади деб ёзилади.",
                   kb([btn("⬅️ Орқага", "wback", shop.id, x.doc_id, str(pid))]))

    @r.message(Cost.parts, F.text)
    async def w_names(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        names = [D.clean_name(x, 60) for x in re.split(r"[,;\n]", m.text) if x.strip()][:20]
        if not names or any(re.search(r"\d", x) or not re.search(r"[^\W\d]", x) for x in names):
            raise InputError("Фақат товар номларини ёзинг, нарх ва сонсиз. Масалан: лаҳм гўшт, калла")
        await P.find_lot(s, shop.id, d["doc"], d["pid"])
        have = {p.name.casefold(): p for p in await D.products(s, shop.id)}
        for x in names:
            p = have.get(x.casefold()) or await D.add_product(s, user, shop, x, "кг")
            have[x.casefold()] = p
            await P.set_source(s, user, shop, p.id, d["pid"], True)
        await s.commit()
        await state.clear()
        await ask_parts(m, s, shop.id, d["doc"], d["pid"])

    @r.callback_query(Cb.filter((F.do == "wback") & lot_arg))
    async def w_back(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        await ask_parts(c, s, shop.id, callback_data.id, int(callback_data.arg))

    @r.callback_query(Cb.filter(F.do.in_({"wok", "wself"}) & lot_arg))
    async def w_done(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        pid = int(callback_data.arg)
        b, x = await P.find_lot(s, shop.id, callback_data.id, pid)
        if callback_data.do == "wself" and not b.is_source(pid):
            # Eski tugma qo'lda yozilgan narxni o'chirib yubormasin.
            if pid in await P.undecided(s, shop.id, await shop_document(s, shop.id, x.doc_id)):
                await P.set_cost(s, user, shop, pid)
                await s.commit()
        if await after_purchase(c, s, shop.id, await shop_document(s, shop.id, x.doc_id)):
            return
        b = await P.book(s, shop.id)
        kids = [p.name for p in part_rows(b, pid) if pid in b.sources.get(p.id, ())]
        await show(c, f"✅ <b>{esc(b.products[pid].name)}</b>\n\n" + ("Шундан сотилади: " + esc(", ".join(kids)) if kids else "Ўзи сотилади."),
                   kb([btn("🧺 Партия", "lot", shop.id, x.doc_id, str(pid))], [btn("🏠 Бош саҳифа", "sh", shop.id)]))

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

    @r.callback_query(Cb.filter(F.do == "pold"))
    async def ask_old(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        p = await D.product(s, shop.id, callback_data.id)
        await state.set_state(Cost.old)
        await state.set_data({"shop": shop.id, "product": p.id})
        await show(c, f"📦 {esc(p.name)}\n\nПартияга ёзилмасдан сотилганини ўзингиз қанчага олгансиз? 1 {p.unit} нархини ёзинг. "
                      "Янги партияга таъсир қилмайди.\nМасалан: 90 000", kb([btn("❌ Бекор қилиш", "prod", shop.id, p.id)]))

    @r.message(Cost.old, F.text)
    async def old_price(m: Message, s, user, state: FSMContext):
        d = await state.get_data()
        shop, _ = await require_member(s, user, d["shop"], Perm.catalog)
        await P.set_old_cost(s, user, shop, d["product"], parse_money(m.text))
        await state.clear()
        await s.commit()
        await product_card(m, s, user, shop.id, d["product"])

    @r.callback_query(Cb.filter(F.do == "psrc"))
    async def source(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        await state.clear()
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        p = await D.product(s, shop.id, callback_data.id)
        if callback_data.arg.isdecimal() and len(callback_data.arg) < 12:
            await P.set_source(s, user, shop, p.id, int(callback_data.arg), True)
            await s.commit()
            await product_card(c, s, user, shop.id, p.id)
            return
        b = await P.book(s, shop.id)
        # Faqat o'zi xarid qilingan tovarlar.
        rows = sorted((x for x in b.products.values() if x.id != p.id  and x.id not in b.sources
                       and b.bought(x.id)), key=lambda x: x.name.casefold())[:40]
        head = (f"📦 {esc(p.name)}\n\nУ қайси олинган товардан чиқади?" if rows else
                f"📦 {esc(p.name)}\n\nҲали бошқа товар хариди йўқ. Аввал «📥 Харид бўлими»да харид ёзинг.")
        await show(c, head, kb(*[[btn(("✅ " if x.id in b.sources.get(p.id, ()) else "") + x.name, "psrc", shop.id, p.id, str(x.id))] for x in rows],
                               [btn("⬅️ Орқага", "prod", shop.id, p.id)]))

    @r.callback_query(Cb.filter(F.do == "punit"))
    async def unit(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        p = await D.product(s, shop.id, callback_data.id)
        if callback_data.arg:
            await D.set_unit(s, user, shop, p.id, callback_data.arg)
            await s.commit()
            await product_card(c, s, user, shop.id, p.id)
            return
        await show(c, f"📦 <b>{esc(p.name)}</b>\n\nНимада ўлчанади? Ҳозир: {p.unit}\n\n"
                      "Бутун мол, қўй каби бошлаб олинган товар учун «бош» ни танланг. Олдинги ёзувларда ҳам тўғриланади, сони ва суммаси ўзгармайди. "
                      "Шунда уни килолаб сотсангиз ҳам фойда тўғри чиқади.", kb(
            *[[btn(u, "punit", shop.id, p.id, u)] for u in D.UNITS], [btn("⬅️ Орқага", "prod", shop.id, p.id)]))

    @r.callback_query(Cb.filter(F.do == "pauto"))
    async def auto(c: CallbackQuery, callback_data: Cb, s, user):
        shop, _ = await require_member(s, user, callback_data.shop, Perm.catalog)
        await P.set_cost(s, user, shop, callback_data.id)
        await s.commit()
        await product_card(c, s, user, shop.id, callback_data.id)

    return r
