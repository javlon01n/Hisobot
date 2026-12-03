"""Qaytarish: narx so'ralmaydi, savdodagi narxda qaytadi."""
from sqlalchemy import func, select

from hisobot import ledger
from hisobot.models import Document, Kind, Partner
from test_bot import MAIN, STRANGER, t  # noqa: F401
from test_profit import deal, gain, lots, prod
from test_seller import buttons, shop_of


async def ids(t, kind):
    async with t.sessions() as s:
        return list(await s.scalars(select(Document.id).where(Document.kind == kind).order_by(Document.id)))


async def who(t, name):
    return await t.scalar(select(Partner.id).where(Partner.name == name))


async def debt(t, pid):
    async with t.sessions() as s:
        return await ledger.balance(s, await s.get(Partner, pid)) // 100


async def test_sale_return_uses_sale_price(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Сон гўшт 100 кг 100 000")
    await deal(t, shop, "sale", "Али", "Сон гўшт 50 кг 135 000")
    await deal(t, shop, "sale", "Али", "Сон гўшт 10 кг 150 000")
    first, second = await ids(t, Kind.sale)
    ali, meat = await who(t, "Али"), await prod(t, "Сон гўшт")
    out = await t.press(MAIN, "dnew", shop, ali, "ret")
    assert "50 кг × 135 000" in out and "10 кг × 150 000" in out
    assert any(x.startswith("SOT-") and x.endswith("-000001 · Сон гўшт") for x in buttons(t))
    out = await t.press(MAIN, "dret", shop, first, str(meat))
    assert "Нархи: <b>135 000 сўм" in out and "нархи қанча" not in out
    assert "Кўпи билан 50 кг" in await t.say(MAIN, "51")
    out = await t.say(MAIN, "3")
    assert "3 кг × 135 000" in out and "Жами: 405 000 сўм" in out
    assert "рўйхатдан" not in out
    await t.press(MAIN, "dsave")
    assert await debt(t, ali) == 6_750_000 + 1_500_000 - 405_000
    # Tushum, tannarx va qoldiq ham qaytdi.
    assert await gain(t, shop) == (7_845_000, 5_700_000, 2_145_000, 0)
    assert (await lots(t, shop))[0].left_qty == 43_000
    # Endi ko'pi bilan 47 kg qaytadi.
    out = await t.press(MAIN, "dnew", shop, ali, "ret")
    assert "Қайтарса бўлади: 47 кг" in out
    await t.press(MAIN, "dret", shop, first, str(meat))
    assert "Жами: 6 345 000 сўм" in await t.press(MAIN, "dretall", arg="47000")
    out = await t.press(MAIN, "dpick")  # shu yozuvga qo'shilgani ro'yxatda qolmaydi
    assert "135 000" not in out and "150 000" in out
    await t.press(MAIN, "dback")
    await t.press(MAIN, "dsave")
    # Qaytarilgan savdoni bekor qilib bo'lmaydi.
    assert "қайтарилган" in await t.press(MAIN, "dcan2", shop, first)
    for doc in await ids(t, Kind.return_in):
        await t.press(MAIN, "dcan2", shop, doc)
    assert await gain(t, shop) == (8_250_000, 6_000_000, 2_250_000, 0)
    await t.press(MAIN, "dcan2", shop, first)
    assert await debt(t, ali) == 1_500_000


async def test_supplier_return_uses_purchase_price(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Ун 10 қоп 600 000")
    doc, = await ids(t, Kind.purchase)
    farmer, flour = await who(t, "Фермер"), await prod(t, "Ун")
    assert "10 қоп × 600 000" in await t.press(MAIN, "dnew", shop, farmer, "sret")
    await t.press(MAIN, "dret", shop, doc, str(flour))
    assert "Жами: 1 200 000 сўм" in await t.say(MAIN, "2")
    await t.press(MAIN, "dsave")
    assert await debt(t, farmer) == -4_800_000
    lot, = await lots(t, shop)
    assert (lot.left_qty, lot.cost) == (8_000, 480_000_000)


async def test_sheep_return_restores_lot(t):
    """Bir qo'ydan ikki sotuv, biri qaytdi: avval foyda kamayadi, keyin qoplanmagan pul tiklanadi."""
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "1 қўй 6 000 000")
    doc, = await ids(t, Kind.purchase)
    sheep = await prod(t, "қўй")
    await deal(t, shop, "sale", "Али", "Гўшт 50 кг 100 000")
    meat = await prod(t, "Гўшт")
    await t.press(MAIN, "lpart", shop, doc, f"{sheep}-{meat}")
    await deal(t, shop, "sale", "Али", "Гўшт 20 кг 100 000")
    assert await gain(t, shop) == (7_000_000, 6_000_000, 1_000_000, 0)
    first, _ = await ids(t, Kind.sale)
    await t.press(MAIN, "dnew", shop, await who(t, "Али"), "ret")
    await t.press(MAIN, "dret", shop, first, str(meat))
    await t.say(MAIN, "15")
    await t.press(MAIN, "dsave")
    assert await gain(t, shop) == (5_500_000, 5_500_000, 0, 0)
    assert "яна: <b>500 000" in await t.press(MAIN, "lot", shop, doc, str(sheep))


async def test_return_edit_free_and_guards(t):
    shop = await shop_of(t)
    await deal(t, shop, "sale", "Али", "Гўшт 5 кг 100 000")
    await deal(t, shop, "sale", "Вали", "Гўшт 5 кг 110 000")
    first, other = await ids(t, Kind.sale)
    ali, meat = await who(t, "Али"), await prod(t, "Гўшт")
    await t.press(MAIN, "dnew", shop, ali, "ret")
    assert "қайтариб бўлмайди" in await t.press(MAIN, "dret", shop, other, str(meat))  # boshqa mijozniki
    assert "топилмади" in await t.say(MAIN, "йўқ товар")
    assert "Гўшт" in await t.say(MAIN, "гўш")
    await t.press(MAIN, "dret", shop, first, str(meat))
    await t.say(MAIN, "2")
    # Ikkinchi marta saqlansa ham, ayni paytda boshqasi qaytarsa ham sotilganidan oshmaydi.
    await t.press(MAIN, "dsave")
    back, = await ids(t, Kind.return_in)
    await t.press(MAIN, "dedit", shop, back)
    await t.press(MAIN, "dpop", arg="0-1")
    await t.press(MAIN, "dpick")
    await t.press(MAIN, "dret", shop, first, str(meat))
    assert "Жами: 500 000 сўм" in await t.say(MAIN, "5")
    await t.press(MAIN, "dsave")
    assert await debt(t, ali) == 0
    assert "топилмади" in await t.press(MAIN, "dnew", shop, ali, "ret")
    await t.press(MAIN, "dedit", shop, first)
    await t.press(MAIN, "dpop", arg="0-1")
    await t.say(MAIN, "Гўшт 4 кг 100 000")
    assert "қайтарилган" in await t.press(MAIN, "dsave")
    # Botdan oldingi savdo: odatdagidek narxi yoziladi.
    await t.press(MAIN, "dnew", shop, ali, "ret")
    assert "Қайси товар?" in await t.press(MAIN, "dfree")
    assert "90 000" in await t.say(MAIN, "Гўшт 1 кг 90 000")
    await t.press(MAIN, "dsave")
    assert await t.scalar(select(func.count(Document.id)).where(Document.kind == Kind.return_in)) == 2
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "dnew", shop, ali, "ret")
