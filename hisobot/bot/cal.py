"""Sanani yozmasdan tugma bilan tanlash: oylik taqvim."""
from calendar import Calendar
from datetime import date

from ..config import today
from ..money import InputError
from .ui import btn, kb

MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
          "Ноябрь", "Декабрь")
FIRST = date(2000, 1, 1)
EMPTY = btn("·", "nop")


def day_of(text: str) -> date:
    """20261203 -> sana, 202612 -> oyning birinchi kuni."""
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:] or 1))
    except ValueError:
        raise InputError("Бундай сана йўқ") from None


def _month(d: date, shift: int) -> date:
    n = d.year * 12 + d.month - 1 + shift
    return date(n // 12, n % 12 + 1, 1)


def grid(month: date, pick, turn, low: date = FIRST, *extra):
    """`pick(kun)` kun tugmasini, `turn(yozuv, oy)` varaqlash tugmasini yasaydi. Kelajak kunlar bosilmaydi."""
    high, month = today(), month.replace(day=1)
    if not low.replace(day=1) <= month <= high:
        month = high.replace(day=1)
    rows = [[btn(f"📅 {MONTHS[month.month - 1]} {month.year}", "nop")],
            [btn(x, "nop") for x in ("Ду", "Се", "Чо", "Па", "Жу", "Ша", "Як")]]
    for week in Calendar().monthdatescalendar(month.year, month.month):
        rows.append([pick(d) if d.month == month.month and low <= d <= high else EMPTY for d in week])

    def nav(text: str, shift: int):
        to = _month(month, shift)
        return turn(text, to) if low.replace(day=1) <= to <= high else EMPTY

    return kb(*rows, [nav("◀️ Ой", -1), nav("Ой ▶️", 1)], [nav("◀️ Йил", -12), nav("Йил ▶️", 12)], *extra)
