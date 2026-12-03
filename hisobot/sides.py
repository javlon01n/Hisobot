"""Hamkor turi: mijoz (sotiladi), ta'minotchi (xarid qilinadi) yoki ikkalasi.

Turi yozilmagan eski hamkorniki hujjatlaridan aniqlanadi.
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .access import Denied
from .models import Document, Kind, Partner, PartnerSide, User
from .shops import WALK_IN, audit

CUSTOMER, SUPPLIER, BOTH = "c", "s", "b"
NAMES = {CUSTOMER: "Мижоз (сотаман)", SUPPLIER: "Таъминотчи (сотиб оламан)", BOTH: "Иккаласи ҳам"}
KINDS = {CUSTOMER: (Kind.sale, Kind.pay_in, Kind.return_in),
         SUPPLIER: (Kind.purchase, Kind.pay_out, Kind.return_out)}


async def sides(s: AsyncSession, shop_id: int) -> dict[int, str]:
    """Do'kondagi har bir hamkorning turi."""
    out: dict[int, str] = {}
    traded: dict[int, set[str]] = {}
    rows = await s.execute(select(Document.partner_id, Document.kind).distinct().where(
        Document.shop_id == shop_id, Document.cancelled_at.is_(None),
        Document.kind.in_((Kind.sale, Kind.purchase))))
    for pid, kind in rows:
        traded.setdefault(pid, set()).add(CUSTOMER if Kind(kind) == Kind.sale else SUPPLIER)
    saved = dict((await s.execute(select(PartnerSide.partner_id, PartnerSide.side).join(
        Partner, Partner.id == PartnerSide.partner_id).where(Partner.shop_id == shop_id))).all())
    for p in await s.scalars(select(Partner).where(Partner.shop_id == shop_id)):
        got = traded.get(p.id, set())
        if p.name == WALK_IN:
            out[p.id] = CUSTOMER
        else:
            out[p.id] = saved.get(p.id) or (next(iter(got)) if len(got) == 1 else BOTH)
    return out


async def side_of(s: AsyncSession, p: Partner) -> str:
    return (await sides(s, p.shop_id))[p.id]


async def set_side(s: AsyncSession, user: User, p: Partner, side: str) -> None:
    if side not in NAMES:
        raise Denied("Бундай тур йўқ")
    await s.merge(PartnerSide(partner_id=p.id, side=side))
    audit(s, p.shop_id, user, f"Ҳамкор тури: {p.name}, {NAMES[side]}")
    await s.flush()


async def join_side(s: AsyncSession, user: User, p: Partner, side: str, new: bool) -> None:
    """Shu bo'limda qo'shilgan hamkor. Boshqa bo'limda bor bo'lsa, ikkalasida ham ko'rinadi."""
    if new:
        await set_side(s, user, p, side)
    elif await side_of(s, p) not in (side, BOTH):
        await set_side(s, user, p, BOTH)


def members(rows, where: dict[int, str], side: str):
    """Bo'lim ro'yxati. `side` bo'sh bo'lsa hammasi."""
    return [x for x in rows if not side or where[x[0].id] in (side, BOTH)]


def owing(rows, where: dict[int, str], side: str):
    """Bo'lim qarzlari. Ikkala bo'limdagi hamkorning qarzi faqat bittasida sanaladi: u qarz bo'lsa
    mijozlarda, men qarz bo'lsam ta'minotchilarda."""
    return [(p, b) for p, b in rows if b and (
        not side or where[p.id] == side or (where[p.id] == BOTH and (b > 0) == (side == CUSTOMER)))]
