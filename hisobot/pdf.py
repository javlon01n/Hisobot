"""Hisob-faktura va solishtirma dalolatnoma PDF. A4, kirill harfida."""
import os
import re
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

from .config import local, now
from .documents import ADJUST, PARTNER_NAMES, SHOP_NAMES, stamp
from .ledger import balance_for_shop, effect
from .models import Document, Kind, Partner, Shop
from .money import fmt_money, fmt_qty, fmt_som
from .reports import Statement

FONTS = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
]
HEAD = FontFace(emphasis="BOLD", fill_color=(232, 240, 236))
BOLD = FontFace(emphasis="BOLD")


def _fonts() -> tuple[str, str]:
    custom = os.getenv("PDF_FONT"), os.getenv("PDF_FONT_BOLD")
    for regular, bold in ([custom] if all(custom) else []) + FONTS:
        if Path(regular).exists() and Path(bold).exists():
            return regular, bold
    raise RuntimeError("PDF uchun kirill shrift topilmadi: PDF_FONT va PDF_FONT_BOLD ni yozing")


class Page(FPDF):
    def __init__(self, shop: Shop):
        super().__init__()
        self.set_display_mode("default", "default")
        self.pdf_version = "1.4"
        regular, bold = _fonts()
        self.add_font("F", "", regular)
        self.add_font("F", "B", bold)
        self.set_auto_page_break(True, 18)
        self.set_margins(14, 14)
        self.add_page()
        self.text("B", 12, shop.name)
        if shop.requisites:
            self.text("", 9, shop.requisites)
        self.ln(3)

    def done(self) -> bytes:
        """fpdf2 doim qo'shadigan ochilish buyrug'i («/FitH null») bo'shliq bilan almashtiriladi: ba'zi
        telefonlar uni tushunmay, birinchi ochishda oq sahifa ko'rsatishi mumkin. Uzunlik o'zgarmaydi."""
        return re.sub(rb"/OpenAction \[\d+ 0 R /FitH null\]", lambda m: b" " * len(m[0]), bytes(self.output()), count=1)

    def normalize_text(self, text: str) -> str:
        """Shriftda yo'q belgilar (emoji) bo'sh katak bo'lib chiqmasin."""
        return super().normalize_text("".join(c for c in text if ord(c) < 0x10000 and c not in "\ufe0f\u200d"))

    def text(self, style: str, size: int, value: str, align: str = "L") -> None:
        self.set_font("F", style, size)
        self.multi_cell(0, size * 0.5, value, align=align, new_x="LMARGIN", new_y="NEXT")

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("F", "", 8)
        self.set_text_color(120)
        self.cell(0, 6, f"{local(now()):%d.%m.%Y %H:%M}    {self.page_no()}-бет / {{nb}}", align="R")
        self.set_text_color(0)

    def sign(self, left: str, right: str) -> None:
        if self.get_y() > self.h - 45:
            self.add_page()
        self.ln(12)
        self.set_font("F", "", 9)
        half = self.epw / 2
        self.multi_cell(half, 5, f"{left}\n\nИмзо ________________", align="L", new_x="RIGHT", new_y="TOP")
        self.multi_cell(half, 5, f"{right}\n\nИмзо ________________", align="L", new_x="LMARGIN", new_y="NEXT")

    def grid(self, widths, aligns, rows) -> None:
        self.set_font("F", "", 9)
        with self.table(col_widths=widths, text_align=aligns, headings_style=HEAD,
                        line_height=5.5, padding=1) as table:
            for cells, style in rows:
                row = table.row()
                for c in cells:
                    if isinstance(c, tuple):
                        row.cell(c[0], colspan=c[1], style=style)
                    else:
                        row.cell(c, style=style)


