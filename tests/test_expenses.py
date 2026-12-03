"""Xarajatlar (XAR) va sof foyda."""
from sqlalchemy import select

from hisobot.config import today
from hisobot.models import Expense
from test_bot import CLIENT, HELPER, MAIN, STRANGER, t  # noqa: F401
from test_docs import add_helper, ready
from test_profit import deal
from test_reports import excel, pdf_text
from test_seller import shop_of


async def spend(t, shop, n, text):
    await t.press(MAIN, "xnew", shop, arg=str(n))
    await t.say(MAIN, text)
    return await t.press(MAIN, "xsave")


async def test_expense_reduces_net_profit(t):
    shop = await shop_of(t)
    await deal(t, shop, "purchase", "Фермер", "Гўшт 10 кг 80 000")
    await deal(t, shop, "sale", "Али", "Гўшт 5 кг 120 000")
    assert "Соф фойда: <b>200 000" in await t.press(MAIN, "sh", shop)
    out = await spend(t, shop, 0, "50.000 дўкон учун")
    assert f"XAR-{today().year}-000001" in out and "дўкон учун" in out and "Ижара" in out
    assert "XAR" in await spend(t, shop, 1, "250 000")
    out = await t.press(MAIN, "prof", shop, arg="month")
    assert "Жами фойда: <b>200 000" in out and "Харажатлар: <b>300 000" in out and "Соф зарар: <b>100 000" in out
    assert "Зарар: <b>100 000" in await t.press(MAIN, "sh", shop)
    await t.press(MAIN, "profp", shop, arg="month")
    assert "Харажат: Ижара" in pdf_text(t) and "Соф зарар" in pdf_text(t)
    await t.press(MAIN, "profx", shop, arg="month")
    assert "<v>-100000</v>" in excel(t)
    last = await t.scalar(select(Expense.id).order_by(Expense.id.desc()))
    assert "бекор қилинсинми" in await t.press(MAIN, "xcan", shop, last)
    assert "БЕКОР" in await t.press(MAIN, "xcan2", shop, last)
    assert "Соф фойда: <b>150 000" in await t.press(MAIN, "prof", shop, arg="month")
    out = await t.press(MAIN, "exp", shop)
    assert "000001" in out and "000002" in out


async def test_expense_day_and_retype(t):
    shop = await shop_of(t)
    await t.press(MAIN, "xnew", shop, arg="2")
    await t.say(MAIN, "10 000")
    await t.say(MAIN, "20 000")
    assert "санасини танланг" in await t.press(MAIN, "xday")
    assert "15.05.2025" in await t.press(MAIN, "xday", arg="20250515")
    assert "XAR-2025-000001" in await t.press(MAIN, "xsave")
    assert await t.scalar(select(Expense.total)) == 2_000_000


async def test_who_sees_expenses(t):
    shop, _ = await ready(t)
    await spend(t, shop, 0, "10 000")
    x = await t.scalar(select(Expense.id))
    await add_helper(t, shop, "cashier")
    for who in (HELPER, CLIENT, STRANGER):
        for do in ("exp", "xone", "xnew", "xcan", "xcan2"):
            assert "рухсатингиз йўқ" in await t.press(who, do, shop, x)
