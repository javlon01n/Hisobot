"""Hujjat yozish, ko'rish va bekor qilish qoidalari."""
import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, func, select
from sqlalchemy import update as update_rows
from sqlalchemy.ext.asyncio import AsyncSession

from . import numbers, returns
from .access import Denied, can_cancel
from .config import local, now, today
from .models import Document, DocumentEdit, Kind, Line, LineLot, Member, Partner, Product, ProductCost, ProductSource, Shop, User
from .money import MAX_MONEY, InputError, fmt_money, fmt_qty, fmt_som, line_total, parse_discount, price_from_total
from .shops import audit, clean_name, lock_shop

UNITS = ("кг", "бош", "дона", "қоп", "литр")
SHOP_NAMES = {
    Kind.purchase: "Харид (кирим)", Kind.sale: "Сотув (чиқим)",
    Kind.pay_out: "Тўлов: пул бердим", Kind.pay_in: "Тўлов: пул олдим",
    Kind.return_out: "Қайтариш: мен қайтардим", Kind.return_in: "Қайтариш: менга қайтарди",
    Kind.debt_up: "Эски қарз: у қарздор", Kind.debt_down: "Эски қарз: мен қарздорман",
    Kind.fix_up: "Тузатиш: у кўпроқ қарздор", Kind.fix_down: "Тузатиш: у камроқ қарздор",
}
PARTNER_NAMES = {
    Kind.purchase: "Сиздан олинди", Kind.sale: "Сизга сотилди",
    Kind.pay_out: "Сизга пул тўланди", Kind.pay_in: "Сиз пул тўладингиз",
    Kind.return_out: "Сизга қайтарилди", Kind.return_in: "Сиз қайтардингиз",
    Kind.debt_up: "Эски қарзингиз", Kind.debt_down: "Сизга эски қарзимиз",
    Kind.fix_up: "Тузатиш: қарзингиз кўпайди", Kind.fix_down: "Тузатиш: қарзингиз камайди",
}
PAYMENTS = (Kind.pay_in, Kind.pay_out)
DEBTS = (Kind.debt_up, Kind.debt_down)
FIXES = (Kind.fix_up, Kind.fix_down)
ADJUST = DEBTS + FIXES  # faqat admin yozadi
MONEY = PAYMENTS + ADJUST  # tovarsiz, faqat summa
MAX_LINES = 50


@dataclass
class Item:
    product_id: int
    name: str
    unit: str
    qty: int
    price: int
    total: int
    src: int = 0  # qaytarishda: qaysi savdodan
    lot: str = ""  # sotuvda partiya: "" hali tanlanmagan, "auto", "hujjat-tovar" yoki "0-0" (eski qoldiq)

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


def _lines(items) -> list[Line]:
    return [Line(product_id=i.product_id, name=i.name, unit=i.unit, qty=i.qty,
                 price=i.price, total=i.total) for i in items]


async def _check(s: AsyncSession, shop_id: int, kind: Kind, items, amount: int, discount: str) -> tuple[int, int]:
    """Yozish va tahrirlash uchun umumiy tekshiruv: chegirma va yakuniy jami."""
    if kind in MONEY:
        if items or amount <= 0:
            raise InputError("Суммани ёзинг")
        off, total = 0, amount
    else:
        if not items:
            raise InputError("Камида битта товар қўшинг")
        if len(items) > MAX_LINES:
            raise InputError(f"Бир ҳужжатда {MAX_LINES} тагача товар бўлади")
        found = set(await s.scalars(select(Product.id).where(
            Product.shop_id == shop_id, Product.id.in_({i.product_id for i in items}))))
        if found != {i.product_id for i in items}:
            raise Denied("Товар топилмади")
        _, off, total = totals(items, discount)
    return off, total


async def save_lots(s: AsyncSession, doc: Document, items) -> None:
    await s.execute(delete(LineLot).where(LineLot.document_id == doc.id))
    if Kind(doc.kind) == Kind.sale:
        for n, i in enumerate(items):
            if re.fullmatch(r"[0-9]{1,12}-[0-9]{1,12}", i.lot):
                lot, pid = i.lot.split("-")
                s.add(LineLot(document_id=doc.id, n=n, lot_doc=int(lot), lot_product=int(pid)))


async def lots_of(s: AsyncSession, doc: Document) -> dict[int, str]:
    rows = await s.scalars(select(LineLot).where(LineLot.document_id == doc.id))
    return {r.n: f"{r.lot_doc}-{r.lot_product}" for r in rows}


