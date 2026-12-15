from datetime import date

from app.models import Spend
from app.services.charts import daily_bars, donut_slices, percent_change, whole_percents


def test_percents_always_add_up_to_100():
    assert whole_percents([1, 1, 1]) == [34, 33, 33]
    assert sum(whole_percents([7, 13, 29, 51, 3])) == 100
    assert whole_percents([0, 0]) == [0, 0]


def test_donut_slices_go_round_in_order_with_gaps():
    slices = donut_slices([("Food", 500), ("Fare", 0), ("Grocery", 300), ("Bills", 200)])
    assert [s.name for s in slices] == ["Food", "Grocery", "Bills"]   # empty slices dropped
    assert [s.percent for s in slices] == [50, 30, 20]
    assert [s.start for s in slices] == [0, 500, 800]
    assert [s.length for s in slices] == [492, 292, 192]              # 8-unit gaps


def test_single_slice_is_a_full_circle():
    assert donut_slices([("Food", 100)])[0].length == 1000


def test_daily_bars():
    spends = [Spend(user_id=1, payee="x", amount_paise=a, spent_on=d) for a, d in
              [(100, date(2026, 12, 1)), (300, date(2026, 12, 3)), (100, date(2026, 12, 3))]]
    bars = daily_bars(spends, date(2026, 12, 1), date(2026, 12, 4))
    assert [(b.day.day, b.paise, b.height) for b in bars] == [(1, 100, 25), (2, 0, 0), (3, 400, 100), (4, 0, 0)]


def test_percent_change():
    assert percent_change(88, 100) == -12
    assert percent_change(150, 100) == 50
    assert percent_change(1, 3) == -66     # -66.7% rounds towards zero
    assert percent_change(5, 0) is None
