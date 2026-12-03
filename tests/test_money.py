import pytest

from hisobot.money import (
    InputError, fmt_money, fmt_qty, line_total, norm_phone, parse_discount,
    parse_money, parse_qty, price_from_total,
)


def test_reference_document():
    """Namunadagi ЯТВ000001825 hujjati."""
    a = line_total(parse_qty("25,15", "кг"), parse_money("128 000"))
    b = line_total(parse_qty("84", "кг"), parse_money("22000"))
    assert (a, b) == (321_920_000, 184_800_000)
    assert fmt_money(a + b) == "5 067 200"


@pytest.mark.parametrize("text,out", [
    ("128000", 12_800_000), ("128 000,50", 12_800_050), ("128 минг", 12_800_000),
    ("2,5 млн", 250_000_000), ("128000 сўм", 12_800_000), ("0.01", 1),
    ("100 000", 10_000_000), ("100.000", 10_000_000), ("100,000", 10_000_000), ("1.250.000", 125_000_000),
    ("100.000,50", 10_000_050), ("1,250,000.5", 125_000_050), (" 100.000 сўм", 10_000_000), ("2.5", 250),
])
def test_parse_money(text, out):
    assert parse_money(text) == out


@pytest.mark.parametrize("text", [
    "", "abc", "-5", "0", "1e5", "12 34", "0.500", "100.00.000", "1.250,000", "100.0000", "9" * 20,
])
def test_bad_money(text):
    with pytest.raises(InputError):
        parse_money(text)


def test_qty():
    assert parse_qty("750 г", "кг") == 750
    assert parse_qty("2 т", "кг") == 2_000_000
    assert parse_qty("0,001", "кг") == 1
    assert parse_qty("1.500", "кг") == 1500
    assert parse_qty("1.000", "дона") == 1_000_000
    assert fmt_qty(25150, "кг") == "25,15 кг"
    for bad in ("0", "0,0001", "5 кг"):
        with pytest.raises(InputError):
            parse_qty(bad, "дона")


def test_rounding_half_up():
    assert line_total(500, 1) == 1
    assert line_total(499, 1) == 0
    assert price_from_total(366_100_000, 28_600) == 12_800_699


def test_discount():
    assert parse_discount("10%", 1005) == 101
    assert parse_discount("0", 1000) == 0
    for bad in ("100%", "200%", "10"):
        with pytest.raises(InputError):
            parse_discount(bad, 1000)


def test_phone():
    assert norm_phone("90 123-45-67") == norm_phone("998901234567") == "+998901234567"
    with pytest.raises(InputError):
        norm_phone("12")
