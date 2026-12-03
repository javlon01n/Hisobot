"""Do'konchi ko'zi bilan: har bir yo'l boshidan oxirigacha."""
from sqlalchemy import func, select

from hisobot.config import today
from hisobot.bot.phone import SKIP
from hisobot.models import Document, Kind, Line, Member, Partner, PartnerSide, Product
from test_bot import CLIENT, HELPER, MAIN, PHONES, STRANGER, open_shop, t  # noqa: F401
from test_docs import add_helper, ready


def buttons(t):
    out = []
    for m in t.bot.session.sent:
        markup = getattr(m, "reply_markup", None)
        for row in getattr(markup, "inline_keyboard", []) or []:
            out += [b.text for b in row]
    return out


async def shop_of(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    return shop


async def test_partner_survives_start(t):
    """Foydalanuvchi topgan xato: hamkor qo'shilib, /start bosilsa yo'qolardi."""
    shop = await shop_of(t)
    await t.press(MAIN, "go", shop, arg="sale")
    await t.press(MAIN, "pnew", shop, arg="sale")
    assert "телефон рақамини" in await t.say(MAIN, "Сардор")
    await t.say(MAIN, "/start")
    for what in ("sale", "pay", "ret"):
        await t.press(MAIN, "go", shop, arg=what)
        assert "Сардор" in buttons(t)
    for what in ("purchase", "spay", "sret"):  # mijoz xarid bo'limida ko'rinmaydi
        assert "таъминотчи йўқ" in await t.press(MAIN, "go", shop, arg=what)
        assert "Сардор" not in buttons(t)
    assert "Сардор" in await t.press(MAIN, "pl", shop)


async def test_phone_typed_as_name(t):
    shop = await shop_of(t)
    await t.press(MAIN, "pnew", shop, arg="sale")
    assert "исмини ёзинг" in await t.say(MAIN, "+998900000077")
    assert "Қайси товар?" in await t.say(MAIN, "Сардор")
    assert (await t.scalar(select(Partner.phone))) == "+998900000077"
    await t.press(MAIN, "pnew", shop)
    assert "+998901112233" in await t.say(MAIN, "Алишер +998 90 111 22 33")


async def test_name_and_price_in_one_message_then_paid(t):
    shop = await shop_of(t)
    await t.press(MAIN, "pnew", shop, arg="sale")
    await t.say(MAIN, "Сардор")
    await t.say(MAIN, SKIP)
    out = await t.say(MAIN, "Orqa son lahm 2 kg 145000")
    assert "290 000 сўм" in out and "Сақлангач: У қарздор: 290 000 сўм" in out
    assert "Жами: 300 000 сўм" in await t.say(MAIN, "Ёғ 1 кг 10000")
    assert "Пулини олдингизми?" in await t.press(MAIN, "dsave")
    doc = await t.scalar(select(Document.id))
    await t.press(MAIN, "dpart", shop, doc)
    assert "Сонни тушунмадим" in await t.say(MAIN, "abc")
    assert "катта" in await t.say(MAIN, "999999")
    assert "қандай тўланди" in await t.say(MAIN, "100000")
    assert "У қарздор: 200 000 сўм" in await t.press(MAIN, "dpay2", shop, doc, "10000000-0")
    assert "аввал ёзилган" in await t.press(MAIN, "dpay2", shop, doc, "10000000-0")
    assert await t.scalar(select(func.count(Document.id))) == 2
    assert await t.scalar(select(Document.note).where(Document.kind == Kind.pay_in)) == f"Нақд, SOT-{today().year}-000001 учун"


async def test_many_lines_and_bad_line(t):
    shop = await shop_of(t)
    await t.press(MAIN, "pnew", shop, arg="purchase")
    await t.say(MAIN, "Фермер")
    await t.say(MAIN, SKIP)
    assert "тушунмадим" in await t.say(MAIN, "Гўшт 2 кг 100000\nнимадир")
    assert await t.scalar(select(func.count(Product.id))) == 0
    out = await t.say(MAIN, "Гўшт 2 кг 100000\nЁғ 3 кг 20000")
    assert "Жами: 260 000 сўм" in out
    assert "Пулини бердингизми?" in await t.press(MAIN, "dsave")
    assert await t.scalar(select(func.count(Line.id))) == 2


async def test_quick_text_from_menu(t):
    shop = await shop_of(t)
    assert "сотувми ёки харидми" in await t.say(MAIN, "go'sht 2 kg 145000")
    await t.press(MAIN, "go", shop, arg="sale")
    await t.press(MAIN, "pnew", shop, arg="sale")
    await t.say(MAIN, "Сардор")
    assert "290 000 сўм" in await t.say(MAIN, SKIP)
    await t.press(MAIN, "dsave")
    # Hamkor so'ralganda tovar yozilsa ham yo'qolmaydi.
    await t.press(MAIN, "go", shop, arg="sale")
    await t.say(MAIN, "Ёғ 1 кг 5000")
    pid = await t.scalar(select(Partner.id))
    assert "5 000 сўм" in await t.press(MAIN, "dnew", shop, pid, "sale")


async def test_walk_in_customer(t):
    shop = await shop_of(t)
    for _ in range(2):
        assert "Қайси товар?" in await t.press(MAIN, "dwalk", shop, arg="sale")
        await t.say(MAIN, "Гўшт 1 кг 145000")
        await t.press(MAIN, "dsave")
        doc = await t.scalar(select(func.max(Document.id)))
        await t.press(MAIN, "dpay", shop, doc, "14500000")
        assert "Ҳисоб тенг" in await t.press(MAIN, "dpay2", shop, doc, "14500000-1")
    assert await t.scalar(select(func.count(Partner.id))) == 1
    assert "Пул олдим: <b>290 000</b>" in await t.press(MAIN, "sh", shop)
    assert "Оддий харидор" in await t.press(MAIN, "all", shop)


async def test_payment_accepts_amount_with_words(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "pay_in")
    out = await t.say(MAIN, "140000 гўшт учун")
    assert "140 000 сўм" in out and "гўшт учун" in out
    assert "Карта" in await t.press(MAIN, "dmeth", arg="1")
    assert "150 000 сўм" in await t.say(MAIN, "150000")
    assert "Сақланди" in await t.press(MAIN, "dsave")


async def test_start_keeps_unsaved_items(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "sale")
    await t.say(MAIN, "Гўшт 2 кг 145000")
    assert "Сақланмаган ёзув" in await t.say(MAIN, "/start")
    assert "290 000" in await t.press(MAIN, "dback")
    await t.say(MAIN, "/start")
    await t.press(MAIN, "home")
    assert "Сақланмаган" not in await t.say(MAIN, "/start")


async def test_qty_with_price_and_search(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "sale")
    assert "Нимада ўлчанади" in await t.say(MAIN, "Гўшт")
    await t.press(MAIN, "dunit", arg="кг")
    assert "290 000 сўм" in await t.say(MAIN, "2 кг 145000")
    await t.press(MAIN, "go", shop, arg="sale")
    await t.say(MAIN, "қассоб")
    assert "Қассоб <Сардор>" in buttons(t)
    assert "топилмади" in await t.say(MAIN, "йўқ одам")
    await t.press(MAIN, "pl", shop)
    assert "Қассоб" in await t.say(MAIN, "қасс")
    assert "Қассоб" in await t.press(MAIN, "pl", shop, arg="debt")


async def test_opening_name_and_card(t):
    shop, pid = await ready(t)
    assert "икки миллион олти юз сўм" in await t.press(MAIN, "p", shop, pid)
    await t.press(MAIN, "pname", shop, pid)
    assert "Янги ном" in await t.say(MAIN, "Янги ном")
    await t.press(MAIN, "popen", shop, pid)
    assert "Ҳисоб тенг" in await t.press(MAIN, "pside", arg="0")


async def test_new_buttons_are_guarded(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "sale")
    await t.say(MAIN, "Гўшт 1 кг 1000")
    await t.press(MAIN, "dsave")
    doc = await t.scalar(select(Document.id))
    await t.contact(STRANGER)
    for who in (STRANGER, CLIENT):
        for do, i, arg in (("all", 0, ""), ("dwalk", 0, "sale"), ("dpay", doc, "100000"), ("dpart", doc, ""),
                           ("dpay2", doc, "100000-0"), ("pinfo", pid, ""), ("pname", pid, ""), ("popen", pid, "")):
            assert "рухсатингиз йўқ" in await t.press(who, do, shop, i, arg)
    await add_helper(t, shop, "cashier")
    for do in ("pinfo", "pname", "popen"):
        assert "рухсатингиз йўқ" in await t.press(HELPER, do, shop, pid)
    await t.press(HELPER, "dnew", shop, pid, "sale")
    assert "рухсатингиз йўқ" in await t.say(HELPER, "Янги товар 1 кг 1000")
    assert "1 000 сўм" in await t.say(HELPER, "гўшт 1 кг 1000")
    assert PHONES[HELPER]


async def test_no_dead_ends(t):
    """Har bir ekranda kamida bitta tugma bor: foydalanuvchi qotib qolmaydi."""
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "sale")
    await t.say(MAIN, "Гўшт 1 кг 1000")
    await t.press(MAIN, "dsave")
    doc = await t.scalar(select(Document.id))
    for do, i, arg in (("sh", 0, ""), ("pl", 0, ""), ("pl", 0, "debt"), ("p", pid, ""), ("pinfo", pid, ""),
                       ("pname", pid, ""), ("popen", pid, ""), ("all", 0, ""), ("dl", pid, ""), ("d", doc, ""),
                       ("dcan", doc, ""), ("dpart", doc, ""), ("rep", 0, "day"), ("rep", 0, "week"), ("debt", 0, ""),
                       ("ml", 0, ""), ("set", 0, ""), ("hist", 0, ""), ("ak", pid, ""), ("go", 0, "sale"),
                       ("go", 0, "purchase"), ("go", 0, "pay"), ("go", 0, "ret"), ("go", 0, "spay"), ("go", 0, "sret"), ("buy", 0, ""),
                       ("pl", 0, "s"), ("pl", 0, "sd"), ("pl", 0, "c"), ("all", 0, "s"), ("rep", 2, "day"), ("debt", 2, ""),
                       ("ptype", pid, ""), ("dnew", pid, "sale"),
                       ("dnew", pid, "pay"), ("dnew", pid, "ret"), ("dnew", pid, "pay_in"), ("pnew", 0, "sale")):
        await t.press(MAIN, do, shop, i, arg)
        assert buttons(t), do


