"""Sof foyda: partiyalar, maydalab sotish, qaytarish, chegirma, huquq."""
from sqlalchemy import select

from hisobot import profit as P
from hisobot.bot.phone import SKIP
from hisobot.models import Document, Kind, Partner, Product
from test_bot import CLIENT, HELPER, MAIN, STRANGER, t  # noqa: F401
from test_docs import add_helper, ready
from test_reports import pdf_text
from test_seller import buttons, shop_of


async def deal(t, shop, what, name, *lines):
    await t.press(MAIN, "pnew", shop, arg=what)
    await t.say(MAIN, name)
    await t.say(MAIN, SKIP)
    for x in lines:
        await t.say(MAIN, x)
    await t.press(MAIN, "dsave")


async def gain(t, shop):
    async with t.sessions() as s:
        x = (await P.book(s, shop)).total()
        return x.revenue // 100, x.cost // 100, x.profit // 100, x.unknown // 100


async def prod(t, name):
    return await t.scalar(select(Product.id).where(Product.name == name))


async def test_lot_cost_and_profit(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Гўшт 10 кг 80 000")
    await deal(t, shop, "purchase", "Фермер", "Гўшт 10 кг 100 000")
    await deal(t, shop, "sale", "Али", "Гўшт 5 кг 120 000")
    assert await gain(t, shop) == (600_000, 400_000, 200_000, 0)
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    assert "Фойда: <b>200 000 сўм" in await t.press(MAIN, "d", shop, doc)
    assert "Соф фойда: <b>200 000" in await t.press(MAIN, "sh", shop)
    out = await t.press(MAIN, "prof", shop, arg="day")
    assert "600 000 сўм − 400 000 сўм" in out and "200 000" in out
    assert "Қолдиқ: <b>15 кг" in await t.press(MAIN, "stock", shop)
    await t.press(MAIN, "profp", shop, arg="day")
    text = pdf_text(t)
    assert "Соф фойда ҳисоботи" in text and "200 000" in text
    await t.press(MAIN, "profx", shop, arg="day")
    assert "Қайси кундан?" in await t.press(MAIN, "prof", shop, arg="own")
    # Bekor qilinsa, foyda ham, qoldiq ham qaytadi.
    await t.press(MAIN, "dcan2", shop, doc)
    assert await gain(t, shop) == (0, 0, 0, 0)
    assert "Қолдиқ: <b>20 кг" in await t.press(MAIN, "stock", shop)


async def test_whole_bought_parts_sold(t):
    """Mol olinadi, lahm va suyak sotiladi."""
    shop = await shop_of(t)
    await deal(t, shop, "sale", "Али", "Лаҳм 2 кг 150 000", "Суяк 1 кг 50 000")
    assert await gain(t, shop) == (0, 0, 0, 350_000)  # tannarx noma'lum: foyda o'ylab topilmaydi
    assert "Таннархи номаълум" in await t.press(MAIN, "sh", shop)
    lahm, bone = await prod(t, "Лаҳм"), await prod(t, "Суяк")
    assert "хариди йўқ" in await t.press(MAIN, "psrc", shop, lahm)
    await deal(t, shop, "purchase", "Фермер", "Мол 100 кг 90 000")
    cow = await prod(t, "Мол")
    assert "90 000" in await t.press(MAIN, "psrc", shop, lahm, str(cow))
    assert await gain(t, shop) == (0, 0, 0, 350_000)  # moldan oldin sotilgan, unga qo'shilmaydi
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.purchase))
    # Sotuvni tahrirlab, partiyasini tanlasa bo'ladi.
    old = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    await t.press(MAIN, "dedit", shop, old)
    assert "Қайси партиядан" in await t.press(MAIN, "dlots")
    await t.press(MAIN, "dlot", arg=f"0-{doc}-{cow}")
    await t.press(MAIN, "dsave")
    assert await gain(t, shop) == (300_000, 180_000, 120_000, 50_000)
    await t.press(MAIN, "pcost", shop, bone)
    assert "30 000 сўм" in await t.say(MAIN, "30.000")
    assert await gain(t, shop) == (350_000, 210_000, 140_000, 0)
    assert "Қолдиқ: <b>98 кг" in await t.press(MAIN, "prod", shop, cow)
    # O'zi boshqa tovardan olinadigan tovarga bog'lab bo'lmaydi.
    assert "танлаб бўлмайди" in await t.press(MAIN, "psrc", shop, bone, str(lahm))
    assert "танлаб бўлмайди" in await t.press(MAIN, "psrc", shop, cow, str(bone))
    assert "танлаб бўлмайди" in await t.press(MAIN, "psrc", shop, cow, str(cow))
    await t.press(MAIN, "pauto", shop, bone)
    assert (await gain(t, shop))[3] == 50_000


