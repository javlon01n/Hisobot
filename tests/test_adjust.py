"""Eski qarz (QAR) va hisobni tuzatish (TAZ)."""
from sqlalchemy import select

from hisobot import ledger
from hisobot.config import today
from hisobot.models import Document, Kind, Partner
from test_bot import CLIENT, HELPER, MAIN, t  # noqa: F401
from test_docs import add_helper, ready
from test_reports import pdf_text


async def debt(t, pid):
    async with t.sessions() as s:
        return await ledger.balance(s, await s.get(Partner, pid)) // 100


async def test_old_debt(t):
    shop, pid = await ready(t)
    was = await debt(t, pid)
    assert "Эски қарз" in await t.press(MAIN, "dnew", shop, pid, "adj")
    assert "қайта ёзманг" in await t.press(MAIN, "dnew", shop, pid, "debt_up")
    assert "Сақлангач" in await t.say(MAIN, "300 000")
    assert f"QAR-{today().year}-000001" in await t.press(MAIN, "dsave")
    assert await debt(t, pid) == was + 300_000
    await t.press(MAIN, "dnew", shop, pid, "debt_down")
    await t.say(MAIN, "100.000")
    assert f"QAR-{today().year}-000002" in await t.press(MAIN, "dsave")
    assert await debt(t, pid) == was + 200_000
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.debt_up))
    assert "Эски қарзингиз" in await t.press(CLIENT, "cd", pid, doc)
    await t.press(MAIN, "dpdf", shop, doc)
    assert f"Ҳужжат QAR-{today().year}-000001" in pdf_text(t)
    await t.press(MAIN, "dcan2", shop, doc)
    assert await debt(t, pid) == was - 100_000


async def test_fix_needs_reason(t):
    shop, pid = await ready(t)
    was = await debt(t, pid)
    await t.press(MAIN, "dnew", shop, pid, "fix_down")
    assert "сабабини ёзинг" in await t.say(MAIN, "50 000")
    await t.press(MAIN, "dsave")
    assert await debt(t, pid) == was
    assert "икки марта ёзилган" in await t.say(MAIN, "икки марта ёзилган")
    assert f"TAZ-{today().year}-000001" in await t.press(MAIN, "dsave")
    assert await debt(t, pid) == was - 50_000
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.fix_down))
    await t.press(MAIN, "dedit", shop, doc)
    await t.press(MAIN, "dask", arg="note")
    assert "сабабини ёзинг" in await t.say(MAIN, "-")
    await t.say(MAIN, "70 000 бошқа сабаб")
    await t.press(MAIN, "dnew", shop, pid, "fix_up")
    await t.say(MAIN, "20 000 хато")
    await t.press(MAIN, "dsave")
    assert await debt(t, pid) == was - 30_000
    assert "Тузатиш" in await t.press(MAIN, "rep", shop, 0, "month")
    for do in ("repp", "repx"):
        await t.press(MAIN, do, shop, 0, "month")


async def test_cashier_cannot_adjust(t):
    shop, pid = await ready(t)
    await add_helper(t, shop, "cashier")
    for what in ("adj", "debt_up", "fix_down"):
        assert "рухсатингиз йўқ" in await t.press(HELPER, "dnew", shop, pid, what)