async def test_partner_phone_step_then_partner_sees_only_own(t):
    """Ism, raqam, savdo. Hamkor shu raqam bilan kirsa, faqat o'z hisobini ko'radi."""
    shop = await shop_of(t)
    await t.press(MAIN, "pnew", shop, arg="sale")
    await t.say(MAIN, "Сардор")
    keyboard = [m.reply_markup.keyboard for m in t.bot.session.sent if hasattr(getattr(m, "reply_markup", None), "keyboard")][0]
    assert not any(b.request_contact for row in keyboard for b in row)  # adashib o'z raqami yuborilmaydi
    assert "Қайси товар?" in await t.phone(MAIN, PHONES[CLIENT])
    await t.say(MAIN, "Гўшт 2 кг 145000")
    assert "ҳали ботга кирмаган" in await t.press(MAIN, "dsave")
    assert any("ҳавола" in x for x in buttons(t))
    await t.press(MAIN, "pnew", shop)
    await t.say(MAIN, "Бошқа одам")
    await t.say(MAIN, SKIP)
    out = await t.contact(CLIENT)
    assert "Сиз қарздорсиз: 290 000 сўм" in out and "Бошқа одам" not in out
    sardor = await t.scalar(select(Partner.id).where(Partner.name == "Сардор"))
    assert "290 000" in await t.press(CLIENT, "cdl", id=sardor)
    await t.press(MAIN, "dnew", shop, sardor, "sale")
    await t.say(MAIN, "Гўшт 1 кг 145000")
    assert "Хабар юборилди" in (await t.press(MAIN, "dsave")).replace("хабар", "Хабар")
    assert [m for m in t.bot.session.sent if getattr(m, "chat_id", 0) == CLIENT]


