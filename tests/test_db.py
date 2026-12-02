from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from hisobot.db import connect, create_tables
from hisobot.models import Document, Kind, Partner, Shop, User


@pytest.fixture
async def session(tmp_path):
    engine, maker = connect(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await create_tables(engine)
    async with maker() as s:
        yield s
    await engine.dispose()


def shop(name):
    return Shop(name=name, tariff="small", paid_until=date(2030, 1, 1))


async def test_phone_unique_only_inside_one_shop(session):
    a, b = shop("Гўшт"), shop("Қанд")
    session.add_all([a, b])
    await session.flush()
    phone = "+998901234567"
    session.add_all([Partner(shop_id=x.id, name="Сардор", phone=phone) for x in (a, b)])
    await session.flush()
    session.add(Partner(shop_id=a.id, name="Бошқа", phone=phone))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_same_request_is_saved_once(session):
    a = shop("Гўшт")
    u = User(telegram_id=1, name="Админ")
    session.add_all([a, u])
    await session.flush()
    p = Partner(shop_id=a.id, name="Сардор")
    session.add(p)
    await session.flush()
    for number in ("К-1", "К-2"):
        session.add(Document(
            shop_id=a.id, partner_id=p.id, number=number, kind=Kind.purchase,
            doc_date=date(2026, 12, 3), total=100, author_id=u.id, request_key="same",
        ))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_foreign_keys_are_enforced(session):
    session.add(Partner(shop_id=999, name="Йўқ дўкон"))
    with pytest.raises(IntegrityError):
        await session.flush()
