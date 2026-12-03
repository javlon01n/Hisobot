"""Hisobotlar va solishtirma dalolatnoma uchun ma'lumot."""
import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import ledger
from .config import today
from .models import Document, Kind, Line, Partner
from .money import InputError


@dataclass
class Statement:
    start: date
    end: date
    opening: int
    docs: list[Document]
    given: int  # do'kon berdi: sotdi, to'ladi, qaytardi
    taken: int  # do'kon oldi
    closing: int


def period(code: str) -> tuple[date, date]:
    t = today()
    first = t.replace(day=1)
    if code == "day":
        return t, t
    if code == "week":
        return t - timedelta(days=6), t
    if code == "month":
        return first, t
    if code == "prev":
        end = first - timedelta(days=1)
        return end.replace(day=1), end
    if code == "year":
        return t.replace(month=1, day=1), t
    raise InputError("Бундай давр йўқ")


def parse_period(text: str) -> tuple[date, date]:
    m = re.fullmatch(r"\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*[-–—]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*", text)
    try:
        a, b, c, d, e, f = map(int, m.groups())
        start, end = date(c, b, a), date(f, e, d)
    except (AttributeError, ValueError):
        raise InputError("Даврни шундай ёзинг: 01.12.2026-31.12.2026") from None
    if start > end:
        raise InputError("Бошланиш санаси тугаш санасидан олдин бўлсин")
    return start, end


async def statement(s: AsyncSession, partner: Partner, start: date, end: date) -> Statement:
    opening = await ledger.balance(s, partner, before=start)
    docs = list(await s.scalars(
        select(Document).where(
            Document.shop_id == partner.shop_id, Document.partner_id == partner.id,
            Document.cancelled_at.is_(None), Document.doc_date.between(start, end),
        ).order_by(Document.doc_date, Document.id)))
    effects = [ledger.effect(d) for d in docs]
    given = sum(e for e in effects if e > 0)
    taken = -sum(e for e in effects if e < 0)
    return Statement(start, end, opening, docs, given, taken, opening + given - taken)


async def turnover(s: AsyncSession, shop_id: int, start: date, end: date) -> dict[Kind, int]:
    q = (select(Document.kind, func.sum(Document.total))
         .where(Document.shop_id == shop_id, Document.cancelled_at.is_(None),
                Document.doc_date.between(start, end))
         .group_by(Document.kind))
    got = {Kind(k): int(v) for k, v in (await s.execute(q)).all()}
    return {k: got.get(k, 0) for k in Kind}


async def top_products(s: AsyncSession, shop_id: int, kind: Kind, start: date, end: date, n: int = 5):
    """Summa bo'yicha eng katta tovarlar: (nomi, birligi, miqdor, summa)."""
    total = func.sum(Line.total)
    q = (select(Line.name, Line.unit, func.sum(Line.qty), total).join(Document)
         .where(Document.shop_id == shop_id, Document.kind == kind,
                Document.cancelled_at.is_(None), Document.doc_date.between(start, end))
         .group_by(Line.product_id, Line.name, Line.unit).order_by(total.desc()).limit(n))
    return [(name, unit, int(qty), int(sum_)) for name, unit, qty, sum_ in (await s.execute(q)).all()]


async def top_partners(s: AsyncSession, shop_id: int, kind: Kind, start: date, end: date, n: int = 5):
    """Summa bo'yicha eng katta hamkorlar: (nomi, summa)."""
    total = func.sum(Document.total)
    q = (select(Partner.name, total).join(Document, Document.partner_id == Partner.id)
         .where(Document.shop_id == shop_id, Document.kind == kind,
                Document.cancelled_at.is_(None), Document.doc_date.between(start, end))
         .group_by(Partner.id, Partner.name).order_by(total.desc()).limit(n))
    return [(name, int(v)) for name, v in (await s.execute(q)).all()]


async def deals(s: AsyncSession, shop_id: int, start: date, end: date) -> list[Document]:
    return list(await s.scalars(
        select(Document).where(
            Document.shop_id == shop_id, Document.cancelled_at.is_(None),
            Document.doc_date.between(start, end)).order_by(Document.doc_date, Document.id)))