async def test_phone_step_taken_number(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "pnew", shop)
    await t.say(MAIN, "Янги")
    assert "бошқа ҳамкорга" in await t.phone(MAIN, PHONES[CLIENT])
    assert "Янги" in await t.say(MAIN, SKIP)


async def test_partners_stand_apart(t):
    """Har bir hamkor orasida bo'sh qator bor, tez yozuv har qanday ekranda ishlaydi."""
    shop = await shop_of(t)
    for name in ("Биринчи", "Иккинчи"):
        assert "сотувми ёки харидми" in await t.say(MAIN, "Mol bo‘yin 5kg 135 000")
        await t.press(MAIN, "go", shop, arg="sale")
        await t.press(MAIN, "pnew", shop, arg="sale")
        await t.say(MAIN, name)
        assert "675 000" in await t.say(MAIN, SKIP)
        await t.press(MAIN, "dsave")
    assert "Биринчи\n<b>675 000</b>\n\n👤 Иккинчи" in await t.press(MAIN, "debt", shop)
    for do in ("pl", "sh"):
        assert "</b>\n\n🟢 Иккинчи" in await t.press(MAIN, do, shop)
    for do, arg in (("debt", ""), ("rep", "day"), ("all", ""), ("set", "")):
        await t.press(MAIN, do, shop, arg=arg)
        assert "сотувми ёки харидми" in await t.say(MAIN, "Mol bo‘yin 5kg 135 000")


