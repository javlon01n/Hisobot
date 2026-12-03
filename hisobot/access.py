"""Huquqlar va obuna. Har bir amal oldidan shu yerdagi funksiyalar chaqiriladi.

Tugmadan kelgan id ga ishonilmaydi: huquq har safar bazadan, raqam bo'yicha tekshiriladi.
"""
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import now, today, use_zone
from .models import Document, Member, Partner, Role, Shop, User

TRIAL_DAYS = 14
GRACE_DAYS = 7
CASHIER_CANCEL = timedelta(hours=24)


class Denied(Exception):
    """Ruxsat yo'q. Matni foydalanuvchiga ko'rsatiladi."""


class Perm(StrEnum):
    write = "write"  # hujjat kiritish
    catalog = "catalog"  # hamkor va tovar qo'shish
    reports = "reports"  # umumiy kirim-chiqim
    manage = "manage"  # adminlar, sozlamalar, tarix


ROLE_PERMS = {
    Role.main: frozenset(Perm),
    Role.admin: frozenset({Perm.write, Perm.catalog, Perm.reports}),
    Role.cashier: frozenset({Perm.write}),
}


@dataclass(frozen=True)
class Tariff:
    title: str
    partners: int | None  # None = cheksiz
    members: int  # bosh admin bilan birga


TARIFFS = {
    "small": Tariff("10 ҳамкоргача", 10, 1),
    "medium": Tariff("50 ҳамкоргача", 50, 3),
    "large": Tariff("Чексиз", None, 3),
}


def can_write(shop: Shop) -> bool:
    return shop.active and today() <= shop.paid_until + timedelta(days=GRACE_DAYS)


def in_grace(shop: Shop) -> bool:
    """Muddat o'tgan, lekin yozish hali yopilmagan: ogohlantirish ko'rsatiladi."""
    return can_write(shop) and today() > shop.paid_until


async def memberships(s: AsyncSession, user: User) -> list[tuple[Shop, Member]]:
    if not user.phone:
        return []
    q = (
        select(Shop, Member)
        .join(Member, Member.shop_id == Shop.id)
        .where(Member.phone == user.phone, Member.active)
        .order_by(Shop.name)
    )
    return [tuple(r) for r in (await s.execute(q)).all()]


async def partnerships(s: AsyncSession, user: User) -> list[tuple[Shop, Partner]]:
    if not user.phone:
        return []
    q = (
        select(Shop, Partner)
        .join(Partner, Partner.shop_id == Shop.id)
        .where(Partner.phone == user.phone)
        .order_by(Shop.name)
    )
    return [tuple(r) for r in (await s.execute(q)).all()]


async def require_member(
    s: AsyncSession, user: User, shop_id: int, perm: Perm | None = None
) -> tuple[Shop, Member]:
    for shop, member in await memberships(s, user):
        if shop.id != shop_id:
            continue
        use_zone(shop.zone)
        if perm and perm not in ROLE_PERMS[Role(member.role)]:
            raise Denied("Бу амал учун рухсатингиз йўқ")
        if perm in (Perm.write, Perm.catalog) and not can_write(shop):
            raise Denied("Обуна муддати тугаган. Эски маълумотларни кўришингиз мумкин")
        return shop, member
    raise Denied("Бу дўконга рухсатингиз йўқ")


async def require_partner(s: AsyncSession, user: User, partner_id: int) -> tuple[Shop, Partner]:
    """Hamkor sifatida faqat o'z hisobi."""
    for shop, partner in await partnerships(s, user):
        if partner.id == partner_id:
            use_zone(shop.zone)
            return shop, partner
    raise Denied("Бу ҳисобга рухсатингиз йўқ")


async def shop_partner(s: AsyncSession, shop_id: int, partner_id: int) -> Partner:
    p = await s.scalar(
        select(Partner).where(Partner.id == partner_id, Partner.shop_id == shop_id)
    )
    if not p:
        raise Denied("Ҳамкор топилмади")
    return p


async def shop_document(s: AsyncSession, shop_id: int, doc_id: int) -> Document:
    d = await s.scalar(
        select(Document).where(Document.id == doc_id, Document.shop_id == shop_id)
    )
    if not d:
        raise Denied("Ҳужжат топилмади")
    return d


async def partner_document(s: AsyncSession, partner: Partner, doc_id: int) -> Document:
    d = await shop_document(s, partner.shop_id, doc_id)
    if d.partner_id != partner.id:
        raise Denied("Ҳужжат топилмади")
    return d


def can_cancel(member: Member, user: User, doc: Document) -> bool:
    if doc.cancelled_at or doc.shop_id != member.shop_id:
        return False
    if member.role != Role.cashier:
        return True
    return doc.author_id == user.id and now() - doc.created_at <= CASHIER_CANCEL


async def check_partner_limit(s: AsyncSession, shop: Shop) -> None:
    limit = TARIFFS[shop.tariff].partners
    if limit is None:
        return
    count = await s.scalar(select(func.count()).where(Partner.shop_id == shop.id))
    if count >= limit:
        raise Denied(f"Тарифингизда {limit} тагача ҳамкор бўлади")


async def check_member_limit(s: AsyncSession, shop: Shop) -> None:
    limit = TARIFFS[shop.tariff].members
    count = await s.scalar(
        select(func.count()).where(Member.shop_id == shop.id, Member.active)
    )
    if count >= limit:
        raise Denied(f"Тарифингизда {limit} тагача админ бўлади")
