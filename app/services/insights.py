"""Insights from the user's own records: forecasts, regular payments, comparisons,
financial health and spending by recipient.

Everything here is worked out from recorded transactions. Forecasts are labelled
as estimates wherever they are shown and are never stored as transactions.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

from sqlmodel import Session, select

from app.models import Budget, Category, Commitment, Goal, Spend, User
from app.services import ledger
from app.services.months import month_start, next_month_start, previous_month_start
from app.services.safe_to_spend import period_bounds
from app.services.sms_parser import payee_key

HISTORY_DAYS = 60          # forecasts use the last 60 days of everyday spending
MIN_HISTORY_DAYS = 14      # with less history the forecast is marked "rough"


# ---------------------------------------------------------------- forecast

@dataclass
class Forecast:
    period_start: date
    period_end: date
    spent_so_far_paise: int
    daily_pace_paise: int          # usual everyday spend per day (bills not included)
    upcoming_bills_paise: int      # unpaid bills still due this period
    predicted_total_paise: int
    plan_paise: int                # 0 when there is no budget or income to compare with
    shortfall_paise: int           # how far the prediction goes past plan - savings; 0 if not
    estimated_savings_paise: int | None  # income - predicted spend, when income is recorded
    history_days: int
    rough: bool                    # too little history to be confident


def forecast(session: Session, user: User, today: date) -> Forecast:
    settings = ledger.get_settings(session, user)
    start, end = period_bounds(today, settings.period_start_day)
    spent = ledger.total(ledger.spends_between(session, user.id, start, today))

    history = ledger.spends_between(session, user.id, today - timedelta(days=HISTORY_DAYS), today - timedelta(days=1))
    everyday = [s for s in history if s.commitment_id is None]
    first = min((s.spent_on for s in history), default=today)
    history_days = max((today - first).days, 0)
    pace = ledger.total(everyday) // max(min(history_days, HISTORY_DAYS), 1) if everyday else 0

    days_after_today = (end - today).days
    upcoming = sum(d.amount_paise for d in ledger.due_until(session, user, end) if d.due >= today)
    predicted = spent + pace * days_after_today + upcoming

    income = ledger.total(ledger.incomes_between(session, user.id, start, end))
    plan = settings.monthly_budget_paise or income
    shortfall = max(predicted + settings.savings_target_paise - plan, 0) if plan else 0
    return Forecast(start, end, spent, pace, upcoming, predicted, plan, shortfall,
                    income - predicted if income else None, history_days, history_days < MIN_HISTORY_DAYS)


# ---------------------------------------------------------------- regular payments

@dataclass
class RecurringCandidate:
    key: str
    payee: str
    typical_paise: int
    months: int


def recurring_candidates(session: Session, user: User, today: date) -> list[RecurringCandidate]:
    """Payees paid about the same amount (within 10%) in 3+ different months of the last 4,
    that are not already on the Bills page."""
    since = previous_month_start(previous_month_start(previous_month_start(month_start(today))))
    known = set()
    for c in session.exec(select(Commitment).where(Commitment.user_id == user.id)).all():
        known.add(payee_key(c.name))
        if c.provider:
            known.add(payee_key(c.provider))

    groups: dict[str, list[Spend]] = defaultdict(list)
    for s in ledger.spends_between(session, user.id, since, today):
        if s.commitment_id is None:
            groups[payee_key(s.payee)].append(s)

    found = []
    for key, spends in groups.items():
        if key in known or any(key in k or k in key for k in known if k):
            continue
        typical = int(median(s.amount_paise for s in spends))
        close = [s for s in spends if abs(s.amount_paise - typical) * 10 <= typical]
        months = {(s.spent_on.year, s.spent_on.month) for s in close}
        if len(months) >= 3:
            found.append(RecurringCandidate(key, spends[0].payee, typical, len(months)))
    return sorted(found, key=lambda c: -c.typical_paise)[:5]


# ---------------------------------------------------------------- months side by side

@dataclass
class MonthTotals:
    month: date
    income_paise: int
    spend_paise: int
    family_paise: int
    personal_paise: int

    @property
    def saved_paise(self) -> int:
        return self.income_paise - self.spend_paise


def monthly_series(session: Session, user: User, today: date, months: int = 6) -> list[MonthTotals]:
    first = month_start(today)
    for _ in range(months - 1):
        first = previous_month_start(first)
    series, month = [], first
    while month <= today:
        end = next_month_start(month) - timedelta(days=1)
        spends = ledger.spends_between(session, user.id, month, end)
        family = sum(s.amount_paise for s in spends if s.is_family)
        series.append(MonthTotals(month, ledger.total(ledger.incomes_between(session, user.id, month, end)),
                                  ledger.total(spends), family, ledger.total(spends) - family))
        month = next_month_start(month)
    return series


@dataclass
class CategoryChange:
    name: str
    this_paise: int
    last_paise: int

    @property
    def change_paise(self) -> int:
        return self.this_paise - self.last_paise


def category_names(session: Session, user: User) -> dict[int, str]:
    return {c.id: c.name for c in session.exec(select(Category).where(Category.user_id == user.id)).all()}


def by_category(spends, names: dict[int, str]) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    for s in spends:
        totals[names.get(s.category_id, "Needs a category")] += s.amount_paise
    return dict(totals)


def category_comparison(session: Session, user: User, today: date, same_days: bool = True) -> list[CategoryChange]:
    """This month vs last month per category. same_days compares only up to today's day of the month."""
    names = category_names(session, user)
    this = by_category(ledger.spends_between(session, user.id, month_start(today), today), names)
    last_start = previous_month_start(today)
    last_end = month_start(today) - timedelta(days=1)
    if same_days:
        last_end = min(last_end, last_start.replace(day=min(today.day, last_end.day)))
    last = by_category(ledger.spends_between(session, user.id, last_start, last_end), names)
    rows = [CategoryChange(n, this.get(n, 0), last.get(n, 0)) for n in set(this) | set(last)]
    return sorted(rows, key=lambda r: -max(r.this_paise, r.last_paise))