async def test_purchase_has_its_own_section(t):
    """Mijozlar va ta'minotchilar alohida: ro'yxat, qarz, yozuv va hisobot aralashmaydi."""
    shop = await shop_of(t)
    for name, what, line in (("Мижоз Али", "sale", "Гўшт 1 кг 100 000"), ("Фермер Вали", "purchase", "Мол 2 кг 80 000")):
        await t.press(MAIN, "pnew", shop, arg=what)
        await t.say(MAIN, name)
        await t.say(MAIN, SKIP)
        await t.say(MAIN, line)
        await t.press(MAIN, "dsave")
    for buy, own, other in ((False, "Али", "Вали"), (True, "Вали", "Али")):
        side, n = ("s", 2) if buy else ("c", 1)
        for do, i, arg in (("buy" if buy else "sh", 0, ""), ("pl", 0, side), ("pl", 0, side + "d"), ("all", 0, side),
                           ("rep", n, "day"), ("debt", n, "")):
            out = await t.press(MAIN, do, shop, i, arg)
            assert own in out and other not in out, (do, arg)
    assert "Мен қарздорман: 160 000 сўм" in await t.press(MAIN, "buy", shop)
    both = await t.press(MAIN, "rep", shop, 0, "day")
    assert "Али" in both and "Вали" in both
    # Eski, turi yozilmagan hamkorniki hujjatidan bilinadi.
    async with t.sessions() as s:
        for x in await s.scalars(select(PartnerSide)):
            await s.delete(x)
        await s.commit()
    assert "Вали" not in await t.press(MAIN, "pl", shop, arg="c")
    pid = await t.scalar(select(Partner.id).where(Partner.name == "Мижоз Али"))
    assert "Мижоз (сотаман)" in await t.press(MAIN, "p", shop, pid)
    assert "Иккаласи ҳам" in await t.press(MAIN, "ptype", shop, pid, "b")
    out = await t.press(MAIN, "pl", shop, arg="s")
    assert "Али" in out and "Вали" in out
    # Qarzi ikki bo'limda ikki marta sanalmaydi.
    assert "Али" not in await t.press(MAIN, "buy", shop)
    assert "йўқ" in await t.press(MAIN, "ptype", shop, pid, "z")
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "ptype", shop, pid, "s")
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "buy", shop)
    # Ikkinchi bo'limda shu nom bilan qo'shilsa, yangi hamkor ochilmaydi.
    await t.press(MAIN, "pnew", shop, arg="c")
    await t.say(MAIN, "Фермер Вали")
    assert "Иккаласи ҳам" in await t.say(MAIN, SKIP)
    assert await t.scalar(select(func.count(Partner.id))) == 2


async def test_purchase_list_has_only_whole_goods(t):
    """Xaridda maydalab sotiladigan tovarlar, sotuvda esa butun sigir chiqmaydi."""
    shop = await shop_of(t)
    for name, what, line in (("Али", "sale", "Лаҳм 1 кг 100 000"), ("Фермер", "purchase", "1 сигир 9 000 000"),
                             ("Фермер", "purchase", "Ун 10 қоп 300 000")):
        await t.press(MAIN, "pnew", shop, arg=what)
        await t.say(MAIN, name)
        await t.say(MAIN, SKIP)
        await t.say(MAIN, line)
        await t.press(MAIN, "dsave")
    ids = {x: await t.scalar(select(Product.id).where(Product.name == x)) for x in ("Лаҳм", "сигир")}
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.purchase))
    await t.press(MAIN, "lpart", shop, doc, f"{ids['сигир']}-{ids['Лаҳм']}")
    ali, farmer = [await t.scalar(select(Partner.id).where(Partner.name == x)) for x in ("Али", "Фермер")]
    await t.press(MAIN, "dnew", shop, farmer, "purchase")
    seen = buttons(t)
    assert "сигир (дона)" in seen and "Ун (қоп)" in seen and "Лаҳм (кг)" not in seen
    await t.press(MAIN, "dnew", shop, ali, "sale")
    seen = buttons(t)
    assert "Лаҳм (кг)" in seen and "Ун (қоп)" in seen and "сигир (дона)" not in seen
    await t.press(MAIN, "buy", shop)
    assert not any("Товарлар" in x for x in buttons(t))


