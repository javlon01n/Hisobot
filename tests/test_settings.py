from zoneinfo import ZoneInfo

from sqlalchemy import select

from hisobot.models import Document, Member
from test_bot import CLIENT, HELPER, MAIN, PHONES, STRANGER, open_shop, t  # noqa: F401
from test_docs import pay, ready
from test_reports import pdf_text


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
    await t.say(MAIN, "Алишер")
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


async def test_admin_name_and_link(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    assert "исмини ёзинг" in await t.press(MAIN, "mnew", shop)
    assert "Аввал исмини" in await t.say(MAIN, "+998900000003")
    assert "Али &lt;1&gt;" in await t.say(MAIN, "Али <1>")
    await t.phone(MAIN, PHONES[HELPER])
    out = await t.press(MAIN, "mrole", arg="admin")
    assert "Админ қўшилди" in out and "Али &lt;1&gt;" in out and "ҳали кирмаган" in out

    def links():
        return [b.url for m in t.bot.session.sent[-2:]
                for row in getattr(getattr(m, "reply_markup", None), "inline_keyboard", None) or []
                for b in row if b.url]

    assert any("start%3Da" in x for x in links())
    mid = await t.scalar(select(Member.id).where(Member.phone == PHONES[HELPER]))
    await t.press(MAIN, "mname", shop, mid)
    assert "Алишер" in await t.say(MAIN, "Алишер")
    assert "Алишер" in await t.press(MAIN, "ml", shop)
    assert "Админ исми: Али" in await t.press(MAIN, "hist", shop)
    for do in ("mone", "mname"):
        assert "рухсатингиз йўқ" in await t.press(STRANGER, do, shop, mid)
    await t.contact(HELPER)
    assert "ботга кирган" in await t.press(MAIN, "mone", shop, mid) and not links()
    await t.press(MAIN, "mdel2", shop, mid)
    assert "топилмади" in await t.press(MAIN, "mone", shop, mid)
    # Qayta qo'shilsa yangi ismi yoziladi.
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, f"Вали {PHONES[HELPER]}")
    assert "Вали" in await t.press(MAIN, "mrole", arg="cashier")


async def test_time_and_zone(t):
    """Yozuv vaqti daqiqasigacha, do'kon tanlagan mintaqada: admin, hamkor va fayllarda bir xil."""
    shop, pid = await ready(t)
    await pay(t, shop, pid, "pay_out", "500")
    doc, made = await t.scalar(select(Document.id)), await t.scalar(select(Document.created_at))

    def at(zone):
        return f"{made.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(zone)):%d.%m.%Y %H:%M}"

    assert "Тошкент" in await t.press(MAIN, "set", shop)
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "szone", shop, arg="1")
    assert "йўқ" in await t.press(MAIN, "szone", shop, arg="99")
    for n, zone in ((1, "Asia/Seoul"), (0, "Asia/Tashkent")):
        assert "ҳозир" in await t.press(MAIN, "szone", shop, arg=str(n))
        async with t.sessions() as s:
            d = await s.get(Document, doc)
            d.doc_date = made.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(zone)).date()
            await s.commit()
        for who, do, sh, i in ((MAIN, "d", shop, doc), (MAIN, "dl", shop, pid), (MAIN, "all", shop, 0),
                               (CLIENT, "cd", pid, doc), (CLIENT, "cdl", 0, pid)):
            out = await t.press(who, do, sh, i)
            assert at(zone) in out and "Таҳрирланган" not in out
    await t.press(MAIN, "dedit", shop, doc)
    await t.press(MAIN, "dask", arg="day")
    await t.press(MAIN, "dday", arg="20251201")
    await t.press(MAIN, "dsave")
    out = await t.press(CLIENT, "cd", pid, doc)
    assert "Таҳрирланган: " in out and f"01.12.2025 (ёзилди {at('Asia/Tashkent')})" in out
    await t.press(MAIN, "dpdf", shop, doc)
    text = pdf_text(t)
    assert "Таҳрирланган" in text and at("Asia/Tashkent") in text
