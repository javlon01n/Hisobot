"""Foydaning olingan va qarzdagi qismi."""
from sqlalchemy import select

from hisobot import paid, reports
from hisobot.models import Document, Kind, Partner, Product
from test_bot import MAIN, t  # noqa: F401
from test_profit import deal
from test_reports import excel, pdf_text
from test_seller import shop_of


async def got(t, shop):
    async with t.sessions() as s:
        x = await paid.summary(s, shop, *reports.period("month"))
        return tuple(v // 100 for v in (x.sales, x.got, x.debt, x.gain_got, x.gain_debt, x.gain, x.net))


async def money(t, shop, name, kind, text):
    pid = await t.scalar(select(Partner.id).where(Partner.name == name))
    await t.press(MAIN, "dnew", shop, pid, kind)
    await t.say(MAIN, text)
    await t.press(MAIN, "dsave")


async def test_profit_split_by_money(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Гўшт 100 кг 80 000")
    await deal(t, shop, "sale", "Али", "Гўшт 10 кг 100 000")
    assert await got(t, shop) == (1_000_000, 0, 1_000_000, 0, 200_000, 200_000, 200_000)
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    await t.press(MAIN, "dpay2", shop, doc, "25000000-0")
    assert await got(t, shop) == (1_000_000, 250_000, 750_000, 50_000, 150_000, 200_000, 200_000)
    await deal(t, shop, "sale", "Вали", "Гўшт 5 кг 100 000")
    await money(t, shop, "Вали", "pay_in", "500 000")
    assert await got(t, shop) == (1_500_000, 750_000, 750_000, 150_000, 150_000, 300_000, 300_000)
    out = await t.press(MAIN, "prof", shop, arg="month")
    for line in ("Олинган пул: <b>750 000", "Қарзда: <b>750 000", "Олинган пулдан: <b>150 000", "Соф фойда: <b>300 000"):
        assert line in out
    assert "қарздаги қисми: <b>150 000" in await t.press(MAIN, "sh", shop)
    await t.press(MAIN, "profp", shop, arg="month")
    assert "шундан олинган пул" in pdf_text(t) and "қарздаги" in pdf_text(t)
    await t.press(MAIN, "profx", shop, arg="month")
    assert "Шундан қарзда" in excel(t)


async def test_old_debt_first_and_linked_first(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Гўшт 100 кг 50 000")
    await deal(t, shop, "sale", "Али", "Гўшт 1 кг 100 000")
    await deal(t, shop, "sale", "Али", "Гўшт 2 кг 100 000")
    last = await t.scalar(select(Document.id).where(Document.kind == Kind.sale).order_by(Document.id.desc()))
    await t.press(MAIN, "dpay2", shop, last, "20000000-0")
    async with t.sessions() as s:
        assert [x.got // 100 for x in (await paid.shares(s, shop)).values()] == [0, 200_000]
    await money(t, shop, "Али", "pay_in", "40 000")
    async with t.sessions() as s:
        assert [x.got // 100 for x in (await paid.shares(s, shop)).values()] == [40_000, 200_000]


async def test_return_lowers_debt_not_money(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Гўшт 100 кг 50 000")
    await deal(t, shop, "sale", "Али", "Гўшт 10 кг 100 000")
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    await t.press(MAIN, "dpay2", shop, doc, "50000000-0")
    ali, meat = await t.scalar(select(Partner.id).where(Partner.name == "Али")), await t.scalar(select(Product.id))
    await t.press(MAIN, "dnew", shop, ali, "ret")
    await t.press(MAIN, "dret", shop, doc, str(meat))
    await t.say(MAIN, "5")
    await t.press(MAIN, "dsave")
    assert await got(t, shop) == (500_000, 500_000, 0, 250_000, 0, 250_000, 250_000)


async def test_unknown_cost_is_explained(t):
    shop = await shop_of(t)
    await deal(t, shop, "sale", "Али", "Гўшт 10 кг 100 000")
    out = await t.press(MAIN, "prof", shop, arg="month")
    assert "Жами: <b>1 000 000" in out and "ҳали ҳисоблаб бўлмайди" in out and "таннархи йўқ" in out
    await t.press(MAIN, "profp", shop, arg="month")
    assert "киритилмаган" in pdf_text(t) and "ҳисоблаб бўлмайди" in pdf_text(t)


async def test_whole_cow_by_head(t):
    """«1 bosh» dona bo'ladi, adashib kg bo'lib qolgani tuzatiladi."""
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Qora mol 1 bosh 15.000.000")
    assert await t.scalar(select(Product.unit)) == "бош"
    cow = await t.scalar(select(Product.id))
    await t.press(MAIN, "punit", shop, cow, "кг")
    await deal(t, shop, "sale", "Али", "Сон 47 кг 135 000")
    meat = await t.scalar(select(Product.id).where(Product.name == "Сон"))
    await t.press(MAIN, "psrc", shop, meat, str(cow))
    assert (await got(t, shop))[5] == -14_865_000
    assert "бош" in await t.press(MAIN, "punit", shop, cow)
    await t.press(MAIN, "punit", shop, cow, "бош")
    buy = await t.scalar(select(Document.id).where(Document.kind == Kind.purchase))
    assert "1 бош × 15 000 000" in await t.press(MAIN, "d", shop, buy)
    assert (await got(t, shop))[5] == 0  # 6 345 000 sotildi, mol puli hali qoplanmagan


async def test_unit_is_asked_when_unclear(t):
    shop = await shop_of(t)
    await t.press(MAIN, "pnew", shop, arg="purchase")
    await t.say(MAIN, "Фермер")
    await t.say(MAIN, "⏭ Ҳозирча рақамсиз")
    assert "Нимада ўлчанади" in await t.say(MAIN, "Қора мол 15 000 000\nБуқа 12 000 000")
    assert "Буқа" in await t.press(MAIN, "dunit", arg="бош")
    out = await t.press(MAIN, "dunit", arg="бош")
    assert "1 бош × 15 000 000" in out and "1 бош × 12 000 000" in out
    assert "Сақланди" in await t.press(MAIN, "dsave")
    # Tanish tovar va o'lchovi yozilgani so'ralmaydi.
    await deal(t, shop, "purchase", "Бозор", "Қора мол 2 дона 14 000 000")
    assert await t.scalar(select(Document.total).order_by(Document.id.desc())) == 2_800_000_000
