"""Excel fayl: qo'shimcha kutubxonasiz, faqat kerakli qismi.

Matn doim matn bo'lib yoziladi: «=...» deb boshlangan nom formulaga aylanmaydi.
"""
import io
import re
import zipfile
from decimal import Decimal
from xml.sax.saxutils import escape

from .documents import ADJUST, PARTNER_NAMES, SHOP_NAMES, stamp
from .ledger import SIGN, effect
from .models import Document, Kind, Partner, Shop
from .reports import Statement

_BAD = re.compile(r"[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_FILES = {
    "[Content_Types].xml": f'<Types xmlns="{_PKG}/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}.sheet.main+xml"/>'
    f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_TYPE}.worksheet+xml"/>'
    f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}.styles+xml"/></Types>',
    "_rels/.rels": f'<Relationships xmlns="{_PKG}/relationships">'
    f'<Relationship Id="r1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    "xl/workbook.xml": f'<workbook xmlns="{_NS}" xmlns:r="{_REL}"><sheets>'
    '<sheet name="Ҳисобот" sheetId="1" r:id="r1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{_PKG}/relationships">'
    f'<Relationship Id="r1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
    f'<Relationship Id="r2" Type="{_REL}/styles" Target="styles.xml"/></Relationships>',
    # Uslublar: 0 oddiy, 1 qalin, 2 pul, 3 qalin pul
    "xl/styles.xml": f'<styleSheet xmlns="{_NS}">'
    '<numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.##"/></numFmts>'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="164" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyNumberFormat="1"/>'
    '</cellXfs></styleSheet>',
}


def book(rows: list[list], widths: list[int], bold: set[int]) -> bytes:
    """`rows` dagi matn, son (int/Decimal) va None kataklardan bitta varaqli fayl."""
    out = []
    for n, row in enumerate(rows, 1):
        cells = []
        for i, v in enumerate(row):
            ref, b = f"{chr(65 + i)}{n}", int(n - 1 in bold)
            if isinstance(v, (int, Decimal)):
                cells.append(f'<c r="{ref}" s="{2 + b}"><v>{v}</v></c>')
            elif v:
                text = escape(_BAD.sub("", str(v)))
                cells.append(f'<c r="{ref}" s="{b}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>')
        out.append(f'<row r="{n}">{"".join(cells)}</row>')
    cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1))
    sheet = (f'<worksheet xmlns="{_NS}"><cols>{cols}</cols>'
             f'<sheetData>{"".join(out)}</sheetData></worksheet>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in {**_FILES, "xl/worksheets/sheet1.xml": sheet}.items():
            z.writestr(name, _HEAD + body)
    return buf.getvalue()


def _som(tiyin: int) -> Decimal:
    return Decimal(tiyin) / 100


def _deal(d: Document, names) -> list[list]:
    """Bitta hujjat: har tovar alohida qatorda, hujjat jami faqat birinchi qatorda."""
    head = [stamp(d), d.number, names[Kind(d.kind)]]
    lines = [[x.name, Decimal(x.qty) / 1000, x.unit, _som(x.price), _som(x.total)] for x in d.lines] or [[None] * 5]
    note = "; ".join(x for x in (f"Чегирма {_som(d.discount):f} сўм" if d.discount else "", d.note or "") if x)
    return [(head if n == 0 else [None] * 3) + line + ([_som(d.total), note] if n == 0 else [None, None])
            for n, line in enumerate(lines)]


DEAL = ["Сана", "Рақами", "Тури", "Товар", "Миқдор", "Бирлик", "Нарх", "Сумма", "Ҳужжат жами", "Изоҳ"]
WIDTHS = [38, 18, 24, 26, 10, 9, 14, 16, 16, 28]


def statement(shop: Shop, partner: Partner, st: Statement, for_partner: bool, number: str = "") -> bytes:
    names = PARTNER_NAMES if for_partner else SHOP_NAMES
    owed, owe = ("Сиз қарздорсиз", "Сизга қарзмиз") if for_partner else ("У қарздор", "Мен қарздорман")

    def side(b: int) -> list:
        return ["Ҳисоб тенг", 0] if not b else [owed if b > 0 else owe, _som(abs(b))]

    rows = [["Солиштирма далолатнома", number], ["Дўкон", shop.name], ["Ҳамкор", partner.name],
            ["Давр", f"{st.start:%d.%m.%Y} – {st.end:%d.%m.%Y}"], ["Бошида", *side(st.opening)], [],
            DEAL + ["Қолдиқ", ""]]
    bold, b = {0, 4, 6}, st.opening
    for d in st.docs:
        part = _deal(d, names)
        b += effect(d)
        part[0] += [_som(abs(b)), side(b)[0]]
        rows += part
    rows += [[], ["Дўкон берди", None, _som(st.given)], ["Дўкон олди", None, _som(st.taken)],
             ["Охирида", *side(st.closing)]]
    bold |= {len(rows) - 1}
    return book(rows, WIDTHS + [16, 18], bold)


def deals(shop: Shop, start, end, docs: list[Document], kinds=tuple(Kind)) -> bytes:
    """Do'konning davrdagi hamma savdosi."""
    rows = [["Савдо ҳисоботи"], ["Дўкон", shop.name], ["Давр", f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"], [],
            DEAL + ["Ҳамкор"]]
    for d in docs:
        part = _deal(d, SHOP_NAMES)
        part[0].append(d.partner.name)
        rows += part
    rows.append([])
    bold = {0, 4}
    for k in kinds:
        if k in ADJUST and not any(Kind(d.kind) == k for d in docs):
            continue
        rows.append([SHOP_NAMES[k], None, None, None, None, None, None, None,
                     _som(sum(d.total for d in docs if Kind(d.kind) == k))])
        bold.add(len(rows) - 1)
    return book(rows, WIDTHS + [24], bold)


def profit(shop: Shop, start, end, rows, x) -> bytes:
    """Davrdagi sof foyda: tovarlar, keyin yakun."""
    out = [["Соф фойда ҳисоботи"], ["Дўкон", shop.name], ["Давр", f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"], [],
           ["Товар", "Миқдор", "Бирлик", "Сотув", "Таннарх", "Фойда", "Таннархи киритилмаган сотув"]]
    for g, t in rows:
        known = t.revenue or t.cost
        out.append([g.name, Decimal(t.qty) / 1000, g.unit, _som(t.revenue + t.unknown),
                    _som(t.cost) if known else None, _som(t.profit) if known else None, _som(t.unknown)])
    out.append(["Жами", None, None, _som(x.sales), _som(x.known.cost), _som(x.gain), _som(x.known.unknown)])
    bold = {0, 4, len(out) - 1}

    def line(name: str, v: int, strong: bool = False) -> None:
        out.append([name, None, None, _som(v)])
        if strong:
            bold.add(len(out) - 1)

    out.append([])
    line("Сотув жами", x.sales, True)
    line("Шундан олинган пул", x.got)
    line("Шундан қарзда", x.debt)
    if x.ready:
        line("Таннарх", x.known.cost)
        line("Фойда: олинган пулдан", x.gain_got)
        line("Фойда: қарздаги", x.gain_debt)
        line("Жами фойда", x.gain, True)
    for k, v in x.spent:
        line(f"Харажат: {k}", -v)
    if x.ready:
        line("Соф фойда" if x.net >= 0 else "Соф зарар", x.net, True)
    else:
        out.append(["Соф фойда", None, None, "ҳисоблаб бўлмайди"])
    return book(out, [34, 12, 10, 18, 18, 18, 30], bold)
