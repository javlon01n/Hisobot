from datetime import date, timedelta
from itertools import count

import pytest

from hisobot import access, ledger
from hisobot.access import Denied, Perm
from hisobot.config import now, today
from hisobot.db import connect, create_tables
from hisobot.models import Document, Kind, Member, Partner, Role, Shop, User

PHONE = "+9989000000%02d"
seq = count()


@pytest.fixture
async def s(tmp_path):
    engine, maker = connect(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await create_tables(engine)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def w(s):
    """Ikki do'kon, har rolda bittadan odam va umumiy raqamli hamkor."""
    meat = Shop(name="Гўшт", tariff="small", paid_until=today())
    sugar = Shop(name="Қанд", tariff="small", paid_until=today())
    people = {n: User(telegram_id=i, name=n, phone=PHONE % i)
              for i, n in enumerate(("main", "admin", "cashier", "partner", "sugar"), 1)}
    s.add_all([meat, sugar, *people.values()])
    await s.flush()
    for r in Role:
        s.add(Member(shop_id=meat.id, phone=people[r].phone, role=r))
    s.add(Member(shop_id=sugar.id, phone=people["sugar"].phone, role=Role.main))
    p = Partner(shop_id=meat.id, name="Қассоб", phone=people["partner"].phone, opening=0)
    q = Partner(shop_id=sugar.id, name="Қассоб", phone=people["partner"].phone, opening=0)
    s.add_all([p, q])
    await s.flush()
    return dict(people, meat=meat, sugar_shop=sugar, p=p, q=q)


async def add(s, w, kind, total, partner="p", author="main", day=None):
    part = w[partner]
    n = next(seq)
    d = Document(shop_id=part.shop_id, partner_id=part.id, number=f"T-{n}", kind=kind,
                 doc_date=day or today(), total=total, author_id=w[author].id,
                 request_key=str(n))
    s.add(d)
    await s.flush()
    return d


@pytest.mark.parametrize("kind,sign", [
    (Kind.purchase, -1), (Kind.sale, 1), (Kind.pay_out, 1),
    (Kind.pay_in, -1), (Kind.return_out, 1), (Kind.return_in, -1),
])
async def test_sign(s, w, kind, sign):
    d = await add(s, w, kind, 500)
    assert await ledger.balance(s, w["p"]) == sign * 500 == ledger.effect(d)


async def test_reference_balance(s, w):
    w["p"].opening = -200_060_000
    await add(s, w, Kind.purchase, 506_720_000)
    b = await ledger.balance(s, w["p"])
    assert ledger.balance_for_shop(b) == "Мен қарздорман: 7 067 800 сўм"
    assert ledger.balance_for_partner(b) == "Сизга қарзмиз: 7 067 800 сўм"


async def test_cancelled_is_ignored_and_dates_cut(s, w):
    d = await add(s, w, Kind.sale, 100, day=date(2026, 1, 1))
    await add(s, w, Kind.sale, 50, day=date(2026, 2, 1))
    assert await ledger.balance(s, w["p"], before=date(2026, 2, 1)) == 100
    d.cancelled_at = now()
    await s.flush()
    assert await ledger.balance(s, w["p"]) == 50
    assert ledger.effect(d) == 0


async def test_shop_balances_are_isolated(s, w):
    await add(s, w, Kind.sale, 100)
    await add(s, w, Kind.sale, 999, partner="q", author="sugar")
    rows = await ledger.shop_balances(s, w["meat"].id)
    assert [(p.id, b) for p, b in rows] == [(w["p"].id, 100)]


async def test_other_shop_is_closed(s, w):
    d = await add(s, w, Kind.sale, 100)
    with pytest.raises(Denied):
        await access.require_member(s, w["sugar"], w["meat"].id)
    with pytest.raises(Denied):
        await access.shop_document(s, w["sugar_shop"].id, d.id)
    with pytest.raises(Denied):
        await access.shop_partner(s, w["sugar_shop"].id, w["p"].id)


async def test_partner_sees_only_own_account(s, w):
    d = await add(s, w, Kind.sale, 100)
    assert len(await access.partnerships(s, w["partner"])) == 2
    with pytest.raises(Denied):
        await access.require_partner(s, w["main"], w["p"].id)
    with pytest.raises(Denied):
        await access.require_member(s, w["partner"], w["meat"].id)
    with pytest.raises(Denied):
        await access.partner_document(s, w["q"], d.id)
    assert (await access.partner_document(s, w["p"], d.id)).id == d.id


@pytest.mark.parametrize("who,perm,ok", [
    ("main", Perm.manage, True), ("admin", Perm.manage, False),
    ("admin", Perm.reports, True), ("cashier", Perm.reports, False),
    ("cashier", Perm.catalog, False), ("cashier", Perm.write, True),
])
async def test_roles(s, w, who, perm, ok):
    call = access.require_member(s, w[who], w["meat"].id, perm)
    if ok:
        await call
    else:
        with pytest.raises(Denied):
            await call


async def test_no_phone_or_inactive_member(s, w):
    stranger = User(telegram_id=99, name="x")
    assert await access.memberships(s, stranger) == []
    assert await access.partnerships(s, stranger) == []
    _, m = await access.require_member(s, w["admin"], w["meat"].id)
    m.active = False
    await s.flush()
    with pytest.raises(Denied):
        await access.require_member(s, w["admin"], w["meat"].id)


async def test_cashier_cancel(s, w):
    _, m = await access.require_member(s, w["cashier"], w["meat"].id)
    own = await add(s, w, Kind.sale, 1, author="cashier")
    other = await add(s, w, Kind.sale, 1)
    assert access.can_cancel(m, w["cashier"], own)
    assert not access.can_cancel(m, w["cashier"], other)
    own.created_at = now() - timedelta(hours=25)
    assert not access.can_cancel(m, w["cashier"], own)


@pytest.mark.parametrize("late,writes,grace", [(0, True, False), (7, True, True), (8, False, False)])
async def test_subscription(s, w, late, writes, grace):
    shop = w["meat"]
    shop.paid_until = today() - timedelta(days=late)
    await s.flush()
    assert (access.can_write(shop), access.in_grace(shop)) == (writes, grace)
    if not writes:
        with pytest.raises(Denied):
            await access.require_member(s, w["main"], shop.id, Perm.write)
        await access.require_member(s, w["main"], shop.id, Perm.reports)


async def test_limits(s, w):
    shop = w["meat"]
    with pytest.raises(Denied):
        await access.check_member_limit(s, shop)
    await access.check_partner_limit(s, shop)
    s.add_all(Partner(shop_id=shop.id, name=f"Ҳ{i}") for i in range(9))
    await s.flush()
    with pytest.raises(Denied):
        await access.check_partner_limit(s, shop)
    shop.tariff = "large"
    await access.check_partner_limit(s, shop)
