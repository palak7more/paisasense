import pytest

from app.services.money import format_inr, group_indian, paise_to_input, parse_rupees


@pytest.mark.parametrize("typed, paise", [
    ("250", 25000),
    ("1,110.50", 111050),
    ("₹ 1,110.5", 111050),
    ("0.01", 1),
    ("60.00", 6000),
    ("  99 ", 9900),
])
def test_parse_rupees(typed, paise):
    assert parse_rupees(typed) == paise


@pytest.mark.parametrize("typed", ["", "abc", "-5", "0", "0.00", "1.234", "1e3", "12.5.0", "100000001"])
def test_parse_rupees_rejects_bad_amounts(typed):
    with pytest.raises(ValueError):
        parse_rupees(typed)


def test_parse_rupees_returns_an_int():
    assert isinstance(parse_rupees("10.10"), int)


@pytest.mark.parametrize("number, text", [
    (0, "0"), (999, "999"), (1000, "1,000"), (15000, "15,000"),
    (150000, "1,50,000"), (1500000, "15,00,000"), (12345678, "1,23,45,678"),
])
def test_group_indian(number, text):
    assert group_indian(number) == text


@pytest.mark.parametrize("paise, text", [
    (15000000, "₹1,50,000"),
    (111050, "₹1,110.50"),
    (25000, "₹250"),
    (5, "₹0.05"),
    (0, "₹0"),
    (-200000, "-₹2,000"),
])
def test_format_inr(paise, text):
    assert format_inr(paise) == text


def test_paise_to_input_round_trips():
    for paise in [1, 25000, 111050, 15000000]:
        assert parse_rupees(paise_to_input(paise)) == paise
