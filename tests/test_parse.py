import pytest

from hisobot.money import InputError, words
from hisobot.parse import parse_amount_note, parse_line, qty_for, unit_for_new


@pytest.mark.parametrize("text,name,qty,unit,price", [
    ("Orqa son lahm 145000", "Orqa son lahm", 1000, "кг", 145000),
    ("go'sht 2 kg 145000", "go'sht", 2000, "кг", 145000),
    ("go‘sht 2kg 145 000 so‘m", "go'sht", 2000, "кг", 145000),
    ("Orqa son lahim 1kg narhi 145000 so'm", "Orqa son lahim", 1000, "кг", 145000),
    ("Гўшт 750 г 128000", "Гўшт", 750, "кг", 128000),
    ("Бикин 25,15 кг x 128000", "Бикин", 25150, "кг", 128000),
    ("Мол ёғи 84 22 000", "Мол ёғи", 84000, "кг", 22000),
    ("Ун 1-нав 3 қоп 250 минг", "Ун 1-нав", 3000, "қоп", 250000),
    ("2 кг гўшт 145000", "гўшт", 2000, "кг", 145000),
    ("Тухум 30 та 1500", "Тухум", 30000, "дона", 1500),
    ("Гўшт 145 000", "Гўшт", 1000, "кг", 145000),
    ("1 қўй 6. 000.000", "қўй", 1000, "дона", 6000000),
    ("Qora mol 1 bosh 15.000.000", "Qora mol", 1000, "бош", 15000000),
    ("1 bosh mol 15 000 000", "mol", 1000, "бош", 15000000),
    ("Bir bosh mol 15000000", "mol", 1000, "бош", 15000000),
    ("Qora mol ikki bosh 15 mln", "Qora mol", 2000, "бош", 15000000),
    ("2 бош қўй 3 000 000", "қўй", 2000, "бош", 3000000),
    ("10қоб ун 6 000 000", "ун", 10000, "қоп", 6000000),
    ("Go'sht 2 kg 100.000", "Go'sht", 2000, "кг", 100000),
    ("Go'sht 2.5 kg 1.250.000 so'm", "Go'sht", 2500, "кг", 1250000),
    ("Гўшт 100.000", "Гўшт", 1000, "кг", 100000),
    ("Мол ёғи 84 22.000", "Мол ёғи", 84000, "кг", 22000),
    ("2 кг гўшт 145,000", "гўшт", 2000, "кг", 145000),
    ("Гўшт 1.500 кг 100.000", "Гўшт", 1500, "кг", 100000),
    ("Lahm go'sht 1 kg narxi 1,5 mln", "Lahm go'sht", 1000, "кг", 1500000),
])
def test_line(text, name, qty, unit, price):
    e = parse_line(text)
    assert (e.name, unit_for_new(e), e.price) == (name, unit, price * 100)
    assert qty_for(e, unit) == qty


@pytest.mark.parametrize("text", ["Гўшт", "145000", "145 000", "Орқа сон лаҳм", "2 кг", "салом дўстим"])
def test_not_a_line(text):
    assert parse_line(text) is None


def test_total_and_ambiguous():
    assert parse_line("Гўшт 2 кг жами 290000").is_total
    assert not parse_line("Гўшт 2 кг 145000").is_total
    with pytest.raises(InputError):
        parse_line("Гўшт 2 145 000")
    with pytest.raises(InputError):
        qty_for(parse_line("Тухум 2 кг 1500"), "дона")


def test_amount_with_note():
    assert parse_amount_note("140000") == (14000000, "")
    assert parse_amount_note("140.000") == parse_amount_note("140.000 so'm") == (14000000, "")
    assert parse_amount_note("140.000 гўшт учун") == (14000000, "гўшт учун")
    assert parse_amount_note("140 000 so'm") == (14000000, "")
    assert parse_amount_note("140000 гўшт учун") == (14000000, "гўшт учун")
    assert parse_amount_note("Go'sht 140000 so'm") == (14000000, "Go'sht")
    with pytest.raises(InputError):
        parse_amount_note("гўшт")


def test_words():
    assert words(570_000_000) == "беш миллион етти юз минг сўм"
    assert words(706_780_050) == "етти миллион олтмиш етти минг саккиз юз сўм 50 тийин"
    assert words(0) == "нол сўм"
