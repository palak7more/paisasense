"""The personal dashboard: Safe-to-Spend first, then this month's money at a glance."""

from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.database import get_session
from app.models import Notification, User
from app.routes.budgets import user_budgets
from app.routes.categories import user_categories
from app.routes.goals import user_goals_with_plans
from app.routes.sms import needs_category_spends
from app.routes.spends import spends_in_month
from app.services import alerts, ledger, nudges
from app.services.budget import check_budgets
from app.services.charts import daily_bars, donut_slices, percent_change
from app.services.months import month_start, next_month_start, previous_month_start
from app.services.summary import summarise
from app.templating import CHART_ORDER, render

router = APIRouter()

RECENT_COUNT = 5
UPCOMING_DAYS = 7


def my_unpaid_bills(session: Session, user: User) -> list[nudges.BillDue]:
    """The user's unpaid shares of their family's bills."""
    return [nudges.BillDue(d.name.replace(" (your share)", ""), d.due, d.amount_paise)
            for d in ledger.unpaid_family_shares(session, user)]


@router.get("/")
def dashboard(request: Request, recorded: int = 0, user: User = Depends(current_user),
              session: Session = Depends(get_session)):
    today = today_ist()
    alerts.refresh(session, user, today)

    # Only this user's own spends, personal and family-marked alike. Failed payments left out.
    spends = spends_in_month(session, user, today)
    names = {c.id: c.name for c in user_categories(session, user)}
    summary = summarise(spends, names)

    limits = {names[cid]: b.limit_paise for cid, b in user_budgets(session, user).items() if cid in names}
    budget_rows = check_budgets(limits, summary.by_category, today)
    unlimited = [c for c in summary.categories if c.name not in limits]

    total_limit = sum(limits.values())
    spent_in_limited = sum(r.status.spent_paise for r in budget_rows)

    # Last month, up to the same day of the month, for a fair "went well" comparison.
    last_month = [s for s in spends_in_month(session, user, previous_month_start(today))
                  if s.spent_on.day <= today.day]
    last_month_summary = summarise(last_month, names)

    sts = ledger.current_safe_to_spend(session, user, today)
    upcoming = ledger.due_until(session, user, today + timedelta(days=UPCOMING_DAYS))
    own_due = [d for d in upcoming if d.commitment is not None and d.direction == "out"]

    goals = user_goals_with_plans(session, user, today)
    good = nudges.good_news_nudge(summary.by_category, last_month_summary.by_category, today)
    sts_nudge = nudges.safe_to_spend_nudge(sts)
    assistant = nudges.pick_nudges(
        nudges.budget_nudges(budget_rows)
        + nudges.bill_nudges(my_unpaid_bills(session, user), today)
        + nudges.commitment_nudges(own_due, today)
        + nudges.goal_nudges([(g.name, g.target_date, plan) for g, plan in goals])
        + ([sts_nudge] if sts_nudge else [])
        + ([good] if good else [])
    )

    month_income = ledger.total(ledger.incomes_between(session, user.id, month_start(today),
                                                       next_month_start(today) - timedelta(days=1)))
    just_recorded = None
    if recorded:
        just_recorded = session.exec(select(Notification).where(
            Notification.user_id == user.id, Notification.dedupe_key == f"payment:{recorded}")).first()

    # Charts. The donut keeps the starting categories in a fixed order (so each
    # always has its own colour) and folds every other category into "Other".
    parts = [(name, summary.by_category.get(name, 0)) for name in CHART_ORDER]
    parts.append(("Other", sum(p for n, p in summary.by_category.items() if n not in CHART_ORDER)))

    return render(
        request, "dashboard.html", user=user, month=today, today=today,
        summary=summary, budget_rows=budget_rows, unlimited=unlimited,
        has_limits=bool(limits), money_left=total_limit - spent_in_limited,
        warnings=[r for r in budget_rows if r.message], nudges=assistant,
        recent=spends[:RECENT_COUNT], category_names=names,
        waiting=len(needs_category_spends(session, user)),
        slices=donut_slices(parts), day_bars=daily_bars(spends, month_start(today), today),
        change=percent_change(summary.total_paise, last_month_summary.total_paise),
        sts=sts, balance=ledger.balances(session, user), month_income=month_income,
        upcoming=upcoming, goals=goals[:3], just_recorded=just_recorded,
    )
