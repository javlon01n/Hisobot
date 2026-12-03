from datetime import date

from sqlalchemy import select

from hisobot import documents, numbers
from hisobot.models import Document, Kind, Partner, Shop, User
from tests.test_db import session, shop  # noqa: F401


async def setup(s):
    a, b, u = shop("Гўшт"), shop("Қанд"), User(telegram_id=1, name="Админ")
    s.add_all([a, b, u])
    await s.flush()
    ps = [Partner(shop_id=x.id, name="Сардор") for x in (a, b)]
    s.add_all(ps)
    await s.flush()
    return u, (a, ps[0]), (b, ps[1])


async def test_counter_per_shop_type_and_year(session):  # noqa: F811
    u, a, b = await setup(session)

    async def add(where, kind, day, key):
        doc, _ = await documents.create(session, u, *where, kind, key, amount=100, day=day)
        return doc.number

    assert await add(a, Kind.pay_in, date(2026, 12, 31), "1") == "TOL-2026-000001"
    assert await add(a, Kind.pay_out, date(2026, 12, 31), "2") == "TOL-2026-000002"
    assert await add(a, Kind.pay_in, date(2027, 1, 1), "3") == "TOL-2027-000001"
    assert await add(a, Kind.pay_in, date(2026, 12, 31), "4") == "TOL-2026-000003"
    assert await add(b, Kind.pay_in, date(2027, 1, 1), "5") == "TOL-2027-000001"
    assert await numbers.document(session, a[0].id, Kind.sale, 2027) == "SOT-2027-000001"
    assert await numbers.document(session, a[0].id, Kind.return_out, 2027) == "QAY-2027-000001"


async def test_old_numbers_are_replaced_once(session):  # noqa: F811
    u, (a, p), _ = await setup(session)
    for n, (kind, year) in enumerate(((Kind.sale, 2026), (Kind.pay_in, 2026), (Kind.sale, 2026), (Kind.sale, 2027))):
        session.add(Document(shop_id=a.id, partner_id=p.id, number=f"Ч-00000{n}", kind=kind, doc_date=date(year, 5, 1),
                             total=1, author_id=u.id, request_key=str(n)))
        await session.flush()
    assert await numbers.renumber_old(session) == 4
    got = list(await session.scalars(select(Document.number).order_by(Document.id)))
    assert got == ["SOT-2026-000001", "TOL-2026-000001", "SOT-2026-000002", "SOT-2027-000001"]
    assert await numbers.renumber_old(session) == 0
