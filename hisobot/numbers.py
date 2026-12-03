"""Hujjat raqami: SOT-2026-000125 - turi, yili, tartib raqami.

Tartib raqami har do'konda, har turda va har yilda 000001 dan boshlanadi.
Chaqiruvchi do'konni qulflagan bo'ladi, shuning uchun ikki hujjat bir xil raqam olmaydi.
"""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import today
from .models import Act, Document, Expense, Kind, Partner

PREFIX = {Kind.sale: "SOT", Kind.purchase: "KIR", Kind.pay_in: "TOL", Kind.pay_out: "TOL",
          Kind.return_in: "QAY", Kind.return_out: "QAY",
          Kind.debt_up: "QAR", Kind.debt_down: "QAR", Kind.fix_up: "TAZ", Kind.fix_down: "TAZ"}


async def _next(s: AsyncSession, table, shop_id: int, prefix: str, year: int) -> str:
    n = await s.scalar(select(func.count()).select_from(table).where(
        table.shop_id == shop_id, table.number.like(f"{prefix}-{year}-______")))
    return f"{prefix}-{year}-{n + 1:06d}"


async def document(s: AsyncSession, shop_id: int, kind: Kind, year: int) -> str:
    return await _next(s, Document, shop_id, PREFIX[kind], year)


async def expense(s: AsyncSession, shop_id: int, year: int) -> str:
    return await _next(s, Expense, shop_id, "XAR", year)


async def act(s: AsyncSession, partner: Partner, start: date, end: date) -> str:
    """Shu davr dalolatnomasining raqami. Birinchi marta so'ralganda beriladi."""
    old = await s.scalar(select(Act.number).where(
        Act.partner_id == partner.id, Act.start == start, Act.end == end))
    if old:
        return old
    number = await _next(s, Act, partner.shop_id, "AKT", today().year)
    s.add(Act(shop_id=partner.shop_id, partner_id=partner.id, number=number, start=start, end=end))
    await s.flush()
    return number


async def renumber_old(s: AsyncSession) -> int:
    """Eski ko'rinishdagi raqamlarni yozilgan tartibida yangisiga o'tkazadi. Ikkinchi marta hech nima qilmaydi."""
    old = list(await s.scalars(select(Document).where(
        Document.number.not_like("___-____-______")).order_by(Document.id)))
    for d in old:
        d.number = await document(s, d.shop_id, Kind(d.kind), d.doc_date.year)
        await s.flush()
    return len(old)
