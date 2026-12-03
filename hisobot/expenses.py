"""Xarajatlar (XAR): ijara, ish haqi va boshqalar. Sof foydadan ayriladi, hamkor hisobiga tegmaydi."""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import numbers
from .access import Denied
from .config import now
from .models import Expense, Shop, User
from .money import InputError, fmt_som
from .shops import audit, lock_shop

TYPES = ("Ижара", "Иш ҳақи", "Транспорт", "Свет, газ, сув", "Солиқ", "Овқат", "Таъмирлаш", "Бошқа")


async def create(s: AsyncSession, user: User, shop: Shop, kind: str, total: int, note: str, day: date,
                 key: str) -> Expense:
    """Bir xil `key` ikkinchi marta yozilmaydi."""
    if kind not in TYPES:
        raise Denied("Бундай харажат тури йўқ")
    if total <= 0:
        raise InputError("Суммани ёзинг")
    await lock_shop(s, shop.id)
    old = await s.scalar(select(Expense).where(Expense.request_key == key, Expense.shop_id == shop.id))
    if old:
        return old
    x = Expense(shop_id=shop.id, number=await numbers.expense(s, shop.id, day.year), day=day, kind=kind,
                total=total, note=note[:300] or None, author_id=user.id, request_key=key)
    x.author = user
    s.add(x)
    await s.flush()
    audit(s, shop.id, user, f"{x.number} харажат: {kind}, {fmt_som(total)}")
    return x


async def get(s: AsyncSession, shop_id: int, id_: int) -> Expense:
    x = await s.scalar(select(Expense).where(Expense.id == id_, Expense.shop_id == shop_id))
    if not x:
        raise Denied("Харажат топилмади")
    return x


async def cancel(s: AsyncSession, user: User, shop: Shop, id_: int) -> Expense:
    await lock_shop(s, shop.id)
    x = await get(s, shop.id, id_)
    if not x.cancelled_at:
        x.cancelled_at, x.cancelled_by = now(), user.id
        audit(s, shop.id, user, f"{x.number} харажат бекор қилинди, {fmt_som(x.total)}")
        await s.flush()
    return x


def _active(shop_id: int, start: date, end: date):
    return Expense.shop_id == shop_id, Expense.cancelled_at.is_(None), Expense.day.between(start, end)


async def by_kind(s: AsyncSession, shop_id: int, start: date, end: date) -> list[tuple[str, int]]:
    total = func.sum(Expense.total)
    rows = await s.execute(select(Expense.kind, total).where(*_active(shop_id, start, end))
                           .group_by(Expense.kind).order_by(total.desc()))
    return [(k, int(v)) for k, v in rows]


async def total(s: AsyncSession, shop_id: int, start: date, end: date) -> int:
    return int(await s.scalar(select(func.coalesce(func.sum(Expense.total), 0)).where(*_active(shop_id, start, end))))


async def recent(s: AsyncSession, shop_id: int, page: int, size: int) -> tuple[list[Expense], int]:
    n = await s.scalar(select(func.count()).where(Expense.shop_id == shop_id))
    rows = await s.scalars(select(Expense).where(Expense.shop_id == shop_id)
                           .order_by(Expense.day.desc(), Expense.id.desc()).offset(page * size).limit(size))
    return list(rows), n