def invoice(shop: Shop, doc: Document, before: int | None = None, after: int | None = None,
            for_partner: bool = False) -> bytes:
    p = Page(shop)
    names = PARTNER_NAMES if for_partner else SHOP_NAMES
    p.text("B", 15, f"{'Ҳисоб-фактура' if doc.lines else 'Ҳужжат'} {doc.number}", "C")
    p.text("", 10, stamp(doc), "C")
    if doc.edited_at:
        p.text("", 9, f"Таҳрирланган: {local(doc.edited_at):%d.%m.%Y %H:%M}", "C")
    if doc.cancelled_at:
        p.set_text_color(190, 30, 30)
        p.text("B", 12, "БЕКОР ҚИЛИНГАН", "C")
        p.set_text_color(0)
    p.ln(3)
    p.text("", 10, f"Ҳамкор: {doc.partner.name}")
    p.text("", 10, f"Тури: {names[Kind(doc.kind)]}")
    p.text("", 10, f"Ёзган: {doc.author.name}")
    if doc.note:
        p.text("", 10, f"Изоҳ: {doc.note}")
    p.ln(3)
    rows = []
    if doc.lines:
        rows.append((["№", "Товар", "Миқдор", "Нарх", "Сумма"], None))
        for n, x in enumerate(doc.lines, 1):
            rows.append(([str(n), x.name, fmt_qty(x.qty, x.unit), fmt_money(x.price), fmt_money(x.total)], None))
        if doc.discount:
            rows.append(([("Оралиқ жами", 4), fmt_money(doc.total + doc.discount)], None))
            rows.append(([("Чегирма", 4), fmt_money(doc.discount)], None))
        rows.append(([("Жами, сўм", 4), fmt_money(doc.total)], BOLD))
        p.grid((8, 40, 22, 24, 28), ("CENTER", "LEFT", "RIGHT", "RIGHT", "RIGHT"), rows)
    else:
        p.text("B", 13, f"Сумма: {fmt_som(doc.total)}")
    if before is not None:
        p.ln(4)
        p.text("", 10, f"Олдинги ҳисоб: {_side(before, doc.partner)}")
        p.text("B", 10, f"Янги ҳисоб: {_side(after, doc.partner)}")
    p.sign(shop.name, doc.partner.name)
    return p.done()


def _side(b: int, partner: Partner) -> str:
    """Ikki tomonga ham bir xil o'qiladigan qoldiq."""
    if b == 0:
        return balance_for_shop(0)
    return (f"{partner.name} қарздор: {fmt_som(b)}" if b > 0
            else f"{partner.name}га дўкон қарздор: {fmt_som(-b)}")


def akt(shop: Shop, partner: Partner, st: Statement, number: str = "") -> bytes:
    p = Page(shop)
    p.text("B", 15, f"Солиштирма далолатнома {number}".strip(), "C")
    p.text("", 10, f"{st.start:%d.%m.%Y} – {st.end:%d.%m.%Y}", "C")
    p.ln(2)
    p.text("", 10, f"Дўкон: {shop.name}\nҲамкор: {partner.name}")
    p.ln(2)
    rows = [(["Сана", "Ҳужжат", "Дўкон берди", "Дўкон олди"], None),
            ([("Бошланғич ҳисоб", 2), *_cols(st.opening)], BOLD)]
    for d in st.docs:
        text = f"{d.number}, {SHOP_NAMES[Kind(d.kind)]}"
        for x in d.lines:
            text += f"\n{x.name}: {fmt_qty(x.qty, x.unit)} × {fmt_money(x.price)} = {fmt_money(x.total)}"
        if d.discount:
            text += f"\nЧегирма: {fmt_money(d.discount)}"
        if d.note:
            text += f"\nИзоҳ: {d.note}"
        rows.append(([stamp(d, "\n"), text, *_cols(effect(d))], None))
    rows.append(([("Давр айланмаси", 2), fmt_money(st.given), fmt_money(st.taken)], BOLD))
    rows.append(([("Охирги ҳисоб", 2), *_cols(st.closing)], BOLD))
    p.grid((22, 72, 30, 30), ("LEFT", "LEFT", "RIGHT", "RIGHT"), rows)
    p.ln(3)
    p.text("B", 11, f"{st.end:%d.%m.%Y} ҳолатига: {_side(st.closing, partner)}")
    p.sign(shop.name, partner.name)
    return p.done()


