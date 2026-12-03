"""Partiyalar, sof foyda va tovar qoldig'i.

Har bir xarid (masalan 1 qo'y yoki 10 qop un) - alohida partiya. Sotuv eng eski ochiq partiyadan ketadi.
- Partiya kelmasdan oldin sotilgani unga qo'shilmaydi, u eski qoldiq.
- O'lchovi bir xil bo'lsa (kg olib kg sotilsa), tannarx partiyaning bir birlik narxidan.
- O'lchovi har xil bo'lsa (1 dona qo'y olib kg sotilsa), sotuv avval partiya pulini qoplaydi, ortgani foyda.
Partiya yopilganda qoplanmay qolgan pul zarar (chiqindi) bo'lib yoziladi.
Hech narsa saqlanmaydi, har safar hujjatlardan qayta hisoblanadi. Tannarxi noma'lum sotuv foydaga qo'shilmaydi.
"""
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .access import Denied
from .config import local, start_of
from .documents import product
from .models import (
    Document, Kind, Line, LineLot, LotClose, LotEarly, OldStockCost, Product, ProductCost, ProductSource, ReturnSource, Shop, User,
)
from .money import fmt_som
from .shops import audit, lock_shop

GOODS = (Kind.purchase, Kind.sale, Kind.return_in, Kind.return_out)


@dataclass
class Lot:
    doc_id: int
    product_id: int
    unit: str
    day: date
    qty: int
    cost: int
    left_qty: int
    left_cost: int  # hali sotuv bilan qoplanmagan puli
    sold: int = 0
    written: int = 0  # yopilganda zarar yozilgan qismi
    parts: dict[int, list[int]] = field(default_factory=dict)  # tovar -> [miqdor, summa]
    closed: bool = False  # qo'lda yopilgan
    at: datetime | None = None  # xarid yozilgan vaqt
    by_weight: bool = True  # hamma sotuvi o'z o'lchovida

    @property
    def open(self) -> bool:
        return not self.closed and not (self.by_weight and self.left_qty <= 0)

    @property
    def profit(self) -> int:
        """Partiyaning hozirgi natijasi: sotilgani minus olingani."""
        return self.sold - self.cost

    def note(self, pid: int, qty: int, revenue: int) -> None:
        self.sold += revenue
        part = self.parts.setdefault(pid, [0, 0])
        part[0] += qty
        part[1] += revenue

    def share(self, qty: int) -> int:
        return self.left_cost if qty >= self.left_qty else self.left_cost * qty // self.left_qty


@dataclass
class Sold:
    doc_id: int
    day: date
    product_id: int
    qty: int  # qaytarilgan bo'lsa manfiy
    revenue: int
    cost: int | None
    src: int = 0  # puli qaysi savdoniki (0 - botdan tashqari)
    lot: tuple[int, int] | None = None  # tanlangan partiya, (0, 0) - eski qoldiq


@dataclass
class Total:
    qty: int = 0
    revenue: int = 0
    cost: int = 0
    unknown: int = 0  # tannarxi noma'lum sotuv summasi
    unknown_qty: int = 0

    def add(self, x: Sold) -> None:
        self.qty += x.qty
        if x.cost is None:
            self.unknown += x.revenue
            self.unknown_qty += x.qty
        else:
            self.revenue += x.revenue
            self.cost += x.cost

    @property
    def profit(self) -> int:
        return self.revenue - self.cost