# ---------------------------------------------------------------- daily spending

@dataclass
class DayTotal:
    day: date
    paise: int
    by_category: dict[str, int] = field(default_factory=dict)


def daily_totals(session: Session, user: User, start: date, end: date) -> list[DayTotal]:
    names = category_names(session, user)
    days = {start + timedelta(days=i): DayTotal(start + timedelta(days=i), 0) for i in range((end - start).days + 1)}
    for s in ledger.spends_between(session, user.id, start, end):
        d = days[s.spent_on]
        d.paise += s.amount_paise
        name = names.get(s.category_id, "Needs a category")
        d.by_category[name] = d.by_category.get(name, 0) + s.amount_paise
    return [days[k] for k in sorted(days)]


# ---------------------------------------------------------------- recipients

@dataclass
class Recipient:
    payee: str
    total_paise: int
    count: int
    last_paid: date
    category: str


def recipients(session: Session, user: User, today: date, days: int = 90) -> list[Recipient]:
    names = category_names(session, user)
    groups: dict[str, list[Spend]] = defaultdict(list)
    for s in ledger.spends_between(session, user.id, today - timedelta(days=days - 1), today):
        groups[payee_key(s.payee)].append(s)
    rows = []
    for spends in groups.values():
        cats = defaultdict(int)
        for s in spends:
            cats[names.get(s.category_id, "Needs a category")] += 1
        rows.append(Recipient(spends[0].payee, ledger.total(spends), len(spends),
                              max(s.spent_on for s in spends), max(cats, key=cats.get)))
    return sorted(rows, key=lambda r: -r.total_paise)


# ---------------------------------------------------------------- financial health

@dataclass
class Indicator:
    name: str
    value: str
    points: int
    max_points: int
    advice: str


@dataclass
class Health:
    score: int
    indicators: list[Indicator]
    savings_rate: int | None            # percent of income kept, last 3 full months
    avg_monthly_spend_paise: int
    emergency_target_paise: int         # 6 months of average spending
    emergency_saved_paise: int


EMERGENCY_MONTHS = 6


def health(session: Session, user: User, today: date) -> Health:
    series = monthly_series(session, user, today, months=4)[:-1]   # last 3 full months
    income = sum(m.income_paise for m in series)
    spend = sum(m.spend_paise for m in series)
    months_with_data = sum(1 for m in series if m.spend_paise or m.income_paise) or 1
    avg_spend = spend // months_with_data
    rate = (income - spend) * 100 // income if income else None

    goals = session.exec(select(Goal).where(Goal.user_id == user.id)).all()
    emergency_saved = sum(g.saved_paise for g in goals if "emergency" in g.name.lower())
    target = avg_spend * EMERGENCY_MONTHS

    indicators = []
    if rate is None:
        indicators.append(Indicator("Savings rate", "No income recorded", 0, 30,
                                    "Record your salary, stipend or pocket money to see how much you keep."))
    else:
        points = max(0, min(30, rate * 30 // 20))
        indicators.append(Indicator("Savings rate", f"{rate}% of income kept", points, 30,
                                    "Aim to keep at least 20% of what comes in." if rate < 20 else "Great habit. Keep it up."))

    covered = emergency_saved * 10 // avg_spend if avg_spend else 0   # tenths of a month
    points = min(30, covered * 30 // (EMERGENCY_MONTHS * 10)) if avg_spend else 0
    indicators.append(Indicator("Emergency fund", f"{covered // 10}.{covered % 10} months of spending", points, 30,
                                "Build up 6 months of spending in a goal named 'Emergency fund'."
                                if covered < EMERGENCY_MONTHS * 10 else "Fully covered."))

    overdue = [c for c in ledger.active_commitments(session, user) if c.direction == "out" and c.next_due < today]
    indicators.append(Indicator("Bills on time", "All bills up to date" if not overdue else f"{len(overdue)} overdue",
                                20 if not overdue else max(0, 20 - 7 * len(overdue)), 20,
                                "Pay overdue bills first to avoid late fees." if overdue else "No overdue bills."))

    names = category_names(session, user)
    spent = by_category(ledger.spends_between(session, user.id, month_start(today), today), names)
    over = [names.get(b.category_id) for b in session.exec(select(Budget).where(Budget.user_id == user.id)).all()
            if spent.get(names.get(b.category_id), 0) > b.limit_paise]
    indicators.append(Indicator("Staying within limits", "All within limits" if not over else f"Over in {', '.join(over)}",
                                max(0, 20 - 5 * len(over)), 20,
                                "Set limits on your biggest categories." if not over else "Ease off the categories over their limit."))
    return Health(sum(i.points for i in indicators), indicators, rate, avg_spend, target, emergency_saved)
