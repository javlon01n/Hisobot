"""Hujjat yozish, ko'rish va bekor qilish qoidalari."""
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import ledger
from .access import Denied, can_cancel
from .config import now, today
from .models import Document, Kind, Line, Member, Partner, Product, Shop, User
from .money import MAX_MONEY, InputError, fmt_som, line_total, parse_discount, price_from_total
from .shops import audit, clean_name, lock_shop

UNITS = ("кг", "дона", "литр", "қоп")
PREFIX = {Kind.purchase: "К", Kind.sale: "Ч", Kind.pay_in: "Т", Kind.pay_out: "Т",
          Kind.return_in: "Қ", Kind.return_out: "Қ"}
SHOP_NAMES = {
    Kind.purchase: "Кирим", Kind.sale: "Чиқим",
    Kind.pay_out: "Тўлов: пул бердим", Kind.pay_in: "Тўлов: пул олдим",
    Kind.return_out: "Қайтариш: мен қайтардим", Kind.return_in: "Қайтариш: менга қайтарди",
}
PARTNER_NAMES = {
    Kind.purchase: "Сиздан олинди", Kind.sale: "Сизга сотилди",
    Kind.pay_out: "Сизга пул тўланди", Kind.pay_in: "Сиз пул тўладингиз",
    Kind.return_out: "Сизга қайтарилди", Kind.return_in: "Сиз қайтардингиз",
}
PAYMENTS = (Kind.pay_in, Kind.pay_out)
MAX_LINES = 50


@dataclass
class Item:
    product_id: int
    name: str
    unit: str
    qty: int
    price: int
    total: int

    @classmethod
    def by_price(cls, p: Product, qty: int, price: int) -> "Item":
        return cls._make(p, qty, price, line_total(qty, price))

    @classmethod
    def by_total(cls, p: Product, qty: int, total: int) -> "Item":
        return cls._make(p, qty, price_from_total(total, qty), total)

    @classmethod
    def _make(cls, p, qty, price, total):
        if total <= 0:
            raise InputError("Қатор суммаси нолдан катта бўлсин")
        return cls(p.id, p.name, p.unit, qty, price, total)


def totals(items: list[Item], discount: str) -> tuple[int, int, int]:
    """Oraliq jami, chegirma, yakuniy jami. Foiz har safar qayta hisoblanadi."""
    sub = sum(i.total for i in items)
    if sub > MAX_MONEY:
        raise InputError("Сумма жуда катта")
    d = parse_discount(discount, sub) if discount else 0
    return sub, d, sub - d


def parse_date(text: str) -> date:
    try:
        d = datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        raise InputError("Санани шундай ёзинг: 03.12.2026") from None
    if d > today() or d.year < 2000:
        raise InputError("Сана бугундан кейин ёки жуда эски бўлмасин")
    return d


async def create(
    s: AsyncSession, user: User, shop: Shop, partner: Partner, kind: Kind, key: str,
    items: list[Item] = (), amount: int = 0, discount: str = "",
    note: str | None = None, day: date | None = None,
) -> tuple[Document, bool]:
    """Hujjat va yangi yozilganmi belgisi. Bir xil `key` ikkinchi marta yozilmaydi."""
    if partner.shop_id != shop.id:
        raise Denied("Ҳамкор топилмади")
    await lock_shop(s, shop.id)
    old = await s.scalar(select(Document).where(Document.request_key == key))
    if old:
        if old.shop_id != shop.id:
            raise Denied("Ҳужжат топилмади")
        return old, False
    if kind in PAYMENTS:
        if items or amount <= 0:
            raise InputError("Тўлов суммасини ёзинг")
        off, total = 0, amount
    else:
        if not items:
            raise InputError("Камида битта товар қўшинг")
        if len(items) > MAX_LINES:
            raise InputError(f"Бир ҳужжатда {MAX_LINES} тагача товар бўлади")
        found = set(await s.scalars(select(Product.id).where(
            Product.shop_id == shop.id, Product.id.in_({i.product_id for i in items}))))
        if found != {i.product_id for i in items}:
            raise Denied("Товар топилмади")
        _, off, total = totals(items, discount)
    prefix = PREFIX[kind]
    n = await s.scalar(select(func.count()).where(
        Document.shop_id == shop.id, Document.number.like(f"{prefix}-%")))
    doc = Document(
        shop_id=shop.id, partner_id=partner.id, number=f"{prefix}-{n + 1:06d}", kind=kind,
        doc_date=day or today(), discount=off, total=total, note=note,
        author_id=user.id, request_key=key,
        lines=[Line(product_id=i.product_id, name=i.name, unit=i.unit, qty=i.qty,
                    price=i.price, total=i.total) for i in items],
    )
    doc.partner, doc.author = partner, user
    s.add(doc)
    await s.flush()
    audit(s, shop.id, user, f"{doc.number} {SHOP_NAMES[kind]}: {partner.name}, {fmt_som(total)}")
    return doc, True