def deals(shop: Shop, start, end, docs: list[Document], kinds=tuple(Kind)) -> bytes:
    """Do'konning davrdagi hamma savdosi."""
    p = Page(shop)
    p.text("B", 15, "Савдо ҳисоботи", "C")
    p.text("", 10, f"{shop.name}\n{start:%d.%m.%Y} – {end:%d.%m.%Y}", "C")
    p.ln(2)
    rows = [(["Сана", "Ҳужжат", "Ҳамкор", "Сумма"], None)]
    for d in docs:
        text = f"{d.number}, {SHOP_NAMES[Kind(d.kind)]}"
        for x in d.lines:
            text += f"\n{x.name}: {fmt_qty(x.qty, x.unit)} × {fmt_money(x.price)} = {fmt_money(x.total)}"
        if d.note:
            text += f"\nИзоҳ: {d.note}"
        rows.append(([stamp(d, "\n"), text, d.partner.name, fmt_money(d.total)], None))
    for k in kinds:
        if k in ADJUST and not any(Kind(d.kind) == k for d in docs):
            continue
        name = SHOP_NAMES[k]
        rows.append(([(f"Жами: {name}", 3), fmt_money(sum(d.total for d in docs if Kind(d.kind) == k))], BOLD))
    p.grid((22, 72, 30, 30), ("LEFT", "LEFT", "LEFT", "RIGHT"), rows)
    return p.done()


def _cols(v: int) -> tuple[str, str]:
    return (fmt_money(v) if v > 0 else "", fmt_money(-v) if v < 0 else "")


def _minus(v: int) -> str:
    return f"{'−' if v < 0 else ''}{fmt_money(abs(v))}"


def profit(shop: Shop, start, end, rows, x) -> bytes:
    """Davrdagi sof foyda: tovarlar, keyin yakun (olingan pul, qarz, xarajat)."""
    p = Page(shop)
    p.text("B", 15, "Соф фойда ҳисоботи", "C")
    p.text("", 10, f"{start:%d.%m.%Y} – {end:%d.%m.%Y}", "C")
    p.ln(2)
    out = [(["Товар", "Миқдор", "Сотув", "Таннарх", "Фойда"], None)]
    for g, t in rows:
        cost, gain = (fmt_money(t.cost), _minus(t.profit)) if t.revenue or t.cost else ("киритилмаган", "—")
        out.append(([g.name, fmt_qty(t.qty, g.unit) if t.qty >= 0 else "−" + fmt_qty(-t.qty, g.unit),
                     _minus(t.revenue + t.unknown), cost, gain], None))
    out.append(([("Жами", 2), _minus(x.sales), fmt_money(x.known.cost) if x.ready else "—",
                 _minus(x.gain) if x.ready else "—"], BOLD))
    p.grid((40, 24, 30, 30, 30), ("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"), out)
    p.ln(5)
    p.text("B", 12, "Якун")
    p.ln(1)
    out = [(["Кўрсаткич", "Сумма, сўм"], None), (["Сотув жами", _minus(x.sales)], BOLD),
           (["   шундан олинган пул", _minus(x.got)], None), (["   шундан қарзда", _minus(x.debt)], None)]
    if x.ready:
        out += [(["Таннарх", fmt_money(x.known.cost)], None),
                (["Фойда: олинган пулдан", _minus(x.gain_got)], None),
                (["Фойда: қарздаги (ҳали олинмаган)", _minus(x.gain_debt)], None),
                (["Жами фойда", _minus(x.gain)], BOLD)]
    out += [([f"Харажат: {k}", "−" + fmt_money(v)], None) for k, v in x.spent]
    name = "Соф зарар" if x.ready and x.net < 0 else "Соф фойда"
    out.append(([name, fmt_money(abs(x.net)) if x.ready else "ҳисоблаб бўлмайди"], BOLD))
    p.grid((100, 54), ("LEFT", "RIGHT"), out)
    p.ln(3)
    p.text("", 9, f"Қарз {local(now()):%d.%m.%Y} ҳолатига. Тўлов савдога боғланмаган бўлса, эски қарздан бошлаб ёпилади.")
    if x.known.unknown:
        p.ln(2)
        p.text("B", 9, f"{fmt_money(x.known.unknown)} сўмлик сотувнинг таннархи киритилмаган, у фойдага қўшилмаган. "
                       "Ботда «Соф фойда» ойнасида товар номи ёзилган «таннархи» тугмасини босиб, қайси хариддан чиққанини ёки эски қолдиқ таннархини ёзинг.")
    return p.done()
