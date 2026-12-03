from aiogram.methods import SendMessage
from sqlalchemy import func, select

from hisobot.config import today
from hisobot.models import Document, Line, Partner, Product, Shop
from test_bot import (
    CLIENT, HELPER, MAIN, OWNER, PHONES, STRANGER, add_partner, flat, open_shop, t,  # noqa: F401
)


async def ready(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    await add_partner(t, shop)  # boshlang'ich: men qarzdorman 2 000 600
    await t.contact(CLIENT)
    return shop, await t.scalar(select(Partner.id))


async def new_product(t, name, unit="кг"):
    await t.press(MAIN, "dpick")
    await t.press(MAIN, "dnewp")
    await t.say(MAIN, name)
    return await t.press(MAIN, "dunit", arg=unit)


async def reference(t, shop, pid):
    await t.press(MAIN, "dnew", shop, pid, "purchase")
    await new_product(t, "Бикин")
    await t.say(MAIN, "25,15")
    await t.say(MAIN, "128000")
    await new_product(t, "Мол ёғи")
    await t.say(MAIN, "84")
    return await t.say(MAIN, "22 000")


async def test_reference_document_end_to_end(t):
    shop, pid = await ready(t)
    assert "5 067 200 сўм" in await reference(t, shop, pid)
    out = await t.press(MAIN, "dsave")
    assert "Мен қарздорман: 7 067 800 сўм" in out
    to_client = [m for m in t.bot.session.sent if isinstance(m, SendMessage) and m.chat_id == CLIENT]
    assert len(to_client) == 1
    assert "Олдин: Сизга қарзмиз: 2 000 600 сўм" in flat(to_client[0].text)
    assert "Сизга қарзмиз: 7 067 800 сўм" in flat(to_client[0].text)
    assert "Сиздан олинди" in flat(to_client[0].text)


async def test_double_save_writes_once(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dsave")
    assert "эскирган" in await t.press(MAIN, "dsave")
    assert await t.scalar(select(func.count(Document.id))) == 1


async def test_last_price_and_total_mode(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dsave")
    prod = await t.scalar(select(Product.id).where(Product.name == "Бикин"))
    await t.press(MAIN, "dnew", shop, pid, "purchase")
    await t.press(MAIN, "dprod", id=prod)
    await t.say(MAIN, "750 г")
    assert "96 000" in await t.press(MAIN, "dlast")
    await t.press(MAIN, "dpick")
    await t.press(MAIN, "dprod", id=prod)
    await t.say(MAIN, "28,6")
    await t.press(MAIN, "dtotal")
    assert "3 757 000 сўм" in await t.say(MAIN, "3661000")
    await t.press(MAIN, "dsave")
    assert await t.scalar(select(Line.total).order_by(Line.id.desc()).limit(1)) == 366_100_000


async def test_discount_note_date(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dask", arg="discount")
    assert "4 560 480 сўм" in await t.say(MAIN, "10%")
    await t.press(MAIN, "dask", arg="note")
    assert "&lt;b&gt;" in await t.say(MAIN, "<b>")
    await t.press(MAIN, "dask", arg="day")
    assert "бугундан кейин" in await t.say(MAIN, "01.01.2999")
    assert "санасини танланг" in await t.press(MAIN, "dday", arg="202512")
    assert "бугундан кейин" in await t.press(MAIN, "dday", arg="29990101")
    assert "01.12.2025" in await t.press(MAIN, "dday", arg="20251201")
    # Tovar olib tashlansa foiz qolgan summadan qayta hisoblanadi.
    assert "2 897 280 сўм" in await t.press(MAIN, "dpop", arg="1-2")


async def pay(t, shop, pid, kind, amount, who=MAIN):
    await t.press(who, "dnew", shop, pid, kind)
    await t.say(who, amount)
    return await t.press(who, "dsave")


async def test_payment_and_cancel(t):
    shop, pid = await ready(t)
    assert "Ҳисоб тенг" in await pay(t, shop, pid, "pay_out", "2000600")
    doc = await t.scalar(select(Document.id))
    out = await t.press(MAIN, "dcan2", shop, doc)
    assert "БЕКОР ҚИЛИНГАН" in out
    note = [m for m in t.bot.session.sent if getattr(m, "chat_id", 0) == CLIENT][0].text
    note = flat(note)
    assert "Олдин: <b>Ҳисоб тенг</b>" in note and "2 000 600" in note
    assert "бекор қила олмайсиз" in await t.press(MAIN, "dcan2", shop, doc)
    assert "Сизга қарзмиз: 2 000 600 сўм" in await t.press(CLIENT, "cl", id=pid)


async def test_return(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "return_out")
    await t.press(MAIN, "dfree")
    await new_product(t, "Қанд", "қоп")
    await t.say(MAIN, "2")
    await t.say(MAIN, "300")
    assert "Мен қарздорман: 2 000 000 сўм" in await t.press(MAIN, "dsave")


async def test_documents_are_private(t):
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_in", "500")
    doc = await t.scalar(select(Document.id))
    await t.contact(STRANGER)
    for do, sh, i in (("d", shop, doc), ("dl", shop, pid), ("dcan", shop, doc), ("dcan2", shop, doc),
                      ("cd", pid, doc), ("cdl", 0, pid)):
        assert "рухсатингиз йўқ" in await t.press(STRANGER, do, sh, i)
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "dnew", shop, pid, "sale")
    # Hamkor o'z hujjatini ko'radi, lekin o'zgartira olmaydi.
    assert "Сиз пул тўладингиз" in await t.press(CLIENT, "cd", pid, doc)
    assert "рухсатингиз йўқ" in await t.press(CLIENT, "dcan2", shop, doc)


async def test_removed_admin_cannot_save_draft(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    await t.phone(MAIN, PHONES[HELPER])
    await t.press(MAIN, "mrole", arg="admin")
    await t.contact(HELPER)
    await t.press(HELPER, "dnew", shop, pid, "pay_in")
    await t.say(HELPER, "500")
    from hisobot.models import Member
    mid = await t.scalar(select(Member.id).where(Member.phone == PHONES[HELPER]))
    await t.press(MAIN, "mdel2", shop, mid)
    assert "рухсатингиз йўқ" in await t.press(HELPER, "dsave")
    assert await t.scalar(select(func.count(Document.id))) == 0


async def test_stopped_shop_cannot_save(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "dnew", shop, pid, "pay_in")
    await t.say(MAIN, "500")
    await t.press(OWNER, "oact", shop, arg="0")
    assert "Обуна муддати" in await t.press(MAIN, "dsave")
    assert await t.scalar(select(func.count(Shop.id))) == 1


async def test_duplicate_product_name(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dnewp")
    assert "Қанча?" in await t.say(MAIN, "бикин")
    assert await t.scalar(select(func.count(Product.id))) == 2


async def saved(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dsave")
    return shop, pid, await t.scalar(select(Document.id))


async def test_edit_document(t):
    shop, pid, doc = await saved(t)
    assert "5 067 200" in await t.press(MAIN, "dedit", shop, doc)
    assert "Қайси товар" in await t.press(MAIN, "ddel")
    await t.press(MAIN, "dpop", arg="0-2")
    await t.press(MAIN, "dask", arg="note")
    await t.say(MAIN, "тузатилди")
    out = await t.press(MAIN, "dsave")
    assert "1 848 000 сўм" in out and "тузатилди" in out
    note = [flat(m.text) for m in t.bot.session.sent if getattr(m, "chat_id", 0) == CLIENT][0]
    assert "Ҳужжат таҳрирланди" in note and "Нима ўзгарди" in note
    assert "➖ Бикин: 25,15 кг × 128 000 = 3 219 200" in note and "➖ Мол ёғи" not in note
    assert "Жами: 5 067 200 сўм → 1 848 000 сўм" in note and "Изоҳ: йўқ → тузатилди" in note
    assert "Олдин: Сизга қарзмиз: 7 067 800 сўм" in note
    assert "Сизга қарзмиз: 3 848 600 сўм" in note
    assert await t.scalar(select(func.count(Line.id))) == 1
    assert await t.scalar(select(func.count(Document.id))) == 1
    hist = await t.press(MAIN, "hist", shop)
    assert "5 067 200 сўм ўрнига 1 848 000 сўм" in hist and "эски қатор: Бикин, 25,15 кг" in hist


async def test_edit_keeps_totals_discount_and_old_lines(t):
    shop, pid, doc = await saved(t)
    await t.press(MAIN, "dedit", shop, doc)
    await t.press(MAIN, "dask", arg="discount")
    await t.say(MAIN, "1000,50")
    await t.press(MAIN, "dsave")
    await t.press(MAIN, "dedit", shop, doc)
    assert "5 066 199,50 сўм" in await t.press(MAIN, "dsave")
    # O'zgarish bo'lmasa, hamkorga xabar bormaydi.
    assert not [m for m in t.bot.session.sent if getattr(m, "chat_id", 0) == CLIENT]


async def test_edit_payment(t):
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_out", "500")
    doc = await t.scalar(select(Document.id))
    await t.press(MAIN, "dedit", shop, doc)
    await t.press(MAIN, "dask", arg="amount")
    await t.say(MAIN, "600")
    await t.press(MAIN, "dsave")
    assert await t.scalar(select(Document.total)) == 60000


async def add_helper(t, shop, role):
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    await t.phone(MAIN, PHONES[HELPER])
    await t.press(MAIN, "mrole", arg=role)
    await t.contact(HELPER)


async def test_two_editors_do_not_overwrite(t):
    shop, pid, doc = await saved(t)
    await add_helper(t, shop, "admin")
    for who in (MAIN, HELPER):
        await t.press(who, "dedit", shop, doc)
        await t.press(who, "dask", arg="note")
        await t.say(who, f"изоҳ {who}")
    await t.press(MAIN, "dsave")
    assert "бу орада ўзгарган" in await t.press(HELPER, "dsave")
    assert await t.scalar(select(Document.note)) == f"изоҳ {MAIN}"


async def test_edit_is_guarded(t):
    shop, pid, doc = await saved(t)
    await add_helper(t, shop, "cashier")
    assert "таҳрирлай олмайсиз" in await t.press(HELPER, "dedit", shop, doc)
    await t.contact(STRANGER)
    for who in (STRANGER, CLIENT):
        assert "рухсатингиз йўқ" in await t.press(who, "dedit", shop, doc)
    # Tahrir paytida bekor qilingan hujjat saqlanmaydi.
    await t.press(MAIN, "dedit", shop, doc)
    await t.press(MAIN, "dcan2", shop, doc)
    assert "таҳрирлай олмайсиз" in await t.press(MAIN, "dsave")


async def test_stale_delete_button(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dpop", arg="0-2")
    assert "Рўйхат ўзгарган" in await t.press(MAIN, "dpop", arg="0-2")


async def test_lists_show_full_text(t):
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_out", "500")
    await reference(t, shop, pid)
    await t.press(MAIN, "dsave")
    line = "Бикин: 25,15 кг × 128 000 = 3 219 200"
    for who, do, sh, i, kind in ((MAIN, "dl", shop, pid, "Тўлов: пул бердим"), (MAIN, "p", shop, pid, "Харид (кирим)"),
                                 (MAIN, "all", shop, 0, "Қассоб"), (CLIENT, "cdl", 0, pid, "Сизга пул тўланди"),
                                 (CLIENT, "cl", 0, pid, "Сиздан олинди")):
        out = await t.press(who, do, sh, i)
        assert line in out and kind in out and f"TOL-{today().year}-000001" in out and f"KIR-{today().year}-000001" in out and "Жами: 5 067 200 сўм" in out
        if do in ("dl", "all", "cdl"):
            rows = t.bot.session.sent
            labels = [b.text for m in rows for r in getattr(getattr(m, "reply_markup", None), "inline_keyboard", None) or [] for b in r]
            assert any(x.startswith(f"KIR-{today().year}-000001 · ") and x.endswith(" · 5 067 200") for x in labels)
    assert "7 067 300 сўм" in await t.press(MAIN, "pl", shop)


async def test_numbers_go_in_order(t):
    """Har tur o'zicha sanaladi, bekor qilinganda raqam o'zgarmaydi."""
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_out", "500")
    await reference(t, shop, pid)
    assert f"KIR-{today().year}-000001" in await t.press(MAIN, "dsave")
    await pay(t, shop, pid, "pay_out", "700")
    ids = [await t.scalar(select(Document.id).order_by(Document.id).offset(n)) for n in range(3)]
    await t.press(MAIN, "dcan2", shop, ids[0])
    for n, i in zip(("TOL-{}-000001", "KIR-{}-000001", "TOL-{}-000002"), ids):
        assert n.format(today().year) in await t.press(MAIN, "d", shop, i)
        assert n.format(today().year) in await t.press(CLIENT, "cd", pid, i)