async def test_return_and_discount(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Гўшт 10 кг 80 000")
    await t.press(MAIN, "pnew", shop, arg="sale")
    await t.say(MAIN, "Али")
    await t.say(MAIN, SKIP)
    await t.say(MAIN, "Гўшт 4 кг 100 000")
    await t.press(MAIN, "dask", arg="discount")
    await t.say(MAIN, "10%")
    await t.press(MAIN, "dsave")
    assert await gain(t, shop) == (360_000, 320_000, 40_000, 0)
    pid = await t.scalar(select(Partner.id).where(Partner.name == "Али"))
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    await t.press(MAIN, "dnew", shop, pid, "return_in")
    await t.press(MAIN, "dret", shop, doc, str(await prod(t, "Гўшт")))
    assert "90 000 сўм" in await t.say(MAIN, "1")  # chegirmali, haqiqiy narxi
    await t.press(MAIN, "dsave")
    assert await gain(t, shop) == (270_000, 240_000, 30_000, 0)
    assert "Қолдиқ: <b>7 кг" in await t.press(MAIN, "stock", shop)


async def test_profit_is_private(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "purchase")
    await t.say(MAIN, "Гўшт 10 кг 80 000")
    await t.press(MAIN, "dsave")
    await t.press(MAIN, "dnew", shop, pid, "sale")
    await t.say(MAIN, "Гўшт 1 кг 100 000")
    await t.press(MAIN, "dsave")
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    out = await t.press(CLIENT, "cd", pid, doc)
    assert "фойда" not in out.lower() and "таннарх" not in out.lower()
    await add_helper(t, shop, "cashier")
    assert "фойда" not in (await t.press(HELPER, "d", shop, doc)).lower()
    product = await prod(t, "Гўшт")
    for who in (HELPER, STRANGER, CLIENT):
        for do, i, arg in (("prof", 0, "day"), ("profp", 0, "day"), ("stock", 0, ""), ("prod", product, ""),
                           ("pcost", product, ""), ("psrc", product, ""), ("pauto", product, "")):
            assert "рухсатингиз йўқ" in await t.press(who, do, shop, i, arg), (who, do)


async def lots(t, shop):
    async with t.sessions() as s:
        return (await P.book(s, shop)).lots


async def test_whole_sheep_sold_by_kg(t):
    """1 qo'y 6 000 000 ga olinadi, kilolab sotiladi: avval puli qoplanadi, ortgani foyda."""
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "1 қўй 6. 000.000")
    sheep = await prod(t, "қўй")
    doc = await t.scalar(select(Document.id))
    assert "Очиқ" in await t.press(MAIN, "lots", shop)
    await deal(t, shop, "sale", "Али", "Қўй гўшти 40 кг 100.000")
    meat = await prod(t, "Қўй гўшти")
    assert await gain(t, shop) == (0, 0, 0, 4_000_000)
    assert "белгиланг" in await t.press(MAIN, "lpart", shop, doc, str(sheep))
    await t.press(MAIN, "lpart", shop, doc, f"{sheep}-{meat}")
    out = await t.press(MAIN, "lot", shop, doc, str(sheep))
    assert "Олинди: 6 000 000" in out.replace("<b>", "") and "яна: <b>2 000 000 сўм" in out and "40 кг" in out
    assert await gain(t, shop) == (4_000_000, 4_000_000, 0, 0)
    await deal(t, shop, "sale", "Али", "Қўй гўшти 25 кг 100.000")
    assert await gain(t, shop) == (6_500_000, 6_000_000, 500_000, 0)
    assert "Ҳозирча фойда: <b>500 000" in await t.press(MAIN, "lot", shop, doc, str(sheep))
    # Yangi qo'y: eskisi yopilmaguncha sotuv eskisiga yoziladi.
    await deal(t, shop, "purchase", "Фермер", "1 қўй 5 000 000")
    new = await t.scalar(select(Document.id).order_by(Document.id.desc()))
    assert "Бошқа очиқ партия" in await t.press(MAIN, "lot", shop, new, str(sheep))
    assert "Партия тугадими" in await t.press(MAIN, "lclose", shop, doc, str(sheep))
    assert "Фойда: <b>500 000" in await t.press(MAIN, "lclose2", shop, doc, str(sheep))
    await deal(t, shop, "sale", "Али", "Қўй гўшти 10 кг 100.000")
    a, b = await lots(t, shop)
    assert (a.sold, b.sold) == (650_000_000, 100_000_000) and not a.open and b.open
    # Ikkinchi qo'y zarar bilan tugadi.
    out = await t.press(MAIN, "lclose2", shop, new, str(sheep))
    assert "Зарар: <b>4 000 000" in out
    assert (await gain(t, shop))[2] == 500_000 - 4_000_000
    await t.press(MAIN, "lopen", shop, new, str(sheep))
    assert (await gain(t, shop))[2] == 500_000
    assert "тугаган" in await t.press(MAIN, "lots", shop, arg="done")
    for who in (STRANGER,):
        for do in ("lot", "lclose", "lclose2", "lopen", "lpart"):
            assert "рухсатингиз йўқ" in await t.press(who, do, shop, doc, str(sheep))
        assert "рухсатингиз йўқ" in await t.press(who, "lots", shop)


