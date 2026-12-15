"""Overspend warnings for one category's monthly limit.

The rules:
  daily pace           = spent so far / days passed (today counts as a day passed)
  money left           = limit - spent
  safe daily amount    = money left / days left after today
  expected month total = daily pace x days in the month

Warn when the expected total is above the limit. Warn more strongly when the
limit is already crossed. No pace warning in the first 3 days of the month
(too little data), unless the limit is already crossed.

All amounts are whole paise (int).
"""

from dataclasses import dataclass
from datetime import date

from app.services.money import format_inr
from app.services.months import days_in_month

QUIET_DAYS = 3  # no pace warnings on days 1, 2 and 3

OK = "ok"
PACE = "pace"   # on track to go over the limit
OVER = "over"   # already over the limit


@dataclass
class BudgetStatus:
    limit_paise: int
    spent_paise: int
    money_left_paise: int        # negative when over the limit
    days_in_month: int
    days_passed: int             # includes today
    days_left: int               # after today; 0 on the last day of the month
    daily_pace_paise: int
    safe_daily_paise: int | None  # None on the last day (no days left to divide by)
    expected_total_paise: int
    runs_out_day: int | None     # day of the month the money runs out at this pace
    level: str                   # OK, PACE or OVER

    @property
    def used_percent(self) -> int:
        """How full the bar is, capped at 100."""
        if self.limit_paise <= 0:
            return 100
        return min(100, self.spent_paise * 100 // self.limit_paise)


def budget_status(limit_paise: int, spent_paise: int, today: date) -> BudgetStatus:
    month_days = days_in_month(today)
    days_passed = today.day
    days_left = month_days - today.day

    money_left = limit_paise - spent_paise
    daily_pace = spent_paise // days_passed
    # Multiply before dividing so no rounding happens until the very end.
    expected_total = spent_paise * month_days // days_passed

    # Safe daily amount: never divide by zero on the last day of the month.
    if days_left == 0:
        safe_daily = None
    else:
        safe_daily = max(money_left, 0) // days_left

    # The day the money runs out: the first day on which spending at this pace
    # reaches the limit. That is limit / pace, rounded up.
    runs_out_day = None
    if spent_paise > 0 and money_left > 0:
        day = -(-limit_paise * days_passed // spent_paise)  # -(-a // b) rounds a/b up
        if day <= month_days:
            runs_out_day = day

    if spent_paise > limit_paise:
        level = OVER
    elif expected_total > limit_paise and days_passed > QUIET_DAYS:
        level = PACE
    else:
        level = OK

    return BudgetStatus(
        limit_paise=limit_paise, spent_paise=spent_paise, money_left_paise=money_left,
        days_in_month=month_days, days_passed=days_passed, days_left=days_left,
        daily_pace_paise=daily_pace, safe_daily_paise=safe_daily,
        expected_total_paise=expected_total, runs_out_day=runs_out_day, level=level,
    )


@dataclass
class CategoryBudget:
    name: str
    status: BudgetStatus
    message: str | None


_LEVEL_ORDER = {OVER: 0, PACE: 1, OK: 2}


def check_budgets(limits: dict[str, int], spent: dict[str, int], today: date) -> list[CategoryBudget]:
    """limits: {category name: limit paise}. spent: {category name: spent paise this month}.
    Returns one entry per limited category, worst first.
    """
    rows = []
    for name, limit in limits.items():
        status = budget_status(limit, spent.get(name, 0), today)
        rows.append(CategoryBudget(name, status, warning_message(status)))
    rows.sort(key=lambda r: (_LEVEL_ORDER[r.status.level], -r.status.used_percent, r.name))
    return rows


def plural_days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def warning_message(status: BudgetStatus) -> str | None:
    """The words to show the user, or None when there is nothing to warn about."""
    if status.level == OVER:
        over_by = format_inr(-status.money_left_paise)
        return f"Limit crossed. You are {over_by} over this month's limit."
    if status.level == PACE:
        left = format_inr(status.money_left_paise)
        if status.safe_daily_paise is None or status.money_left_paise <= 0:
            return f"Slow down. Only {left} left this month."
        # Rounded DOWN to a whole rupee: easier to read, and still safe.
        safe_rupees = status.safe_daily_paise // 100 * 100
        return (f"Slow down. {left} left for {plural_days(status.days_left)}, "
                f"so keep it under {format_inr(safe_rupees)} a day.")
    return None
