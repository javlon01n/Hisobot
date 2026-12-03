"""Qaytarish: tovar qaysi savdodan qaytayotgani va o'sha savdodagi narxi.

Narx qayta so'ralmaydi: chegirma ayrilgan, haqiqatda to'langan narx olinadi.
"""
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Document, Kind, Partner, ReturnSource
from .money import InputError, fmt_qty

ORIGIN = {Kind.return_in: Kind.sale, Kind.return_out: Kind.purchase}


@dataclass
class Source:
    """Bitta savdodagi bitta tovar va undan hali qaytarsa bo'ladigan miqdor."""
    doc_id: int
    number: str
    day: date
    product_id: int
    name: str
    unit: str
    qty: int
    total: int  # chegirmasi ayrilgan
    left: int

    def value(self, qty: int) -> int:
        return (self.total * qty * 2 + self.qty) // (self.qty * 2)


def of_document(doc: Document) -> dict[int, Source]:
    """Hujjatdagi tovarlar. Chegirma qatorlarga bo'linadi, bir xil tovar qatorlari qo'shiladi."""
    out: dict[int, Source] = {}
    sub, run = sum(x.total for x in doc.lines), 0
    for x in doc.lines:
        net = (run + x.total) * doc.total // sub - run * doc.total // sub
        run += x.total
        src = out.setdefault(x.product_id, Source(doc.id, doc.number, doc.doc_date, x.product_id, x.name, x.unit, 0, 0, 0))
        src.qty, src.total, src.left = src.qty + x.qty, src.total + net, src.left + x.qty
    return out


async def _links(s: AsyncSession, docs) -> dict[tuple[int, int], int]:
    rows = await s.scalars(select(ReturnSource).where(ReturnSource.document_id.in_([d.id for d in docs])))
    return {(r.document_id, r.n): r.source_id for r in rows}


async def sources(s: AsyncSession, partner: Partner, kind: Kind, skip: int = 0) -> list[Source]:
    """Shu hamkor bilan savdolar, yangisi birinchi. `skip` - tahrirlanayotgan qaytarish hujjati."""
    base = select(Document).where(Document.shop_id == partner.shop_id, Document.partner_id == partner.id,
                                  Document.cancelled_at.is_(None)).execution_options(populate_existing=True)
    deals = list(await s.scalars(base.where(Document.kind == ORIGIN[kind]).order_by(
        Document.doc_date.desc(), Document.id.desc())))
    found = {(x.doc_id, x.product_id): x for d in deals for x in of_document(d).values()}
    back = list(await s.scalars(base.where(Document.kind == kind, Document.id != skip).order_by(Document.id)))
    links = await _links(s, back)
    loose = []
    for d in back:
        for n, x in enumerate(d.lines):
            src = found.get((links.get((d.id, n)), x.product_id))
            if src:
                src.left -= x.qty
            else:
                loose.append(x)
    for x in loose:  # savdosi ko'rsatilmagan eski qaytarishlar: yangi savdodan boshlab ayriladi
        qty = x.qty
        for src in found.values():
            if src.product_id == x.product_id and src.left > 0 and qty > 0:
                take = min(qty, src.left)
                src.left, qty = src.left - take, qty - take
    return [x for x in found.values() if x.left > 0]


async def check(s: AsyncSession, partner: Partner, kind: Kind, items, skip: int = 0) -> None:
    need: dict[tuple[int, int], int] = {}
    for i in items:
        if i.src:
            need[i.src, i.product_id] = need.get((i.src, i.product_id), 0) + i.qty
    if not need:
        return
    if kind not in ORIGIN:
        raise InputError("Бу қайтариш эмас")
    left = {(x.doc_id, x.product_id): x for x in await sources(s, partner, kind, skip)}
    for key, qty in need.items():
        src = left.get(key)
        if not src:
            raise InputError("Бу товар аллақачон қайтарилган ёки савдо бекор қилинган")
        if qty > src.left:
            raise InputError(f"{src.name}: кўпи билан {fmt_qty(src.left, src.unit)} қайтариш мумкин")


async def save(s: AsyncSession, doc: Document, items) -> None:
    await s.execute(delete(ReturnSource).where(ReturnSource.document_id == doc.id))
    s.add_all(ReturnSource(document_id=doc.id, n=n, source_id=i.src) for n, i in enumerate(items) if i.src)


async def links_of(s: AsyncSession, doc: Document) -> dict[int, int]:
    return {n: src for (_, n), src in (await _links(s, [doc])).items()}


async def guard(s: AsyncSession, doc: Document, items=()) -> None:
    """Qaytarilgan tovari bor savdo bekor qilinmaydi va qaytarilganidan kamaytirilmaydi."""
    if Kind(doc.kind) not in ORIGIN.values():
        return
    back = list(await s.scalars(select(Document).join(ReturnSource, ReturnSource.document_id == Document.id).where(
        ReturnSource.source_id == doc.id, Document.cancelled_at.is_(None)).distinct()))
    links = await _links(s, back)
    have: dict[int, int] = {}
    for i in items:
        have[i.product_id] = have.get(i.product_id, 0) + i.qty
    for d in back:
        for n, x in enumerate(d.lines):
            if links.get((d.id, n)) == doc.id:
                have[x.product_id] = have.get(x.product_id, 0) - x.qty
                if have[x.product_id] < 0:
                    raise InputError(f"Бу савдодан {x.name} қайтарилган: {d.number}. Аввал ўша қайтаришни бекор қилинг.")
