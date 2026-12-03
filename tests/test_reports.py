from datetime import date
from io import BytesIO
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

import pytest
from aiogram.methods import SendDocument
from pypdf import PdfReader
from sqlalchemy import select

from hisobot import reports, xlsx
from hisobot.config import today
from hisobot.models import Document, Kind, Shop
from hisobot.money import InputError
from test_bot import CLIENT, HELPER, MAIN, PHONES, STRANGER, t  # noqa: F401
from test_docs import pay, ready, reference


def pdf_text(t):
    files = [m for m in t.bot.session.sent if isinstance(m, SendDocument)]
    assert len(files) == 1
    pages = PdfReader(BytesIO(files[0].document.data)).pages
    return " ".join(" ".join(p.extract_text() for p in pages).split())


def span(kind):
    start, end = reports.period("month")
    return f"{kind}{start:%Y%m%d}{end:%Y%m%d}"


def excel(t):
    files = [m for m in t.bot.session.sent if isinstance(m, SendDocument)]
    assert len(files) == 1 and files[0].document.filename.endswith(".xlsx")
    with ZipFile(BytesIO(files[0].document.data)) as z:
        assert z.testzip() is None
        for name in z.namelist():
            fromstring(z.read(name))
        return z.read("xl/worksheets/sheet1.xml").decode()


async def filled(t):
    shop, pid = await ready(t)
    await reference(t, shop, pid)
    await t.press(MAIN, "dsave")
    await pay(t, shop, pid, "pay_out", "1000000")
    return shop, pid


async def test_akt(t):
    shop, pid = await filled(t)
    out = await t.press(MAIN, "ak", shop, pid, "month")
    assert "Бошида: Мен қарздорман: 2 000 600 сўм" in out
    assert "Охирида: Мен қарздорман: 6 067 800 сўм" in out
    await t.press(MAIN, "akf", shop, pid, span("p"))
    text = pdf_text(t)
    act = f"AKT-{today().year}-000001"
    assert f"Солиштирма далолатнома {act}" in text
    assert "5 067 200" in text and "6 067 800" in text and "Мол ёғи" in text
    assert "Сизга қарзмиз: 6 067 800 сўм" in await t.press(CLIENT, "cak", id=pid, arg="month")
    await t.press(CLIENT, "cakf", id=pid, arg=span("p"))
    assert "Охирги ҳисоб" in pdf_text(t)
    assert act in pdf_text(t)  # bir davr, bir raqam
    await t.press(MAIN, "akf", shop, pid, "p2026010120260102")
    assert f"AKT-{today().year}-000002" in pdf_text(t)


async def test_akt_own_dates_and_cancelled(t):
    shop, pid = await filled(t)
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.pay_out))
    await t.press(MAIN, "dcan2", shop, doc)
    assert "Қайси кундан?" in await t.press(MAIN, "ak", shop, pid, "own")
    assert "Қайси кундан?" in await t.press(MAIN, "ak", shop, pid, "own202402")
    labels = [b.text for r in t.bot.session.sent[-2].reply_markup.inline_keyboard for b in r]
    assert "📅 Февраль 2024" in labels and "29" in labels
    d = f"{today():%Y%m%d}"
    assert "Қайси кунгача?" in await t.press(MAIN, "ak", shop, pid, f"s{d}")
    assert "Қайси кунгача?" in await t.press(CLIENT, "cak", 0, pid, f"s{d}{d[:6]}")
    for bad in ("s20260231", "2026023120260301", "2026030120260201", "own202613"):
        assert "сана" in (await t.press(MAIN, "ak", shop, pid, bad)).lower()
    assert "Қайси кундан?" in await t.press(MAIN, "rep", shop, arg="own")
    assert "Қайси кунгача?" in await t.press(MAIN, "rep", shop, arg=f"s{d}")
    assert f"{today():%d.%m.%Y}" in await t.press(MAIN, "rep", shop, arg=d + d)
    out = await t.press(MAIN, "ak", shop, pid, d + d)
    assert "7 067 800" in out and "Ҳужжатлар: 1" in out


async def test_invoice_pdf(t):
    shop, pid = await filled(t)
    doc = await t.scalar(select(Document.id).where(Document.kind == Kind.purchase))
    await t.press(MAIN, "dpdf", shop, doc)
    text = pdf_text(t)
    assert "Олдинги ҳисоб: Қассоб <Сардор>га дўкон қарздор: 2 000 600" in text
    assert "Янги ҳисоб: Қассоб <Сардор>га дўкон қарздор: 7 067 800" in text
    assert f"Ҳисоб-фактура KIR-{today().year}-000001" in text and "25,15 кг" in text and "5 067 200" in text
    await t.press(CLIENT, "cdpdf", pid, doc)
    assert "Сиздан олинди" in pdf_text(t)