DEBTOR = "Қарздор: "


def debtor(doc: Document) -> str:
    """Oddiy xaridorning qarzga sotuvda yozilgan ismi."""
    first = (doc.note or "").split("; ", 1)[0]
    return first.removeprefix(DEBTOR) if first.startswith(DEBTOR) else ""


async def set_debtor(s: AsyncSession, user: User, shop: Shop, doc: Document, name: str) -> None:
    await lock_shop(s, shop.id)
    await s.refresh(doc, ["note", "cancelled_at"])
    if doc.cancelled_at:
        raise InputError("Ҳужжат бекор қилинган")
    name = clean_name(name.replace(";", " "), 60)
    rest = (doc.note or "").split("; ")[1:] if debtor(doc) else [doc.note] if doc.note else []
    note = "; ".join([DEBTOR + name, *rest])
    if len(note) > 300:
        raise InputError("Изоҳ жуда узун, қисқароқ исм ёзинг")
    doc.note = note
    audit(s, shop.id, user, f"{doc.number} қарздор исми: {name}")
    await s.flush()


def need_reason(kind: Kind, note: str | None) -> None:
    if kind in FIXES and not (note or "").strip():
        raise InputError("Тузатиш сабабини ёзинг")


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
    need_reason(kind, note)
    off, total = await _check(s, shop.id, kind, items, amount, discount)
    await returns.check(s, partner, kind, items)
    day = day or today()
    doc = Document(
        shop_id=shop.id, partner_id=partner.id, number=await numbers.document(s, shop.id, kind, day.year), kind=kind,
        doc_date=day, discount=off, total=total, note=note,
        author_id=user.id, request_key=key,
        lines=_lines(items),
    )
    doc.partner, doc.author = partner, user
    s.add(doc)
    await s.flush()
    await returns.save(s, doc, items)
    await save_lots(s, doc, items)
    await s.refresh(doc, ["edited_at"])
    audit(s, shop.id, user, f"{doc.number} {SHOP_NAMES[kind]}: {partner.name}, {fmt_som(total)}")
    return doc, True


def stamp(doc: Document, sep: str = " ") -> str:
    """Sana va yozilgan vaqti. Boshqa kunga yozilgan bo'lsa, qachon yozilgani alohida aytiladi."""
    at = local(doc.created_at)
    if at.date() == doc.doc_date:
        return f"{at:%d.%m.%Y}{sep}{at:%H:%M}"
    return f"{doc.doc_date:%d.%m.%Y}{sep}(ёзилди {at:%d.%m.%Y %H:%M})"


def fingerprint(doc: Document) -> str:
    """Hujjatning hozirgi holati: ikki kishi bir vaqtda tahrirlasa, birinchisi yo'qolmaydi."""
    raw = [doc.doc_date.isoformat(), doc.discount, doc.total, doc.note, bool(doc.cancelled_at)]
    raw += [(x.product_id, x.qty, x.price, x.total) for x in doc.lines]
    return hashlib.sha256(repr(raw).encode()).hexdigest()[:32]


async def update(
    s: AsyncSession, user: User, member: Member, shop: Shop, doc: Document, seen: str,
    items: list[Item], amount: int, discount: str, note: str | None, day: date,
) -> int:
    """Tahrirlaydi, eski holatni tarixga yozadi va eski jamini qaytaradi."""
    await lock_shop(s, shop.id)
    await s.refresh(doc)
    await s.refresh(doc, ["lines"])
    if doc.shop_id != shop.id or not can_cancel(member, user, doc):
        raise Denied("Бу ҳужжатни таҳрирлай олмайсиз")
    if fingerprint(doc) != seen:
        raise InputError("Ҳужжат бу орада ўзгарган. Уни қайта очинг.")
    need_reason(Kind(doc.kind), note)
    off, total = await _check(s, shop.id, Kind(doc.kind), items, amount, discount)
    await returns.check(s, doc.partner, Kind(doc.kind), items, doc.id)
    await returns.guard(s, doc, items)
    old_total = doc.total
    audit(s, shop.id, user, f"{doc.number} таҳрирланди: {fmt_som(old_total)} ўрнига {fmt_som(total)}. "
          f"Эски сана {doc.doc_date:%d.%m.%Y}, чегирма {fmt_som(doc.discount)}")
    if doc.note:
        audit(s, shop.id, user, f"{doc.number} эски изоҳ: {doc.note}")
    for x in doc.lines:
        audit(s, shop.id, user, f"{doc.number} эски қатор: {x.name}, {fmt_qty(x.qty, x.unit)} × "
              f"{fmt_money(x.price)} = {fmt_money(x.total)}")
    for x in list(doc.lines):
        await s.delete(x)
    await s.flush()
    s.expire(doc, ["lines"])
    await s.refresh(doc, ["lines"])
    doc.lines.extend(_lines(items))
    doc.discount, doc.total, doc.note, doc.doc_date = off, total, note, day
    await returns.save(s, doc, items)
    await save_lots(s, doc, items)
    await s.merge(DocumentEdit(document_id=doc.id, at=now()))
    await s.flush()
    await s.refresh(doc, ["edited_at"])
    return old_total


