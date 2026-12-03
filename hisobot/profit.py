"""Sof foyda va tovar qoldig'i.

Saqlanmaydi: har safar hujjatlardan sana tartibida qayta hisoblanadi, shuning uchun tahrir va bekor
qilish darrov aks etadi. Tannarx - o'rtacha xarid narxi. Maydalab sotiladigan tovar (lahm) butun olingan
tovarga (mol) bog'lanadi yoki tannarxi qo'lda yoziladi. Tannarxi noma'lum sotuv foydaga qo'shilmaydi.
"""
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .access import Denied
from .documents import product
from .models import Document, Kind, Line, Product, ProductCost, Shop, User
from .money import InputError, fmt_som
from .shops import audit, lock_shop

GOODS = (Kind.purchase, Kind.sale, Kind.return_in, Kind.return_out)


@dataclass
class Pool:
    """Bitta tovarning ombordagi miqdori va qiymati."""
    qty: int = 0
    value: int = 0
    rate: tuple[int, int] | None = None  # oxirgi o'rtacha narx: summa, miqdor

    def cost(self, qty: int) -> int | None:
        if not self.rate:
            return None
        value, q = self.rate
        return (value * qty * 2 + q) // (q * 2)

    def put(self, qty: int, value: int) -> None:
        if self.qty <= 0:  # minusga sotilgan: yangi narxdan boshlanadi
            self.qty += qty
            self.value = value * self.qty // qty if self.qty > 0 else 0
            self.rate = (value, qty)
        else:
            self.qty += qty
            self.value += value
            self.rate = (self.value, self.qty)

    def take(self, qty: int, value: int) -> None:
        self.qty -= qty
        self.value = max(self.value - value, 0) if self.qty > 0 else 0


@dataclass
class Sold:
    doc_id: int
    day: date
    product_id: int
    qty: int  # qaytarilgan bo'lsa manfiy
    revenue: int
    cost: int | None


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
    sources: dict[int, int]
    manual: dict[int, int]
    pools: dict[int, Pool] = field(default_factory=dict)
    sold: list[Sold] = field(default_factory=list)

    def root(self, pid: int) -> int:
        return self.sources.get(pid, pid)

    def unit_cost(self, pid: int, qty: int = 1000) -> int | None:
        for x in (pid, self.root(pid)):
            if x in self.manual:
                return (self.manual[x] * qty * 2 + 1000) // 2000
        pool = self.pools.get(self.root(pid))
        return pool.cost(qty) if pool else None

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


async def book(s: AsyncSession, shop_id: int) -> Book:
    goods = {p.id: p for p in await s.scalars(select(Product).where(Product.shop_id == shop_id))}
    rules = list(await s.scalars(select(ProductCost).where(ProductCost.product_id.in_(
        select(Product.id).where(Product.shop_id == shop_id)))))
    b = Book(goods, {r.product_id: r.source_id for r in rules if r.source_id},
             {r.product_id: r.price for r in rules if r.price is not None})
    rows = (await s.execute(
        select(Document.id, Document.kind, Document.doc_date, Document.total, Line.product_id, Line.qty, Line.total)
        .join(Line, Line.document_id == Document.id)
        .where(Document.shop_id == shop_id, Document.cancelled_at.is_(None), Document.kind.in_(GOODS))
        .order_by(Document.doc_date, Document.id, Line.id))).all()
    subs: dict[int, int] = {}
    for doc, *_, total in rows:
        subs[doc] = subs.get(doc, 0) + total
    lines, run = [], {}
    for doc, kind, day, doc_total, pid, qty, total in rows:
        # Chegirma qatorlarga bo'linadi, tiyinigacha yo'qolmaydi.
        before = run.get(doc, 0)
        run[doc] = before + total
        net = run[doc] * doc_total // subs[doc] - before * doc_total // subs[doc]
        lines.append((doc, Kind(kind), day, pid, qty, net))
    for _, kind, _, pid, qty, net in lines:  # xariddan oldin sotilgan bo'lsa, birinchi xarid narxi olinadi
        pool = b.pools.setdefault(b.root(pid), Pool())
        if kind == Kind.purchase and not pool.rate:
            pool.rate = (net, qty)
    for doc, kind, day, pid, qty, net in lines:
        pool = b.pools[b.root(pid)]
        cost = b.unit_cost(pid, qty)
        if kind == Kind.purchase:
            pool.put(qty, net)
        elif kind == Kind.return_out:
            pool.take(qty, net)
        elif kind == Kind.sale:
            b.sold.append(Sold(doc, day, pid, qty, net, cost))
            pool.take(qty, pool.cost(qty) or 0)
        else:
            b.sold.append(Sold(doc, day, pid, -qty, -net, None if cost is None else -cost))
            if pool.rate:
                pool.put(qty, pool.cost(qty))
            else:
                pool.qty += qty
    return b


async def set_cost(s: AsyncSession, user: User, shop: Shop, pid: int, price: int | None = None,
                   source: int | None = None) -> None:
    """Tannarx qayerdan olinadi: qo'lda narx, boshqa tovar yoki (ikkalasi bo'sh) o'z xaridlari."""
    await lock_shop(s, shop.id)
    p = await product(s, shop.id, pid)
    text = "ўз харидларидан"
    if source is not None:
        src = await product(s, shop.id, source)
        rules = (await book(s, shop.id)).sources
        if src.id == p.id or src.id in rules or p.id in rules.values():
            raise Denied("Бу товарни танлаб бўлмайди")
        if src.unit != p.unit:
            raise InputError(f"Ўлчови бир хил бўлсин: {p.unit}")
        text = f"«{src.name}» харидидан"
    elif price is not None:
        text = f"қўлда, {fmt_som(price)}"
    await s.merge(ProductCost(product_id=p.id, price=price, source_id=source))
    audit(s, shop.id, user, f"{p.name} таннархи: {text}")
    await s.flush()
