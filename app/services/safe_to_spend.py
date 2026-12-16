"""Safe-to-Spend: how much the user can spend each day for the rest of the budget period.

It is NOT worked out from the bank balance. It starts from the period's plan and
takes off everything already promised:

  plan            = the monthly budget, or (with no budget) the income recorded this period
  set aside       = savings target for the period + unpaid bills, EMIs, subscriptions and
                    family shares due before the period ends (overdue ones too)
  remaining       = plan - set aside - spent this period
  daily           = (plan - set aside - spent before today) / days left including today
                    rounded DOWN to a whole rupee, so following it never overspends
  left today      = daily - spent today

So after every new spend the numbers change at once: "left today" goes down, and
from tomorrow the daily amount is spread over fewer days.

All amounts are whole paise.
"""

from dataclasses import dataclass
from datetime import date, timedelta

NO_PLAN = "no_plan"   # no budget and no income recorded: nothing to divide
OVER = "over"         # already spent more than the plan allows
TIGHT = "tight"       # daily amount is well below what the plan gave at the start
ON_TRACK = "on_track"

TIGHT_RATIO_PERCENT = 60  # below 60% of the starting daily amount counts as tight


def period_bounds(today: date, start_day: int) -> tuple[date, date]:
    """The budget period containing today: (first day, last day), both included.

    start_day is the day of the month a period begins (1-28), e.g. salary day.
    """
    start_day = min(max(start_day, 1), 28)
    if today.day >= start_day:
        start = today.replace(day=start_day)
    elif today.month == 1:
        start = date(today.year - 1, 12, start_day)
    else:
        start = date(today.year, today.month - 1, start_day)
    if start.month == 12:
        next_start = date(start.year + 1, 1, start_day)
    else:
        next_start = date(start.year, start.month + 1, start_day)
    return start, next_start - timedelta(days=1)


@dataclass
class SafeToSpend:
    plan_paise: int
    plan_source: str              # "budget", "income" or "none"
    savings_reserve_paise: int
    commitments_paise: int        # unpaid, due on or before the last day of the period
    spent_paise: int              # this period, including today
    spent_today_paise: int
    remaining_paise: int          # may be negative
    period_start: date
    period_end: date
    days_left: int                # including today
    daily_paise: int              # recommended spend per day from today on
    left_today_paise: int         # may be negative when today's spending passed the daily amount
    starting_daily_paise: int     # what the plan allowed per day at the start of the period
    status: str

    @property
    def used_percent(self) -> int:
        usable = self.plan_paise - self.savings_reserve_paise - self.commitments_paise
        if usable <= 0:
            return 100
        return min(100, max(0, self.spent_paise * 100 // usable))


def rupees_down(paise: int) -> int:
    """Round down to a whole rupee: 35099 -> 35000."""
    return paise // 100 * 100 if paise >= 0 else -((-paise + 99) // 100 * 100)


def safe_to_spend(*, plan_paise: int, plan_source: str, savings_reserve_paise: int,
                  commitments_paise: int, spent_before_today_paise: int, spent_today_paise: int,
                  today: date, period_start: date, period_end: date) -> SafeToSpend:
    days_left = (period_end - today).days + 1
    period_days = (period_end - period_start).days + 1
    spent = spent_before_today_paise + spent_today_paise
    usable = plan_paise - savings_reserve_paise - commitments_paise
    remaining = usable - spent

    if plan_source == "none" or plan_paise <= 0:
        return SafeToSpend(0, "none", savings_reserve_paise, commitments_paise, spent, spent_today_paise,
                           -spent - savings_reserve_paise - commitments_paise, period_start, period_end,
                           days_left, 0, 0, 0, NO_PLAN)

    left_before_today = usable - spent_before_today_paise
    daily = rupees_down(max(left_before_today, 0) // days_left) if days_left > 0 else 0
    starting_daily = rupees_down(max(usable, 0) // period_days)

    if remaining < 0:
        status = OVER
    elif starting_daily > 0 and daily * 100 < starting_daily * TIGHT_RATIO_PERCENT:
        status = TIGHT
    else:
        status = ON_TRACK

    return SafeToSpend(plan_paise, plan_source, savings_reserve_paise, commitments_paise, spent,
                       spent_today_paise, remaining, period_start, period_end, days_left, daily,
                       daily - spent_today_paise, starting_daily, status)