async def test_ten_sacks_total_price(t):
    """«10 қоп ун 6 000 000» - hammasining narxi. Qoplab sotilsa, har qopdan foyda."""
    shop = await shop_of(t)
    await t.press(MAIN, "pnew", shop, arg="purchase")
    await t.say(MAIN, "База")
    await t.say(MAIN, SKIP)
    assert "60 000 000" in await t.say(MAIN, "10қоб ун 6.000.000")
    out = await t.press(MAIN, "dtot", arg="1")
    assert "600 000" in out and "Жами: 6 000 000 сўм" in out
    await t.press(MAIN, "dsave")
    await deal(t, shop, "sale", "Али", "ун 3 қоп 700 000")
    assert await gain(t, shop) == (2_100_000, 1_800_000, 300_000, 0)
    await deal(t, shop, "sale", "Али", "ун 8 қоп 700 000")  # 11 qop: bittasi xariddan ortiq
    assert await gain(t, shop) == (7_000_000, 6_000_000, 1_000_000, 700_000)
    assert "кўп сотилган" in await t.press(MAIN, "stock", shop)
    assert not (await lots(t, shop))[0].open
    await deal(t, shop, "purchase", "База", "ун 10 қоп 500 000")  # ortiqcha sotilgan qop yangi partiyaga o'tmaydi
    assert await gain(t, shop) == (7_000_000, 6_000_000, 1_000_000, 700_000)
    flour = await prod(t, "ун")
    await t.press(MAIN, "pold", shop, flour)
    assert "550 000" in await t.say(MAIN, "550 000")
    assert await gain(t, shop) == (7_700_000, 6_550_000, 1_150_000, 0)