async def cancel(s: AsyncSession, user: User, member: Member, doc: Document) -> None:
    await s.refresh(doc, with_for_update=True)
    if not can_cancel(member, user, doc):
        raise Denied("Бу ҳужжатни бекор қила олмайсиз")
    doc.cancelled_at, doc.cancelled_by = now(), user.id
    audit(s, doc.shop_id, user, f"{doc.number} бекор қилинди, {fmt_som(doc.total)}")


async def listing(s: AsyncSession, partner: Partner, page: int, size: int):
    cond = (Document.shop_id == partner.shop_id, Document.partner_id == partner.id)
    total = await s.scalar(select(func.count()).where(*cond))
    q = (select(Document).where(*cond).order_by(Document.doc_date.desc(), Document.id.desc())
         .offset(page * size).limit(size))
    return list(await s.scalars(q)), total


async def products(s: AsyncSession, shop_id: int) -> list[Product]:
    return list(await s.scalars(
        select(Product).where(Product.shop_id == shop_id).order_by(Product.name)))


async def product(s: AsyncSession, shop_id: int, pid: int) -> Product:
    p = await s.scalar(select(Product).where(Product.id == pid, Product.shop_id == shop_id))
    if not p:
        raise Denied("Товар топилмади")
    return p


async def add_product(s: AsyncSession, user: User, shop: Shop, name: str, unit: str) -> Product:
    name = clean_name(name, 60)
    if unit not in UNITS:
        raise InputError("Бундай ўлчов бирлиги йўқ")
    await lock_shop(s, shop.id)
    # SQLite kirill harfida katta-kichikni ajratmasdan solishtira olmaydi, shuning uchun Python da.
    if any(p.name.casefold() == name.casefold() for p in await products(s, shop.id)):
        raise InputError("Бу товар рўйхатда бор")
    p = Product(shop_id=shop.id, name=name, unit=unit)
    s.add(p)
    await s.flush()
    audit(s, shop.id, user, f"Товар қўшилди: {name}, {unit}")
    return p


async def last_price(s: AsyncSession, partner: Partner, pid: int, kind: Kind) -> int | None:
    """Shu hamkor bilan shu yo'nalishdagi oxirgi narx."""
    kinds = ((Kind.purchase, Kind.return_out) if kind in (Kind.purchase, Kind.return_out)
             else (Kind.sale, Kind.return_in))
    return await s.scalar(
        select(Line.price).join(Document).where(
            Document.shop_id == partner.shop_id, Document.partner_id == partner.id,
            Document.kind.in_(kinds), Document.cancelled_at.is_(None), Line.product_id == pid,
        ).order_by(Line.id.desc()).limit(1))


async def balances_around(s: AsyncSession, doc: Document, partner: Partner) -> tuple[int, int]:
    """Hujjat yozilishidan oldingi va keyingi joriy qoldiq."""
    after = await ledger.balance(s, partner)
    return after - ledger.effect(doc), after