async def test_report_and_debts(t):
    shop, pid = await filled(t)
    out = await t.press(MAIN, "rep", shop, arg="day")
    assert "Харид (кирим): 5 067 200 сўм" in out and "Бикин, 25,15 кг" in out
    assert "Мен қарздорман, жами: 6 067 800 сўм" in await t.press(MAIN, "debt", shop)


async def test_private(t):
    shop, pid = await filled(t)
    doc = await t.scalar(select(Document.id))
    await t.contact(STRANGER)
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    await t.phone(MAIN, PHONES[HELPER])
    await t.press(MAIN, "mrole", arg="cashier")
    await t.contact(HELPER)
    for do, a, b, c in (("rep", shop, 0, "day"), ("debt", shop, 0, ""), ("ak", shop, pid, "month"),
                        ("cak", 0, pid, "month"), ("dpdf", shop, doc, ""), ("cdpdf", pid, doc, "")):
        assert "рухсатингиз йўқ" in await t.press(STRANGER, do, a, b, c)
    assert "рухсатингиз йўқ" in await t.press(HELPER, "rep", shop, arg="day")
    assert "рухсатингиз йўқ" in await t.press(HELPER, "debt", shop)


async def test_statements_join(t):
    """Bir davrning oxirgi qoldig'i keyingi davrning boshiga teng."""
    shop, pid = await filled(t)
    from hisobot.access import shop_partner
    async with t.sessions() as s:
        p = await shop_partner(s, shop, pid)
        a = await reports.statement(s, p, date(2000, 1, 1), today())
        b = await reports.statement(s, p, date(2999, 1, 1), date(2999, 1, 2))
        assert a.closing == b.opening == -606_780_000


def test_periods(monkeypatch):
    monkeypatch.setattr(reports, "today", lambda: date(2026, 1, 15))
    assert reports.period("prev") == (date(2025, 12, 1), date(2025, 12, 31))
    assert reports.period("month") == (date(2026, 1, 1), date(2026, 1, 15))
    with pytest.raises(InputError):
        reports.period("2026010520260101")


async def test_long_akt_and_html(t):
    from hisobot import pdf
    from hisobot.access import shop_partner
    shop_id, pid = await filled(t)
    async with t.sessions() as s:
        shop = await s.get(Shop, shop_id)
        p = await shop_partner(s, shop_id, pid)
        st = await reports.statement(s, p, date(2000, 1, 1), today())
        st.docs = st.docs * 60
        assert len(PdfReader(BytesIO(pdf.akt(shop, p, st))).pages) > 3


async def test_excel_for_both_sides(t):
    shop, pid = await filled(t)
    await t.press(MAIN, "akf", shop, pid, span("x"))
    out = excel(t)
    assert "<v>5067200</v>" in out and "Мол ёғи" in out and "<v>25.15</v>" in out
    assert "Мен қарздорман" in out and "<v>6067800</v>" in out
    await t.press(CLIENT, "cakf", id=pid, arg=span("x"))
    out = excel(t)
    assert "Сизга қарзмиз" in out and "Мен қарздорман" not in out
    await t.press(MAIN, "repx", shop, arg="month")
    assert "Савдо ҳисоботи" in excel(t)
    assert f"KIR-{today().year}-000001" in excel(t)
    await t.press(MAIN, "repp", shop, arg="month")
    assert "Савдо ҳисоботи" in pdf_text(t)


async def test_files_are_private(t):
    shop, pid = await filled(t)
    await t.contact(STRANGER)
    for who in (STRANGER, CLIENT):
        for do, i, arg in (("akf", pid, span("x")), ("akf", pid, span("p")), ("repx", 0, "month"), ("repp", 0, "month")):
            assert "рухсатингиз йўқ" in await t.press(who, do, shop, i, arg)
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "cakf", id=pid, arg=span("x"))


def test_excel_text_is_never_formula():
    data = xlsx.book([["=1+1", "a<b>&\x01", 5]], [10], set())
    with ZipFile(BytesIO(data)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet and "=1+1" in sheet and "a&lt;b&gt;&amp;<" in sheet


async def test_pdf_opens_plainly(t):
    """Birinchi ochishda oq chiqmasligi uchun: ochilish buyrug'i yo'q, shriftlar ichida, nom takrorlanmaydi."""
    shop, pid = await filled(t)
    async with t.sessions() as s:
        (await s.get(Shop, shop)).name = "Гўшт 🥩"
        await s.commit()
    await t.press(MAIN, "dpdf", shop, await t.scalar(select(Document.id)))
    f = next(m for m in t.bot.session.sent if isinstance(m, SendDocument)).document
    assert f.data.startswith(b"%PDF-") and f.data.rstrip().endswith(b"%%EOF")
    assert f.filename.startswith("KIR-") and f.filename.endswith(".pdf")
    root = PdfReader(BytesIO(f.data), strict=True).trailer["/Root"]
    assert "/OpenAction" not in root and "/PageLayout" not in root
    assert b"/FontFile2" in f.data
    text = pdf_text(t)
    assert "Гўшт" in text and "🥩" not in text