async def test_new_lot_counts_only_its_own_sales(t):
    """Savdo ketyapti, keyin partiya keldi, keyin ikkinchisi: har birining foydasi alohida."""
    shop = await shop_of(t)
    await deal(t, shop, "sale", "Али", "Сон 10 кг 100 000")  # eski qoldiq
    await deal(t, shop, "purchase", "Фермер", "Мол 1 bosh 2 000 000")
    son, mol = await prod(t, "Сон"), await prod(t, "Мол")
    first = await t.scalar(select(Document.id).where(Document.kind == Kind.purchase))
    await t.press(MAIN, "lpart", shop, first, f"{mol}-{son}")
    await deal(t, shop, "sale", "Али", "Сон 30 кг 100 000")
    assert [x.sold // 100 for x in await lots(t, shop)] == [3_000_000]
    assert await gain(t, shop) == (3_000_000, 2_000_000, 1_000_000, 1_000_000)
    # Nomi boshqa ikkinchi mol: eski bog'lanish saqlanadi.
    await deal(t, shop, "purchase", "Фермер", "Буқа 1 дона 2 500 000")
    buqa = await prod(t, "Буқа")
    second = await t.scalar(select(Document.id).order_by(Document.id.desc()))
    await t.press(MAIN, "lpart", shop, second, f"{buqa}-{son}")
    assert "Бошқа очиқ партия" in await t.press(MAIN, "lot", shop, second, str(buqa))
    await deal(t, shop, "sale", "Али", "Сон 20 кг 100 000")
    assert [x.sold // 100 for x in await lots(t, shop)] == [5_000_000, 0]
    assert "Янгиси келганда" in await t.press(MAIN, "lclose", shop, first, str(mol))
    await t.press(MAIN, "lclose3", shop, first, f"{mol}-{second}")
    a, b = await lots(t, shop)
    assert (a.sold // 100, a.profit // 100, b.sold // 100, b.profit // 100) == (3_000_000, 1_000_000, 2_000_000, -500_000)
    assert not a.open and b.open


async def test_second_lot_of_same_product_asks_to_close(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "1 қўй 5 000 000")
    await t.press(MAIN, "pnew", shop, arg="purchase")
    await t.say(MAIN, "Бозор")
    await t.say(MAIN, SKIP)
    await t.say(MAIN, "1 қўй 6 000 000")
    assert "Эски партия" not in await t.press(MAIN, "dsave")
    sheep = await prod(t, "қўй")
    old, new = [await t.scalar(select(Document.id).order_by(Document.id).offset(n)) for n in (0, 1)]
    assert "топилмади" in await t.press(MAIN, "lclose3", shop, new, f"{sheep}-{old}")  # eskisi yangisidan keyin kelmagan
    for do in ("learly", "lclose3"):
        assert "рухсатингиз йўқ" in await t.press(STRANGER, do, shop, old, f"{sheep}" + (f"-{new}" if do == "lclose3" else ""))
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "pold", shop, sheep)


async def test_sale_asks_which_open_lot(t):
    """Ikki mol ham ochiq: har sotuvda qaysi biridan ekani tanlanadi, qaytarish ham o'shanga."""
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Мол 1 бош 2 000 000")
    mol = await prod(t, "Мол")
    first = await t.scalar(select(Document.id))
    await deal(t, shop, "sale", "Али", "Сон 1 кг 100 000")
    son = await prod(t, "Сон")
    await t.press(MAIN, "lpart", shop, first, f"{mol}-{son}")
    await deal(t, shop, "purchase", "Бозор", "Мол 1 бош 3 000 000")
    second = await t.scalar(select(Document.id).order_by(Document.id.desc()))
    ali = await t.scalar(select(Partner.id).where(Partner.name == "Али"))

    async def sell(qty, lot):
        await t.press(MAIN, "dnew", shop, ali, "sale")
        assert "Қайси партиядан" in await t.say(MAIN, f"Сон {qty} кг 100 000")
        assert "🧺" in await t.press(MAIN, "dlot", arg=f"0-{lot}-{mol}")
        await t.press(MAIN, "dsave")
        return await t.scalar(select(Document.id).order_by(Document.id.desc()))

    sale = await sell(10, second)
    await sell(5, first)
    assert [x.sold // 100 for x in await lots(t, shop)] == [600_000, 1_000_000]
    await t.press(MAIN, "dnew", shop, ali, "ret")
    await t.press(MAIN, "dret", shop, sale, str(son))
    await t.say(MAIN, "4")
    await t.press(MAIN, "dsave")
    assert [x.sold // 100 for x in await lots(t, shop)] == [600_000, 600_000]
    # Eski qoldiqdan sotilgani hech qaysi partiyaga kirmaydi. Begona partiya qabul qilinmaydi.
    await t.press(MAIN, "dnew", shop, ali, "sale")
    await t.say(MAIN, "Сон 2 кг 100 000")
    assert "топилмади" in await t.press(MAIN, "dlot", arg="0-999-1")
    assert "қанчага олгансиз" in await t.press(MAIN, "dlot", arg="0-0-0")
    assert "партиядан эмас" in await t.say(MAIN, "70 000")
    await t.press(MAIN, "dsave")
    assert [x.sold // 100 for x in await lots(t, shop)] == [600_000, 600_000]
    # Bittasi yopilsa, so'ralmaydi.
    await t.press(MAIN, "lclose2", shop, first, str(mol))
    await t.press(MAIN, "dnew", shop, ali, "sale")
    assert "Қайси партиядан" not in await t.say(MAIN, "Сон 1 кг 100 000")
    await t.press(MAIN, "dsave")
    assert [x.sold // 100 for x in await lots(t, shop)] == [600_000, 700_000]


async def test_asks_what_is_sold_after_purchase(t):
    """Xarid saqlangach bot o'zi so'raydi; bir marta aytilsa, keyingi xaridda so'ramaydi."""
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "1 қўй 6 000 000")
    assert "📦 Майдаламайман, ўзини сотаман" in buttons(t)
    sheep, doc = await prod(t, "қўй"), await t.scalar(select(Document.id))
    assert "Бундан чиқадиган" in await t.press(MAIN, "wnew", shop, doc, str(sheep))
    assert "нарх ва сонсиз" in await t.say(MAIN, "гўшт 3 кг 100 000")
    await t.say(MAIN, "Лаҳм, калла, лаҳм")
    assert {"✅ Лаҳм", "✅ калла", "✅ Тайёр"} <= set(buttons(t))
    await t.press(MAIN, "wpart", shop, doc, f"{sheep}-{await prod(t, 'калла')}")
    assert "⬜️ калла" in buttons(t)
    assert "Шундан сотилади: Лаҳм" in await t.press(MAIN, "wok", shop, doc, str(sheep))
    await deal(t, shop, "sale", "Али", "Лаҳм 60 кг 120 000")
    assert await gain(t, shop) == (7_200_000, 6_000_000, 1_200_000, 0)
    await deal(t, shop, "purchase", "Фермер", "1 қўй 6 000 000")
    assert "📦 Майдаламайман, ўзини сотаман" not in buttons(t)


async def test_two_products_asked_in_turn_and_sold_whole(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Ун 10 кг 5 000", "Гуруч 10 кг 20 000")
    doc = await t.scalar(select(Document.id))
    assert "Гуруч" in await t.press(MAIN, "wself", shop, doc, str(await prod(t, "Ун")))
    assert "Ўзи сотилади" in await t.press(MAIN, "wself", shop, doc, str(await prod(t, "Гуруч")))
    await deal(t, shop, "purchase", "Фермер", "Ун 10 кг 5 000")
    assert "📦 Майдаламайман, ўзини сотаман" not in buttons(t)
    for do in ("wself", "wnew", "wok", "wback"):
        await t.press(STRANGER, do, shop, doc, str(await prod(t, "Ун")))
        assert not any("Майдаламайман" in x or "Партия" in x for x in buttons(t))
