"""Qoldiq. Saqlanmaydi, har safar faol hujjatlardan hisoblanadi.

Musbat qoldiq = hamkor do'konga qarzdor.
"""
from datetime import date

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Document, Kind, Partner
from .money import fmt_som

SIGN = {
    Kind.purchase: -1,
    Kind.sale: 1,
    Kind.pay_out: 1,
    Kind.pay_in: -1,
    Kind.return_out: 1,
    Kind.return_in: -1,
    Kind.debt_up: 1,
    Kind.debt_down: -1,
    Kind.fix_up: 1,
    Kind.fix_down: -1,
}
PLUS = [k for k, v in SIGN.items() if v > 0]


def effect(doc: Document) -> int:
    return 0 if doc.cancelled_at else SIGN[Kind(doc.kind)] * doc.total


_signed = case((Document.kind.in_(PLUS), Document.total), else_=-Document.total)
_sum = func.coalesce(func.sum(_signed), 0)


async def balance(s: AsyncSession, partner: Partner, before: date | None = None) -> int:
    """Joriy qoldiq yoki `before` kuni boshidagi qoldiq."""
    q = select(_sum).where(
        Document.shop_id == partner.shop_id,
        Document.partner_id == partner.id,
        Document.cancelled_at.is_(None),
    )
    if before:
        q = q.where(Document.doc_date < before)
    return partner.opening + int(await s.scalar(q))


async def shop_balances(s: AsyncSession, shop_id: int) -> list[tuple[Partner, int]]:
    """Do'konning barcha hamkorlari va qoldiqlari, bitta so'rov bilan."""
    q = (
        select(Partner, _sum)
        .outerjoin(
            Document,
            (Document.partner_id == Partner.id)
            & (Document.shop_id == Partner.shop_id)
            & Document.cancelled_at.is_(None),
        )
        .where(Partner.shop_id == shop_id)
        .group_by(Partner.id)
        .order_by(Partner.name)
    )
    return [(p, p.opening + int(t)) for p, t in (await s.execute(q)).all()]


def balance_for_shop(b: int) -> str:
    if b == 0:
        return "Ҳисоб тенг"
    return f"{'У қарздор' if b > 0 else 'Мен қарздорман'}: {fmt_som(abs(b))}"


def balance_for_partner(b: int) -> str:
    if b == 0:
        return "Ҳисоб тенг"
    return f"{'Сиз қарздорсиз' if b > 0 else 'Сизга қарзмиз'}: {fmt_som(abs(b))}"


async def around(s: AsyncSession, doc: Document) -> tuple[int, int]:
    """Hujjat sanasi bo'yicha undan oldingi va keyingi qoldiq (PDF uchun)."""
    same_day = await s.scalar(select(_sum).where(
        Document.shop_id == doc.shop_id, Document.partner_id == doc.partner_id,
        Document.cancelled_at.is_(None), Document.doc_date == doc.doc_date,
        Document.id < doc.id))
    before = await balance(s, doc.partner, before=doc.doc_date) + int(same_day)
    return before, before + effect(doc)
