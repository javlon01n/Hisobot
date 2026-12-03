"""Pul va miqdor hisobi. Faqat butun sonlar va Decimal, float yo'q.

Pul: tiyin (1 so'm = 100). Miqdor: mingdan bir (1 kg = 1000).
"""
import re
from decimal import ROUND_HALF_UP, Decimal

MAX_MONEY = 10**15  # 10 trillion so'm: bazadagi BIGINT ga bemalol sig'adi
MAX_QTY = 10**11  # 100 million birlik


class InputError(ValueError):
    """Foydalanuvchi noto'g'ri yozgan qiymat. Matni foydalanuvchiga ko'rsatiladi."""


_NUM = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_GROUPED = re.compile(r"[0-9]{1,3}(?: [0-9]{3})+(?:\.[0-9]+)?")
# 100.000 yoki 1,250,000: nuqta/verguldan keyin roppa-rosa 3 raqam bo'lsa, bu minglik.
_THOUSANDS = re.compile(r"([1-9][0-9]{0,2}(?:([.,])[0-9]{3})(?:\2[0-9]{3})*)((?!\2)[.,][0-9]{1,2})?")


def _join_thousands(text: str) -> str:
    m = _THOUSANDS.fullmatch(text.strip())
    return re.sub(r"[.,]", "", m[1]) + (m[3] or "") if m else text


def _decimal(text: str) -> Decimal:
    s = re.sub(r"[\s'’_]+", " ", text.strip()).replace(",", ".")
    if _GROUPED.fullmatch(s):
        s = s.replace(" ", "")
    if not _NUM.fullmatch(s) or len(s) > 24:
        raise InputError("Сонни тушунмадим. Масалан: 128000 ёки 25,15")
    return Decimal(s)


def _to_int(value: Decimal, scale: int, error: str) -> int:
    scaled = value * scale
    if scaled != scaled.to_integral_value():
        raise InputError(error)
    return int(scaled)


def parse_money(text: str, *, allow_zero: bool = False) -> int:
    """'128 000', '128.000', '128000,50', '128 минг', '2,5 млн' -> tiyin."""
    s = re.sub(r"(?<=\d)\. +(?=\d{3}(?!\d))", ".", text.lower().strip())  # «6. 000.000»
    s = re.sub(r"\s*(сўм|сум|so'm|so‘m|som)\.?$", "", s)
    mult = 1
    m = re.search(r"\s*(минг|ming|млн|mln)\.?$", s)
    if m:
        mult = 1000 if m.group(1) in ("минг", "ming") else 1_000_000
        s = s[: m.start()]
    else:
        s = _join_thousands(s)
        if re.search(r"[.,][0-9]{3,}$", s):  # 100.0000: nol ortiqcha yozilgan, taxmin qilmaymiz
            raise InputError("Суммани тушунмадим. Масалан: 100 000 ёки 100.000")
    value = _to_int(_decimal(s) * mult, 100, "Тийин 2 хонадан ошмасин. Масалан: 128000,50")
    if value == 0 and not allow_zero:
        raise InputError("Сумма нолдан катта бўлсин")
    if value > MAX_MONEY:
        raise InputError("Сумма жуда катта")
    return value


def parse_qty(text: str, unit: str) -> int:
    """'25,15' -> 25150; kg tovarda '750 г' -> 750; '2 т' -> 2 000 000."""
    s = text.lower().strip()
    mult = Decimal(1)
    m = re.search(r"\s*([a-zа-яўқғҳ]+)\.?$", s)
    if m:
        word = m.group(1)
        s = s[: m.start()]
        latin = {"кг": "kg", "литр": "l", "дона": "dona", "қоп": "qop", "бош": "bosh"}.get(unit)
        if unit == "кг" and word in ("г", "гр", "грамм", "g", "gr", "gramm"):
            mult = Decimal("0.001")
        elif unit == "кг" and word in ("т", "тонна", "t", "tonna"):
            mult = Decimal(1000)
        elif unit in ("бош", "дона") and word in ("бош", "bosh", "дона", "dona", "та", "ta"):
            pass  # 1 bosh va 1 dona bir xil
        elif word not in (unit, latin):
            raise InputError(f"Бу товар «{unit}» билан ўлчанади")
    if unit in ("дона", "бош", "қоп"):  # 1.000 дона - ming dona, lekin 1.500 кг - bir yarim kilo
        s = _join_thousands(s)
    value = _to_int(_decimal(s) * mult, 1000, "Миқдор 0,001 дан майда бўлмасин")
    if value == 0:
        raise InputError("Миқдор нолдан катта бўлсин")
    if value > MAX_QTY:
        raise InputError("Миқдор жуда катта")
    return value


def line_total(qty: int, price: int) -> int:
    """Miqdor × narx, yarim tiyin yuqoriga."""
    total = (qty * price * 2 + 1000) // 2000
    if total > MAX_MONEY:
        raise InputError("Сумма жуда катта")
    return total


def price_from_total(total: int, qty: int) -> int:
    """Faqat ko'rsatish uchun narx. Saqlangan summa o'zgarmaydi."""
    return (total * 2000 + qty) // (qty * 2)


def parse_discount(text: str, subtotal: int) -> int:
    """Chegirma: summa yoki '10%'."""
    s = text.strip()
    if s.endswith("%"):
        raw = Decimal(subtotal) * _decimal(s[:-1]) / 100
        value = int(raw.quantize(Decimal(1), ROUND_HALF_UP))
    else:
        value = parse_money(s, allow_zero=True)
    if value and value >= subtotal:
        raise InputError("Чегирма ҳужжат суммасидан кичик бўлсин")
    return value


def _group(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def fmt_money(tiyin: int) -> str:
    sign = "−" if tiyin < 0 else ""
    som, t = divmod(abs(tiyin), 100)
    return f"{sign}{_group(som)}" + (f",{t:02d}" if t else "")


def fmt_som(tiyin: int) -> str:
    return fmt_money(tiyin) + " сўм"


def fmt_qty(qty: int, unit: str = "") -> str:
    whole, frac = divmod(qty, 1000)
    tail = "," + f"{frac:03d}".rstrip("0") if frac else ""
    return f"{_group(whole)}{tail} {unit}".strip()


_ONES = " бир икки уч тўрт беш олти етти саккиз тўққиз".split(" ")
_TENS = " ўн йигирма ўттиз қирқ эллик олтмиш етмиш саксон тўқсон".split(" ")


def words(tiyin: int) -> str:
    """Summa so'z bilan: 5 700 000 -> «беш миллион етти юз минг сўм»."""
    som, t = divmod(abs(tiyin), 100)
    out = []
    for power, name in ((12, "триллион"), (9, "миллиард"), (6, "миллион"), (3, "минг"), (0, "")):
        n = som // 10**power % 1000
        if n:
            h, rest = divmod(n, 100)
            out += [_ONES[h] + " юз" if h else "", _TENS[rest // 10], _ONES[rest % 10], name]
    text = " ".join(x for x in out if x) or "нол"
    return f"{text} сўм" + (f" {t} тийин" if t else "")


def norm_phone(text: str) -> str:
    """Raqamni +998901234567 ko'rinishiga keltiradi."""
    d = re.sub(r"[\s()+\-.]", "", text)
    if len(d) == 9 and not text.strip().startswith("+"):
        d = "998" + d
    if d.startswith("0"):
        raise InputError("Рақамни давлат коди билан ёзинг. Масалан: +998901234567")
    if not re.fullmatch(r"[0-9]{10,15}", d):
        raise InputError("Рақамни тушунмадим. Масалан: +998901234567")
    return "+" + d
