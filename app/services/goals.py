"""Savings goal maths.

needed per day = (target - saved) / days until the target date, rounded UP to the next rupee.

It is worked out again from today every time the page loads, so if the user
misses some days the daily amount simply goes up. All amounts are whole paise.
"""

from dataclasses import dataclass
from datetime import date

REACHED = "reached"      # saved enough
OVERDUE = "overdue"      # target date has passed and not reached
DUE_TODAY = "due_today"  # target date is today
ACTIVE = "active"        # still working towards it

DAYS_IN_A_MONTH = 30  # "a month" in the per-month amount means 30 days


def ceil_div(a: int, b: int) -> int:
    """a / b rounded up, using only whole numbers. Example: ceil_div(7, 2) == 4."""
    return -(-a // b)


def round_up_to_rupee(paise: int) -> int:
    """15152 paise (₹151.52) -> 15200 paise (₹152)."""
    return ceil_div(paise, 100) * 100


@dataclass
class GoalPlan:
    state: str
    remaining_paise: int
    days_left: int               # days from today until the target date
    per_day_paise: int | None    # None when reached or overdue
    per_month_paise: int | None
    percent: int                 # 0 to 100
    behind: bool                 # saved less than a steady saver would have by now


def goal_plan(target_paise: int, saved_paise: int, target_date: date, today: date,
              start_date: date | None = None) -> GoalPlan:
    remaining = max(target_paise - saved_paise, 0)
    days_left = (target_date - today).days
    percent = min(100, saved_paise * 100 // target_paise) if target_paise > 0 else 100

    if remaining == 0:
        return GoalPlan(REACHED, 0, days_left, None, None, percent, behind=False)
    if days_left < 0:
        return GoalPlan(OVERDUE, remaining, days_left, None, None, percent, behind=True)
    if days_left == 0:
        # Last day: everything that is left is needed today.
        today_amount = round_up_to_rupee(remaining)
        return GoalPlan(DUE_TODAY, remaining, 0, today_amount, today_amount, percent, behind=True)

    per_day = round_up_to_rupee(ceil_div(remaining, days_left))
    # Per month: what is needed over 30 days, but never more than what is left.
    per_month = min(round_up_to_rupee(ceil_div(remaining * DAYS_IN_A_MONTH, days_left)),
                    round_up_to_rupee(remaining))

    # Behind: compare with someone who saved the same amount every day since the start.
    behind = False
    if start_date and start_date < today < target_date:
        total_days = (target_date - start_date).days
        days_gone = (today - start_date).days
        should_have = target_paise * days_gone // total_days
        behind = saved_paise < should_have

    return GoalPlan(ACTIVE, remaining, days_left, per_day, per_month, percent, behind)