async def test_walk_in_can_pay_debt(t):
    """Qarzga olgan oddiy xaridor pul bo'limida ko'rinadi, to'lovi qarzini kamaytiradi."""
    shop = await shop_of(t)
    for x in ("Гўшт 2 кг 100000", "Гўшт 1 кг 100000"):
        await t.press(MAIN, "dwalk", shop, arg="sale")
        await t.say(MAIN, x)
        await t.press(MAIN, "dsave")

    def labels():
        return [b.text for m in t.bot.session.sent for row in getattr(getattr(m, "reply_markup", None), "inline_keyboard", None) or []
                for b in row]

    t.bot.session.sent.clear()
    await t.press(MAIN, "go", shop, arg="pay")
    assert any("Оддий харидор · 🟢 300 000" in x for x in labels())
    out = await t.press(MAIN, "dwalk", shop, arg="pay")
    assert "Қайси савдонинг пули" in out and "300 000" in out
    assert any(x.startswith("SOT-") and x.endswith("· 200 000") for x in labels())
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.sale))
    await t.press(MAIN, "dpart", shop, doc)
    await t.say(MAIN, "200 000")
    await t.press(MAIN, "dpay2", shop, doc, "20000000-0")
    t.bot.session.sent.clear()
    out = await t.press(MAIN, "dwalk", shop, arg="pay")
    assert "100 000" in out and not any(x.endswith("· 200 000") for x in labels())
    pid = await t.scalar(select(Partner.id))
    await t.press(MAIN, "dnew", shop, pid, "pay_in")
    await t.say(MAIN, "100 000")
    assert "Ҳисоб тенг" in await t.press(MAIN, "dsave")


async def test_home_is_short_and_delete_asks(t):
    shop, _ = await ready(t)

    def labels():
        return [b.text for m in t.bot.session.sent for row in getattr(getattr(m, "reply_markup", None), "inline_keyboard", None) or []
                for b in row]

    await t.press(MAIN, "sh", shop)
    assert labels() == ["📤 Сотув", "📥 Харид", "💵 Пул", "↩️ Қайтариш", "👥 Мижозлар ва қарзлар", "☰ Яна"]
    await t.press(MAIN, "more", shop)
    assert {"💹 Соф фойда", "💸 Харажатлар", "🔑 Админлар", "⚙️ Созламалар"} <= set(labels())
    await add_helper(t, shop, "cashier")
    await t.press(HELPER, "more", shop)
    assert labels() == ["🧾 Сотув ёзувлари", "🏠 Бош саҳифа"]
    mid = await t.scalar(select(Member.id).order_by(Member.id.desc()))
    assert "Ростдан ўчирилсинми" in await t.press(MAIN, "mdel", shop, mid)
    assert await t.scalar(select(Member.active).where(Member.id == mid))
    await t.press(MAIN, "mdel2", shop, mid)
    assert not await t.scalar(select(Member.active).where(Member.id == mid))


async def test_walk_in_debtor_name(t):
    shop = await shop_of(t)

    async def sell():
        await t.press(MAIN, "dwalk", shop, arg="sale")
        await t.say(MAIN, "Гўшт 2 кг 100000")
        await t.press(MAIN, "dsave")
        return await t.scalar(select(Document.id).where(Document.kind == Kind.sale).order_by(Document.id.desc()))

    doc = await sell()
    assert "Ким қарзга олди" in await t.press(MAIN, "dwho", shop, doc)
    assert "Қарздор: Али" in await t.say(MAIN, "Али")
    part = await sell()
    assert "Ким қарзга олди" in await t.press(MAIN, "dpay2", shop, part, "5000000-0")
    await t.say(MAIN, "Вали")
    await t.press(MAIN, "dwalk", shop, arg="pay")
    assert any(x.startswith("Али · ") and x.endswith("200 000") for x in buttons(t))
    full = await sell()
    assert "Ким қарзга" not in await t.press(MAIN, "dpay2", shop, full, "20000000-0")
