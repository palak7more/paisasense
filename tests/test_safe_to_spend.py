"""Safe-to-Spend maths, budget periods and repeating payment dates."""

from datetime import date

from app.services.safe_to_spend import NO_PLAN, ON_TRACK, OVER, TIGHT, period_bounds, safe_to_spend
from app.services.schedule import add_months, monthly_equivalent, next_occurrence, occurrences


def sts(**kw):
    base = dict(plan_paise=0, plan_source="budget", savings_reserve_paise=0, commitments_paise=0,
                spent_before_today_paise=0, spent_today_paise=0, today=date(2026, 12, 11),
                period_start=date(2026, 12, 1), period_end=date(2026, 12, 30))
    base.update(kw)
    return safe_to_spend(**base)


def test_example_from_the_brief_7000_for_20_days_is_350_a_day():
    # 11 Dec to 30 Dec is 20 days including today.
    result = sts(plan_paise=10_000_00, spent_before_today_paise=3_000_00)
    assert result.days_left == 20
    assert result.remaining_paise == 7_000_00
    assert result.daily_paise == 350_00
    assert result.left_today_paise == 350_00


def test_a_new_spend_today_lowers_left_today_at_once():
    result = sts(plan_paise=10_000_00, spent_before_today_paise=3_000_00, spent_today_paise=120_00)
    assert result.daily_paise == 350_00          # today's daily amount stays fixed
    assert result.left_today_paise == 230_00     # ...but what is left today goes down
    assert result.remaining_paise == 6_880_00


def test_tomorrow_the_daily_amount_is_spread_over_fewer_days():
    tomorrow = sts(plan_paise=10_000_00, spent_before_today_paise=3_120_00, today=date(2026, 12, 12))
    assert tomorrow.days_left == 19
    assert tomorrow.daily_paise == 362_00        # 6,880 / 19 = 362.10, rounded down to a rupee


def test_bills_and_savings_are_set_aside_first():
    result = sts(plan_paise=20_000_00, savings_reserve_paise=3_000_00, commitments_paise=5_000_00,
                 spent_before_today_paise=2_000_00)
    assert result.remaining_paise == 10_000_00
    assert result.daily_paise == 500_00


def test_daily_amount_is_rounded_down_never_up():
    result = sts(plan_paise=1_000_00, today=date(2026, 12, 28))   # 3 days left: 333.33
    assert result.daily_paise == 333_00


def test_over_the_plan():
    result = sts(plan_paise=5_000_00, spent_before_today_paise=6_000_00)
    assert result.status == OVER
    assert result.daily_paise == 0
    assert result.remaining_paise == -1_000_00


def test_tight_when_daily_drops_well_below_the_start():
    result = sts(plan_paise=30_000_00, spent_before_today_paise=24_000_00)
    assert result.starting_daily_paise == 1_000_00
    assert result.status == TIGHT


def test_on_track():
    assert sts(plan_paise=30_000_00, spent_before_today_paise=9_000_00).status == ON_TRACK


def test_no_plan_means_nothing_to_divide():
    result = sts(plan_paise=0, plan_source="none", spent_before_today_paise=500_00)
    assert result.status == NO_PLAN
    assert result.daily_paise == 0


def test_last_day_of_the_period_gets_everything_left():
    result = sts(plan_paise=10_000_00, spent_before_today_paise=9_000_00, today=date(2026, 12, 30))
    assert result.days_left == 1
    assert result.daily_paise == 1_000_00


# ---------------------------------------------------------------- periods

def test_calendar_month_period():
    assert period_bounds(date(2026, 12, 17), 1) == (date(2026, 12, 1), date(2026, 12, 31))


def test_salary_day_period_before_and_after_salary_day():
    assert period_bounds(date(2026, 12, 17), 7) == (date(2026, 12, 7), date(2027, 1, 6))
    assert period_bounds(date(2026, 12, 3), 7) == (date(2026, 11, 7), date(2026, 12, 6))
    assert period_bounds(date(2026, 1, 3), 7) == (date(2025, 12, 7), date(2026, 1, 6))


def test_start_day_is_kept_between_1_and_28():
    assert period_bounds(date(2026, 2, 28), 31) == (date(2026, 2, 28), date(2026, 3, 27))


# ---------------------------------------------------------------- repeating dates

def test_monthly_on_the_31st_stays_inside_short_months_then_returns():
    jan31 = date(2027, 1, 31)
    assert next_occurrence(jan31, "monthly", 31) == date(2027, 2, 28)
    assert next_occurrence(date(2027, 2, 28), "monthly", 31) == date(2027, 3, 31)
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)   # leap year


def test_occurrences_until_a_date():
    assert occurrences(date(2026, 12, 5), "weekly", date(2026, 12, 26)) == [
        date(2026, 12, 5), date(2026, 12, 12), date(2026, 12, 19), date(2026, 12, 26)]
    assert occurrences(date(2026, 12, 5), "once", date(2027, 6, 1)) == [date(2026, 12, 5)]
    assert occurrences(date(2027, 1, 5), "monthly", date(2026, 12, 31)) == []


def test_quarterly_and_yearly():
    assert next_occurrence(date(2026, 11, 30), "quarterly") == date(2027, 2, 28)
    assert next_occurrence(date(2028, 2, 29), "yearly") == date(2029, 2, 28)


def test_monthly_equivalent():
    assert monthly_equivalent(1_200_00, "yearly") == 100_00
    assert monthly_equivalent(300_00, "quarterly") == 100_00
    assert monthly_equivalent(120_00, "weekly") == 520_00
    assert monthly_equivalent(500_00, "once") == 0