@dataclass
class Book:
    products: dict[int, Product]
    sources: dict[int, set[int]]
    manual: dict[int, int]
    lots: list[Lot] = field(default_factory=list)
    sold: list[Sold] = field(default_factory=list)
    waiting: list[Sold] = field(default_factory=list)  # partiyasi yo'q paytda sotilgan (eski qoldiq)
    old_cost: dict[int, int] = field(default_factory=dict)
    early: set[tuple[int, int]] = field(default_factory=set)
    # Sotuv qaysi partiyalardan ketgani: (hujjat, tovar) -> [partiya, yozuv, qaytarilmagan miqdor]
    taken: dict[tuple[int, int], list[list]] = field(default_factory=dict)

    def roots(self, pid: int) -> set[int]:
        return self.sources.get(pid) or {pid}

    def bought(self, pid: int) -> bool:
        return any(x.product_id == pid for x in self.lots)

    def is_source(self, pid: int) -> bool:
        return any(pid in x for x in self.sources.values())

    def rivals(self, lot: Lot) -> list[Lot]:
        """Shu tovarlar chiqadigan boshqa ochiq partiyalar, eskisidan."""
        kin = {r for pid in self.products for r in self.roots(pid) if lot.product_id in self.roots(pid)}
        return [x for x in self.lots if x is not lot and x.open and x.product_id in kin | {lot.product_id}]

    def lots_of(self, pid: int, only_open: bool = True) -> list[Lot]:
        return [x for x in self.lots if x.product_id in self.roots(pid) and (x.open or not only_open)]

    def options(self, pid: int, done: bool = False) -> list[Lot]:
        """Sotuvda tanlasa bo'ladigan partiyalar, eskisidan. `done`: tugaganlari ham."""
        return [] if pid in self.manual else self.lots_of(pid, not done)

    def unit_cost(self, pid: int) -> int | None:
        """Keyingi sotiladigan 1 birlik tannarxi. O'lchovi har xil partiyada birlik narxi bo'lmaydi."""
        if pid in self.manual:
            return self.manual[pid]
        for x in self.lots_of(pid):
            if x.unit == self.products[pid].unit and x.left_qty > 0:
                return x.left_cost * 1000 // x.left_qty
        return None

    def total(self, start: date | None = None, end: date | None = None, doc_id: int | None = None) -> Total:
        t = Total()
        for x in self.period(start, end):
            if doc_id is None or x.doc_id == doc_id:
                t.add(x)
        return t

    def period(self, start: date | None, end: date | None) -> list[Sold]:
        return [x for x in self.sold if (not start or x.day >= start) and (not end or x.day <= end)]

    def by_product(self, start: date, end: date) -> list[tuple[Product, Total]]:
        out: dict[int, Total] = {}
        for x in self.period(start, end):
            out.setdefault(x.product_id, Total()).add(x)
        return sorted(((self.products[k], v) for k, v in out.items()), key=lambda r: -r[1].profit)

    def sale(self, x: Sold) -> None:
        if x.product_id in self.manual:
            x.cost = (self.manual[x.product_id] * x.qty * 2 + 1000) // 2000
            self.sold.append(x)
            return
        lots = [] if x.lot == (0, 0) else self.lots_of(x.product_id)
        chosen = [y for y in self.lots if (y.doc_id, y.product_id) == x.lot and y.product_id in self.roots(x.product_id)]
        lots = chosen or lots
        if not lots:
            self.waiting.append(x)
            return
        lot = lots[0]
        if lot.unit != self.products[x.product_id].unit:
            lot.by_weight = False
            x.cost = min(x.revenue, lot.left_cost)
            lot.left_cost -= x.cost
            lot.note(x.product_id, x.qty, x.revenue)
            self.sold.append(x)
            self.taken.setdefault((x.doc_id, x.product_id), []).append([lot, x, x.qty])
            return
        q = min(x.qty, lot.left_qty) if lot.left_qty > 0 else x.qty
        part = Sold(x.doc_id, x.day, x.product_id, q, x.revenue * q // x.qty, lot.share(q), x.src)
        lot.left_cost -= part.cost
        lot.left_qty -= q
        lot.note(x.product_id, q, part.revenue)
        self.sold.append(part)
        self.taken.setdefault((x.doc_id, x.product_id), []).append([lot, part, q])
        if x.qty > q:  # partiya tugadi, qolgani keyingisidan
            self.sale(Sold(x.doc_id, x.day, x.product_id, x.qty - q, x.revenue - part.revenue, None, x.src))

    def buy(self, lot: Lot) -> None:
        self.lots.append(lot)

    def _back(self, lot: Lot, part: Sold | None, pid: int, qty: int, revenue: int) -> int:
        """Tovar partiyaga qaytdi. Tannarxdan qaytgan qismini beradi."""
        cost = 0
        if not lot.closed:
            if lot.unit == self.products[pid].unit:
                cost = part.cost * qty // part.qty if part else lot.cost * qty // lot.qty
                lot.left_qty += qty
            else:  # avval yozilgan foyda kamayadi, yetmasa partiya puli yana qoplanmagan bo'ladi
                gained = lot.sold - (lot.cost - lot.left_cost)
                cost = min(max(revenue - max(gained, 0), 0), lot.cost - lot.left_cost)
            lot.left_cost += cost
        lot.note(pid, -qty, -revenue)
        return cost

    def customer_return(self, x: Sold, src: int = 0) -> None:
        """Mijoz qaytardi: `x` da miqdor va summa musbat keladi, sotuvga teskari yoziladi."""
        pid, qty, revenue = x.product_id, x.qty, x.revenue

        def write(q: int, value: int, cost: int | None) -> None:
            self.sold.append(Sold(x.doc_id, x.day, pid, -q, -value, None if cost is None else -cost, src))

        if pid in self.manual:
            write(qty, revenue, (self.manual[pid] * qty * 2 + 1000) // 2000)
            return
        for row in reversed(self.taken.get((src, pid), [])):
            lot, part, left = row
            q = min(qty, left)
            if q:
                value = revenue * q // qty
                row[2] -= q
                write(q, value, self._back(lot, part, pid, q, value))
                qty, revenue = qty - q, revenue - value
        for w in self.waiting:  # partiyasi yo'q sotuv qaytdi: kutayotgan sotuv kamayadi
            if qty and (w.doc_id, w.product_id) == (src, pid):
                q = min(qty, w.qty)
                value = min(revenue * q // qty, w.revenue)
                w.qty, w.revenue = w.qty - q, w.revenue - value
                qty, revenue = qty - q, revenue - value
        self.waiting = [w for w in self.waiting if w.qty]
        if qty:
            lots = self.lots_of(pid) or self.lots_of(pid, False)[-1:]
            write(qty, revenue, self._back(lots[0], None, pid, qty, revenue) if lots else None)

    def supplier_return(self, pid: int, qty: int, value: int, src: int = 0) -> None:
        exact = [x for x in self.lots if (x.doc_id, x.product_id) == (src, pid)]
        for lot in exact or reversed(self.lots_of(pid)):
            q = min(qty, max(lot.left_qty, 0))
            v = min(value, lot.left_cost)
            lot.qty, lot.left_qty = lot.qty - q, lot.left_qty - q
            lot.cost, lot.left_cost = lot.cost - v, lot.left_cost - v
            qty, value = qty - q, value - v

    def close(self, doc_id: int, pid: int, day: date) -> None:
        for lot in self.lots:
            if (lot.doc_id, lot.product_id) == (doc_id, pid) and not lot.closed:
                lot.closed = True
                if lot.left_cost:
                    lot.written = lot.left_cost
                    self.sold.append(Sold(0, day, pid, 0, 0, lot.left_cost))


async def book(s: AsyncSession, shop_id: int) -> Book:
    goods = {p.id: p for p in await s.scalars(select(Product).where(Product.shop_id == shop_id))}
    mine = select(Product.id).where(Product.shop_id == shop_id)
    rules = list(await s.scalars(select(ProductCost).where(ProductCost.product_id.in_(mine))))
    closes = list(await s.scalars(select(LotClose).where(LotClose.product_id.in_(mine))))
    b = Book(goods, {r.product_id: {r.source_id} for r in rules if r.source_id},
             {r.product_id: r.price for r in rules if r.price is not None})
    for r in await s.scalars(select(ProductSource).where(ProductSource.product_id.in_(mine))):
        b.sources.setdefault(r.product_id, set()).add(r.source_id)
    b.old_cost = {r.product_id: r.price for r in await s.scalars(
        select(OldStockCost).where(OldStockCost.product_id.in_(mine)))}
    b.early = {(r.document_id, r.product_id) for r in await s.scalars(
        select(LotEarly).where(LotEarly.product_id.in_(mine)))}
    rows = (await s.execute(
        select(Document.id, Document.kind, Document.doc_date, Document.created_at, Document.total,
               Line.product_id, Line.qty, Line.total)
        .join(Line, Line.document_id == Document.id)
        .where(Document.shop_id == shop_id, Document.cancelled_at.is_(None), Document.kind.in_(GOODS))
        .order_by(Document.id, Line.id))).all()
    subs: dict[int, int] = {}
    for doc, *_, total in rows:
        subs[doc] = subs.get(doc, 0) + total
    links = {(r.document_id, r.n): r.source_id for r in await s.scalars(
        select(ReturnSource).join(Document, Document.id == ReturnSource.document_id).where(Document.shop_id == shop_id))}
    picked = {(r.document_id, r.n): (r.lot_doc, r.lot_product) for r in await s.scalars(
        select(LineLot).join(Document, Document.id == LineLot.document_id).where(Document.shop_id == shop_id))}
    events, run, lots, index, chosen = [], {}, {}, {}, []
    for doc, kind, day, at, doc_total, pid, qty, total in rows:
        # Chegirma qatorlarga bo'linadi, tiyinigacha yo'qolmaydi.
        before, n = run.get(doc, 0), index.get(doc, 0)
        index[doc], src = n + 1, links.get((doc, n), 0)
        run[doc] = before + total
        net = run[doc] * doc_total // subs[doc] - before * doc_total // subs[doc]
        if Kind(kind) == Kind.purchase:
            lot = lots.get((doc, pid))
            if lot:  # bir hujjatda shu tovar ikki qatorda
                lot.qty, lot.left_qty = lot.qty + qty, lot.left_qty + qty
                lot.cost, lot.left_cost = lot.cost + net, lot.left_cost + net
                continue
            lots[doc, pid] = lot = Lot(doc, pid, goods[pid].unit, day, qty, net, qty, net, at=at)
            events.append((day, datetime.min if (doc, pid) in b.early else at, b.buy, (lot,)))
        elif Kind(kind) == Kind.sale:
            lot = picked.get((doc, n))
            sale = (day, at, b.sale, (Sold(doc, day, pid, qty, net, None, doc, lot),))
            (chosen if lot and lot != (0, 0) else events).append(sale)
        elif Kind(kind) == Kind.return_in:
            events.append((day, at, b.customer_return, (Sold(doc, day, pid, qty, net, None), src)))
        else:
            events.append((day, at, b.supplier_return, (pid, qty, net, src)))
    came = {a[0].doc_id: (d, t) for d, t, act, a in events if act == b.buy}
    for day, at, act, args in chosen:  # tanlangan partiya keyinroq yozilgan bo'lsa ham sotuv o'shaniki
        events.append((*max((day, at), came.get(args[0].lot[0], (day, at))), act, args))
    for c in closes:
        day = local(c.at).date()
        events.append((day, c.at, b.close, (c.document_id, c.product_id, day)))
    for _, _, act, args in sorted(events, key=lambda e: e[:2]):
        act(*args)
    for x in b.waiting:
        if x.product_id in b.old_cost:
            x.cost = (b.old_cost[x.product_id] * x.qty * 2 + 1000) // 2000
    b.sold += b.waiting
    return b


async def find_lot(s: AsyncSession, shop_id: int, doc_id: int, pid: int) -> tuple[Book, Lot]:
    b = await book(s, shop_id)
    for lot in b.lots:
        if (lot.doc_id, lot.product_id) == (doc_id, pid):
            return b, lot
    raise Denied("Партия топилмади")


async def set_closed(s: AsyncSession, user: User, shop: Shop, doc_id: int, pid: int, closed: bool,
                     newer: int = 0) -> None:
    """`newer`: shu xarid kelgan vaqtda tugagan deb yopiladi, oradagi sotuvlar yangisiga o'tadi."""
    await lock_shop(s, shop.id)
    b, lot = await find_lot(s, shop.id, doc_id, pid)
    old = await s.get(LotClose, (doc_id, pid))
    if closed and not old:
        extra = {}
        if newer:
            new = next((x for x in b.rivals(lot) if x.doc_id == newer and b.lots.index(x) > b.lots.index(lot)), None)
            if not new:
                raise Denied("Партия топилмади")
            same = new.at and local(new.at).date() == new.day and (new.doc_id, new.product_id) not in b.early
            extra["at"] = new.at if same else start_of(new.day)
        s.add(LotClose(document_id=doc_id, product_id=pid, **extra))
    elif not closed and old:
        await s.delete(old)
    else:
        return
    audit(s, shop.id, user, f"Партия {'ёпилди' if closed else 'қайта очилди'}: {b.products[pid].name}, "
          f"олинди {fmt_som(lot.cost)}, сотилди {fmt_som(lot.sold)}")
    await s.flush()


async def drop_early(s: AsyncSession, user: User, shop: Shop, doc_id: int, pid: int) -> None:
    """Eski usulda qo'shilgan shu kungi oldingi sotuvlarni chiqarib tashlash."""
    await lock_shop(s, shop.id)
    b, _ = await find_lot(s, shop.id, doc_id, pid)
    old = await s.get(LotEarly, (doc_id, pid))
    if old:
        await s.delete(old)
        audit(s, shop.id, user, f"{b.products[pid].name} партияси: ўша кунги олдинги сотувлар олиб ташланди")
    await s.flush()


async def set_old_cost(s: AsyncSession, user: User, shop: Shop, pid: int, price: int) -> None:
    await lock_shop(s, shop.id)
    p = await product(s, shop.id, pid)
    await s.merge(OldStockCost(product_id=p.id, price=price))
    audit(s, shop.id, user, f"{p.name}, партиясиз сотилганининг олинган нархи: {fmt_som(price)}")
    await s.flush()


async def undecided(s: AsyncSession, shop_id: int, doc: Document) -> list[int]:
    """Shu xariddagi, nimaga sotilishi hali aytilmagan tovarlar: o'zi sotilmagan, hech narsaga bog'lanmagan."""
    b = await book(s, shop_id)
    pids = list(dict.fromkeys(x.product_id for x in doc.lines))
    told = set(await s.scalars(select(ProductCost.product_id).where(ProductCost.product_id.in_(pids))))
    told |= {x.product_id for x in b.sold} | {x.product_id for x in b.waiting} | set(b.sources)
    return [x for x in pids if x not in told and not b.is_source(x)]


async def _forget(s: AsyncSession, pid: int) -> None:
    await s.execute(delete(ProductSource).where(ProductSource.product_id == pid))


async def set_source(s: AsyncSession, user: User, shop: Shop, pid: int, source: int, on: bool) -> None:
    """Tovar `source` dan chiqadi (yoki endi chiqmaydi). Boshqa manbalari o'z joyida qoladi."""
    await lock_shop(s, shop.id)
    p, src = await product(s, shop.id, pid), await product(s, shop.id, source)
    b = await book(s, shop.id)
    have = set(b.sources.get(p.id, ()))
    if on and (src.id == p.id or src.id in b.sources or b.is_source(p.id)):
        raise Denied("Бу товарни танлаб бўлмайди")
    have = have | {src.id} if on else have - {src.id}
    await _forget(s, p.id)
    await s.merge(ProductCost(product_id=p.id, price=None, source_id=None))
    s.add_all(ProductSource(product_id=p.id, source_id=x) for x in have)
    audit(s, shop.id, user, f"{p.name}: «{src.name}» хариди{'дан чиқади' if on else 'дан чиқмайди'}")
    await s.flush()


async def set_cost(s: AsyncSession, user: User, shop: Shop, pid: int, price: int | None = None) -> None:
    """Tannarx qo'lda yoziladi yoki (bo'sh bo'lsa) tovarning o'z xaridlaridan olinadi."""
    await lock_shop(s, shop.id)
    p = await product(s, shop.id, pid)
    await _forget(s, p.id)
    await s.merge(ProductCost(product_id=p.id, price=price, source_id=None))
    audit(s, shop.id, user, f"{p.name} таннархи: " + ("ўз харидларидан" if price is None else f"қўлда, {fmt_som(price)}"))
    await s.flush()
