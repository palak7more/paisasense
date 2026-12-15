from datetime import date

from app.models import Spend
from app.services.months import days_in_month, month_start, next_month_start, parse_month, previous_month_start
from app.services.summary import summarise

NAMES = {1: "Food", 2: "Fare", 3: "Grocery"}


def spend(paise, payee, category_id):
    return Spend(user_id=1, amount_paise=paise, payee=payee, category_id=category_id, spent_on=date(2026, 12, 1))


def test_summary_totals_and_highest():
    s = summarise([
        spend(25000, "Swiggy", 1),
        spend(6000, "Raju Auto", 2),
        spend(15000, "SWIGGY ", 1),   # same payee, different spelling
        spend(30000, "DMart", 3),
    ], NAMES)

    assert s.total_paise == 76000
    assert [(c.name, c.paise) for c in s.categories] == [("Food", 40000), ("Grocery", 30000), ("Fare", 6000)]
    assert s.top_category.name == "Food"
    assert s.top_payee == "Swiggy"
    assert s.top_payee_paise == 40000


def test_bars_are_relative_to_the_biggest_category():
    s = summarise([spend(10000, "A", 1), spend(5000, "B", 2), spend(3333, "C", 3)], NAMES)
    assert [c.bar_percent for c in s.categories] == [100, 50, 33]


def test_summary_of_no_spends():
    s = summarise([], NAMES)
    assert s.total_paise == 0
    assert s.categories == []
    assert s.top_category is None
    assert s.top_payee is None


def test_spend_without_category_is_grouped_as_needs_a_category():
    s = summarise([spend(1000, "Shree Stores", None)], NAMES)
    assert s.categories[0].name == "Needs a category"


def test_month_helpers():
    assert month_start(date(2026, 12, 15)) == date(2026, 12, 1)
    assert next_month_start(date(2026, 12, 15)) == date(2027, 1, 1)
    assert previous_month_start(date(2027, 1, 10)) == date(2026, 12, 1)
    assert days_in_month(date(2028, 2, 1)) == 29    # leap year
    assert days_in_month(date(2027, 2, 1)) == 28
    assert parse_month("2026-12") == date(2026, 12, 1)
    assert parse_month("2026-13") is None
    assert parse_month("rubbish") is None
