"""«Гўшт 2 кг 145000» kabi bitta qatorli yozuvni tushunish."""
import re
from dataclasses import dataclass

from .money import InputError, norm_phone, parse_money, parse_qty

UNIT_WORDS = {
    "кг": "кг", "kg": "кг", "кило": "кг", "kilo": "кг", "килограмм": "кг", "kilogramm": "кг",
    "г": "г", "гр": "г", "грамм": "г", "g": "г", "gr": "г", "gramm": "г",
    "т": "т", "тонна": "т", "tonna": "т",
    "дона": "дона", "dona": "дона", "та": "дона", "ta": "дона", "шт": "дона",
    "бош": "бош", "bosh": "бош", "боши": "бош", "boshi": "бош",
    "литр": "литр", "litr": "литр", "л": "литр", "l": "литр", "қоп": "қоп", "qop": "қоп", "қоб": "қоп", "qob": "қоп",
}
_UNITS = "|".join(sorted(UNIT_WORDS, key=len, reverse=True))
# «бир бош мол» -> «1 бош мол»: faqat o'lchov oldida.
WORDS = {w: n for n, pair in enumerate((
    "бир bir", "икки ikki", "уч uch", "тўрт to'rt", "беш besh", "олти olti", "етти yetti", "саккиз sakkiz",
    "тўққиз to'qqiz", "ўн o'n"), 1) for w in pair.split()}
_NUM = r"\d+(?:[.,]\d+)?"
_MONEY = rf"(?:\d{{1,3}}(?: \d{{3}})+(?:,\d{{1,2}})?|[1-9]\d{{0,2}}(?:[.,]\d{{3}})+(?:[.,]\d{{1,2}})?|{_NUM})(?: ?(?:минг|ming|млн|mln))?"
_CURRENCY = r"(?:сўм|сум|so'm|som|sum)(?:дан|dan)?"
_FILL = re.compile(rf"(?<!\S)(?:[xх×*=]|дан|dan|нарх\S*|narx\S*|narh\S*|жами|jami|{_CURRENCY})(?!\S)")
_TOTAL = re.compile(r"(?<!\S)(?:жами|jami)(?!\S)")


@dataclass
class Entry:
    name: str
    qty: str | None  # foydalanuvchi yozgan son va birlik, masalan "750 г"
    unit: str | None
    price: int
    is_total: bool  # summa bir birlikniki emas, jami
    counted: bool = False  # sanab yozilgan, birligi aytilmagan


def _clean(text: str) -> str:
    s = re.sub(r"[‘’ʻʼ`]", "'", text.strip())
    s = re.sub(r"(?<=\d)(?=(?:сўм|сум|so'm|som|sum)\b)", " ", s, flags=re.I)
    s = re.sub(r"(?<=\d)\. +(?=\d{3}(?!\d))", ".", s)  # «6. 000.000»
    s = re.sub(rf"(?<!\S)({'|'.join(WORDS)}) (?=(?:{_UNITS})(?!\S))", lambda m: f"{WORDS[m[1].lower()]} ", s, flags=re.I)
    return re.sub(r"\s+", " ", s)


def parse_line(text: str) -> Entry | None:
    """Nom va summa birga yozilgan bo'lsa Entry, bo'lmasa None."""
    s = _clean(text)
    is_total = bool(_TOTAL.search(s.lower()))
    # Katta-kichik harf faqat solishtirishda e'tiborsiz: nom yozilganicha qoladi.
    s = re.sub(r"\s+", " ", re.sub(_FILL.pattern, " ", s, flags=re.I)).strip(" ,.;:-")
    for pattern in (
        rf"(?P<name>.+?)[ ,:-]+(?P<qty>{_NUM}) ?(?P<unit>{_UNITS})[ ,:-]+(?P<price>{_MONEY})",
        rf"(?P<qty>{_NUM}) ?(?P<unit>{_UNITS}) (?P<name>.*?[^\W\d].*?) (?P<price>{_MONEY})",
        rf"(?P<count>{_NUM}) (?P<name>[^\W\d].*?) (?P<price>{_MONEY})",
        rf"(?P<name>(?:.* )?\S*[^\W\d]\S*) (?P<price>{_MONEY})",
        rf"(?P<name>(?:.* )?\S*[^\W\d]\S*) (?P<qty>{_NUM}) (?P<price>{_MONEY})",
    ):
        m = re.fullmatch(pattern, s, flags=re.I)
        if not m or not re.search(r"[^\W\d]", m["name"]):
            continue
        g = m.groupdict()
        unit = UNIT_WORDS[g["unit"].lower()] if g.get("unit") else None
        if g.get("count"):  # «1 қўй 6 000 000»: birligi yo'q, sanaladigan tovar
            if re.search(r"\d", g["name"]):
                continue
            return Entry(g["name"].strip(" ,.;:-"), g["count"], None, parse_money(g["price"]), is_total, True)
        # «2 145 000» 2 ta 145 000 ham bo'lishi mumkin, «15 000 000» esa faqat bitta summa.
        if not g.get("qty") and len(re.findall(r" \d{3}", g["price"])) > 1 and not re.match(r"\d+ 000", g["price"]):
            raise InputError("Аниқ эмас. Миқдорни бирлиги билан ёзинг: Гўшт 2 кг 145000")
        return Entry(g["name"].strip(" ,.;:-"), g.get("qty"), unit, parse_money(g["price"]), is_total)
    return None


def qty_for(entry: Entry, unit: str) -> int:
    """Miqdor tovar birligida. Miqdor yozilmagan bo'lsa 1."""
    if entry.qty is None:
        return 1000
    return parse_qty(f"{entry.qty} {entry.unit or ''}".strip(), unit)


def unit_for_new(entry: Entry) -> str:
    """Yangi tovarning birligi: yozilgani yoki kg."""
    if entry.counted:
        return "дона"
    return {"г": "кг", "т": "кг", None: "кг"}.get(entry.unit, entry.unit)


def parse_amount_note(text: str) -> tuple[int, str]:
    """To'lov: «140000» yoki «140000 гўшт учун» -> summa va izoh."""
    try:
        return parse_money(text), ""
    except InputError as first:
        s = _clean(text)
        s = re.sub(rf"(?<!\S){_CURRENCY}(?!\S)", " ", s, flags=re.I)
        s = re.sub(r"\s+", " ", s).strip()
        for pattern in (rf"(?P<a>{_MONEY}) (?P<n>[^\d]+)", rf"(?P<n>[^\d]+) (?P<a>{_MONEY})"):
            m = re.fullmatch(pattern, s, flags=re.I)
            if m:
                return parse_money(m["a"]), m["n"].strip(" ,.;:-")[:300]
        raise first


def split_phone(text: str) -> tuple[str, str | None]:
    """«Сардор +998901234567» -> ism va raqam. Faqat raqam bo'lsa, ism bo'sh."""
    s = text.strip()
    m = re.search(r"\+?\d[\d\s()-]{7,}\d$", s)
    if not m:
        return s, None
    return s[:m.start()].strip(" ,.;:-"), norm_phone(m.group())