async def cancel(s: AsyncSession, user: User, member: Member, doc: Document) -> None:
    await lock_shop(s, doc.shop_id)
    await s.refresh(doc, with_for_update=True)
    if not can_cancel(member, user, doc):
        raise Denied("Бу ҳужжатни бекор қила олмайсиз")
    await returns.guard(s, doc)
    doc.cancelled_at, doc.cancelled_by = now(), user.id
    audit(s, doc.shop_id, user, f"{doc.number} бекор қилинди, {fmt_som(doc.total)}")


async def listing(s: AsyncSession, partner: Partner, page: int, size: int):
    cond = (Document.shop_id == partner.shop_id, Document.partner_id == partner.id)
    total = await s.scalar(select(func.count()).where(*cond))
    q = (select(Document).where(*cond).order_by(Document.doc_date.desc(), Document.id.desc())
         .offset(page * size).limit(size))
    return list(await s.scalars(q)), total


async def recent(s: AsyncSession, shop_id: int, page: int, size: int, kinds=tuple(Kind)):
    """Do'konning barcha hamkorlar bo'yicha oxirgi yozuvlari."""
    cond = (Document.shop_id == shop_id, Document.kind.in_(kinds))
    total = await s.scalar(select(func.count()).where(*cond))
    q = (select(Document).where(*cond)
         .order_by(Document.id.desc()).offset(page * size).limit(size))
    return list(await s.scalars(q)), total


async def products(s: AsyncSession, shop_id: int) -> list[Product]:
    return list(await s.scalars(
        select(Product).where(Product.shop_id == shop_id).order_by(Product.name)))


async def products_for(s: AsyncSession, shop_id: int, kind: Kind) -> list[Product]:
    """Tanlash ro'yxati. Xaridda faqat avval butunligicha olinganlar (sigir, qop un), sotuvda esa
    maydalab sotiladigan butun tovar ko'rinmaydi. Yangi nomni har doim yozsa bo'ladi."""
    rows = await products(s, shop_id)
    q = select(Line.product_id).join(Document).where(Document.shop_id == shop_id, Document.cancelled_at.is_(None))
    whole = set(await s.scalars(select(ProductCost.source_id).where(ProductCost.source_id.is_not(None))))
    whole |= set(await s.scalars(select(ProductSource.source_id)))
    if kind == Kind.purchase:
        bought = set(await s.scalars(q.where(Document.kind == Kind.purchase))) | whole
        return [p for p in rows if p.id in bought]
    if kind == Kind.sale:
        sold = set(await s.scalars(q.where(Document.kind == Kind.sale)))
        return [p for p in rows if p.id in sold or p.id not in whole]
    return rows


async def product(s: AsyncSession, shop_id: int, pid: int) -> Product:
    p = await s.scalar(select(Product).where(Product.id == pid, Product.shop_id == shop_id))
    if not p:
        raise Denied("Товар топилмади")
    return p


async def set_unit(s: AsyncSession, user: User, shop: Shop, pid: int, unit: str) -> Product:
    """Adashib «кг» yozilgan molni «дона»ga o'tkazish. Eski yozuvlardagi o'lchov nomi ham tuzatiladi,
    soni va summasi o'zgarmaydi."""
    if unit not in UNITS:
        raise InputError("Бундай ўлчов бирлиги йўқ")
    await lock_shop(s, shop.id)
    p = await product(s, shop.id, pid)
    if p.unit != unit:
        audit(s, shop.id, user, f"{p.name} ўлчови: {p.unit} ўрнига {unit}")
        p.unit = unit
        await s.execute(update_rows(Line).where(Line.product_id == p.id).values(unit=unit))
        await s.flush()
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


