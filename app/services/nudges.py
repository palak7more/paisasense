"""The assistant: short, useful nudges for the dashboard. Plain rules, no AI.

At most 3 are shown, most urgent first. Lower urgency number = more urgent:
  0  a category is over its limit
  1  a family bill share is due today or overdue
  2  a category is on pace to go over its limit
  3  a family bill share is due in the next 3 days
  4  a savings goal is behind (with the new daily amount)
  5  something went well (spending less than at this point last month)

Every amount in a nudge was worked out by normal code in services/.
"""

from dataclasses import dataclass
from datetime import date

from app.services.budget import OVER, PACE, QUIET_DAYS, CategoryBudget
from app.services.goals import ACTIVE, DUE_TODAY, GoalPlan
from app.services.money import format_inr

MAX_NUDGES = 3
BILL_WARNING_DAYS = 3
MIN_GOOD_NEWS_PAISE = 100 * 100  # only praise a saving compared with at least ₹100 last month


@dataclass
class Nudge:
    urgency: int
    kind: str   # "over", "pace", "bill", "goal" or "good" (used for colour)
    text: str


@dataclass
class BillDue:
    name: str
    due_date: date
    my_share_paise: int


def budget_nudges(rows: list[CategoryBudget]) -> list[Nudge]:
    nudges = []
    for row in rows:
        if row.status.level == OVER:
            nudges.append(Nudge(0, "over", f"{row.name} is over its limit. {row.message}"))
        elif row.status.level == PACE:
            nudges.append(Nudge(2, "pace", f"{row.name}: {row.message}"))
    return nudges


def bill_nudges(bills: list[BillDue], today: date) -> list[Nudge]:
    """bills: the user's UNPAID shares."""
    nudges = []
    for bill in bills:
        days = (bill.due_date - today).days
        share = format_inr(bill.my_share_paise)
        if days < 0:
            nudges.append(Nudge(1, "bill", f"{bill.name} was due {abs(days)} day{'s' if days != -1 else ''} ago. "
                                           f"Your share is {share}."))
        elif days == 0:
            nudges.append(Nudge(1, "bill", f"{bill.name} is due today. Your share is {share}."))
        elif days <= BILL_WARNING_DAYS:
            nudges.append(Nudge(3, "bill", f"{bill.name} is due in {days} day{'s' if days != 1 else ''}. "
                                           f"Your share is {share}."))
    return nudges


def commitment_nudges(due: list, today: date) -> list[Nudge]:
    """due: the user's own unpaid bills, EMIs and subscriptions (ledger.DuePayment, kind not family)."""
    nudges = []
    for d in due:
        days = (d.due - today).days
        amount = format_inr(d.amount_paise)
        if days < 0:
            nudges.append(Nudge(1, "bill", f"{d.name} ({amount}) was due on {d.due.strftime('%d %b')}. Pay it soon."))
        elif days == 0:
            nudges.append(Nudge(1, "bill", f"{d.name} ({amount}) is due today."))
        elif days <= BILL_WARNING_DAYS:
            nudges.append(Nudge(3, "bill", f"{d.name} ({amount}) is due in {days} day{'s' if days != 1 else ''}."))
    return nudges


def safe_to_spend_nudge(sts) -> Nudge | None:
    """A nudge when today's spending passed the Safe-to-Spend amount."""
    if sts.status in ("no_plan", "over") or sts.left_today_paise >= 0:
        return None
    return Nudge(2, "pace", f"You have spent {format_inr(-sts.left_today_paise)} more than today's "
                            f"Safe-to-Spend. Tomorrow's amount drops to keep you on plan.")


def goal_nudges(goals: list[tuple[str, date, GoalPlan]]) -> list[Nudge]:
    """goals: (name, target date, plan) for each goal."""
    nudges = []
    for name, target_date, plan in goals:
        if plan.state == DUE_TODAY:
            nudges.append(Nudge(4, "goal", f"Today is the target date for {name}. "
                                           f"{format_inr(plan.remaining_paise)} still to save."))
        elif plan.state == ACTIVE and plan.behind:
            nudges.append(Nudge(4, "goal", f"{name} is a little behind. Save {format_inr(plan.per_day_paise)} "
                                           f"a day to reach it by {target_date.strftime('%d %b')}."))
    return nudges


def good_news_nudge(this_month: dict[str, int], last_month_same_days: dict[str, int],
                    today: date) -> Nudge | None:
    """Praise the category with the biggest drop compared with the same days last month."""
    if today.day <= QUIET_DAYS:
        return None  # too early in the month to compare fairly
    best_name, best_saving = None, 0
    for name, before in last_month_same_days.items():
        if before < MIN_GOOD_NEWS_PAISE:
            continue
        saving = before - this_month.get(name, 0)
        if saving > best_saving:
            best_name, best_saving = name, saving
    if best_name is None:
        return None
    return Nudge(5, "good", f"Nice! You have spent {format_inr(best_saving)} less on {best_name} "
                            f"than by this day last month.")


def pick_nudges(nudges: list[Nudge]) -> list[Nudge]:
    """The most urgent first, at most MAX_NUDGES."""
    return sorted(nudges, key=lambda n: n.urgency)[:MAX_NUDGES]
