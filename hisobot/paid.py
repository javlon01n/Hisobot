"""Har savdoning puli qancha olingan, qanchasi qarzda. Saqlanmaydi, hujjatlardan hisoblanadi.

Savdoning o'ziga yozilgan to'lov avval o'sha savdoga, qolgan pullar eng eski qarzdan boshlab yopiladi.
Shu hamkordan olingan tovar ham (to'lanmagan qismi) o'zaro hisob bo'lib qarzni yopadi.
"""
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import expenses, returns
from .models import Document, Kind, Partner
from .profit import Book, Total, book


@dataclass
class Share:
    """Savdo summasi (qaytarilgani ayrilgan) va undan olingan pul."""
    total: int
    got: int = 0

    def of(self, value: int) -> int:
        return value * self.got // self.total if self.total > 0 else value

    def pay(self, value: int) -> int:
        """Yopilganidan ortgan pulni qaytaradi."""
        take = min(value, max(self.total - self.got, 0))
        self.got += take
        return value - take


async def shares(s: AsyncSession, shop_id: int) -> dict[int, Share]:
    docs = list(await s.scalars(select(Document).where(
        Document.shop_id == shop_id, Document.cancelled_at.is_(None)).order_by(Document.doc_date, Document.id)))
    links = await returns._links(s, docs)
    sales = {d.id: Share(d.total) for d in docs if Kind(d.kind) == Kind.sale}
    keys = {f"pay-{i}": i for i in sales}
    debts: dict[int, list[Share]] = {}  # hamkorning qarzlari, eskisidan
    pool: dict[int, int] = {}  # hali taqsimlanmagan puli
    for pid, opening in await s.execute(select(Partner.id, Partner.opening).where(Partner.shop_id == shop_id)):
        debts[pid] = [Share(opening)] if opening > 0 else []
        pool[pid] = max(-opening, 0)
    direct = []
    for d in docs:
        pid, kind = d.partner_id, Kind(d.kind)
        if kind == Kind.sale:
            debts[pid].append(sales[d.id])
        elif kind in (Kind.debt_up, Kind.fix_up):
            debts[pid].append(Share(d.total))
        elif kind == Kind.pay_in and d.request_key in keys:
            direct.append((pid, sales[keys[d.request_key]], d.total))
        elif kind == Kind.return_in:
            sub, run, left = sum(x.total for x in d.lines), 0, d.total
            for n, x in enumerate(d.lines):  # chegirma xuddi foydadagidek bo'linadi
                net = (run + x.total) * d.total // sub - run * d.total // sub
                run += x.total
                src = sales.get(links.get((d.id, n), 0))
                if src:
                    src.total -= net
                    left -= net
            pool[pid] += left
        elif kind in (Kind.pay_out, Kind.return_out):
            pool[pid] -= d.total
        else:  # to'lov, xarid, qarzni kamaytiruvchi yozuvlar
            pool[pid] += d.total
    for pid, share, value in direct:
        pool[pid] += share.pay(value)
    for pid, left in pool.items():
        left = max(left, 0)
        for share in debts[pid]:
            left = share.pay(left)
    return sales


@dataclass
class Summary:
    """Davr yakuni: pul olingani, qarzdagisi, xarajat va sof foyda."""
    known: Total
    sales: int = 0  # tannarxi noma'lumi ham
    got: int = 0
    gain_got: int = 0
    spent: list[tuple[str, int]] = field(default_factory=list)

    @property
    def debt(self) -> int:
        return self.sales - self.got

    @property
    def gain(self) -> int:
        return self.known.profit

    @property
    def gain_debt(self) -> int:
        return self.gain - self.gain_got

    @property
    def spent_total(self) -> int:
        return sum(v for _, v in self.spent)

    @property
    def net(self) -> int:
        return self.gain - self.spent_total

    @property
    def ready(self) -> bool:
        """Tannarxi ma'lum savdo bormi. Bo'lmasa foyda o'ylab topilmaydi."""
        return bool(self.known.revenue or self.known.cost or not self.known.unknown)


async def summary(s: AsyncSession, shop_id: int, start: date, end: date, b: Book | None = None) -> Summary:
    b = b or await book(s, shop_id)
    part = await shares(s, shop_id)
    out = Summary(b.total(start, end), spent=await expenses.by_kind(s, shop_id, start, end))
    sums: dict[int, list[int]] = {}  # savdo bo'yicha yig'iladi, bo'lishda tiyin yo'qolmaydi
    for x in b.period(start, end):
        row = sums.setdefault(x.src, [0, 0])
        row[0] += x.revenue
        row[1] += 0 if x.cost is None else x.revenue - x.cost
    for src, (revenue, gain) in sums.items():
        share = part.get(src) or Share(0)
        out.sales += revenue
        out.got += share.of(revenue)
        out.gain_got += round(share.of(gain) / 100) * 100 if share.total > 0 else gain
    return out
