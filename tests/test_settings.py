from sqlalchemy import select

from hisobot.models import Document
from test_bot import CLIENT, HELPER, MAIN, PHONES, STRANGER, t  # noqa: F401
from test_docs import pay, ready


async def test_settings_and_history(t):
    shop, _ = await ready(t)
    await t.press(MAIN, "sedit", shop, arg="name")
    assert "Янги гўшт" in await t.say(MAIN, "Янги гўшт")
    await t.press(MAIN, "sedit", shop, arg="requisites")
    assert "Тошкент" in await t.say(MAIN, "Тошкент")
    assert "Дўкон номи: Янги гўшт" in await t.press(MAIN, "hist", shop)


async def test_phone_change_moves_access(t):
    shop, pid = await ready(t)
    await t.press(MAIN, "pphone", shop, pid)
    await t.phone(MAIN, PHONES[STRANGER])
    await t.contact(STRANGER)
    assert "Сизга қарзмиз" in await t.press(STRANGER, "cl", id=pid)
    assert "рухсатингиз йўқ" in await t.press(CLIENT, "cl", id=pid)


async def test_question_reaches_main_admin(t):
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_in", "500")
    doc = await t.scalar(select(Document.id))
    await t.press(CLIENT, "ask", pid, doc)
    await t.say(CLIENT, "Бу <нима>?")
    to_boss = [m.text for m in t.bot.session.sent if getattr(m, "chat_id", 0) == MAIN]
    assert "&lt;нима&gt;" in to_boss[0]


async def test_private(t):
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_in", "500")
    doc = await t.scalar(select(Document.id))
    await t.press(MAIN, "mnew", shop)
    await t.phone(MAIN, PHONES[HELPER])
    await t.press(MAIN, "mrole", arg="cashier")
    await t.contact(HELPER)
    await t.contact(STRANGER)
    for who in (HELPER, STRANGER, CLIENT):
        for do, i, arg in (("set", 0, ""), ("sedit", 0, "name"), ("hist", 0, ""), ("pphone", pid, "")):
            assert "рухсатингиз йўқ" in await t.press(who, do, shop, i, arg)
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "ask", pid, doc)


async def test_unknown_text(t):
    assert "/start" in await t.say(STRANGER, "салом")
