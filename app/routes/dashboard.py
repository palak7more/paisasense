"""The personal dashboard: this month's spending at a glance, plus the assistant's nudges."""

from fastapi import APIRouter, Depends, Request
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.database import get_session
from app.models import Bill, BillShare, User
from app.routes.budgets import user_budgets
from app.routes.categories import user_categories
from app.routes.family import user_family
from app.routes.goals import user_goals_with_plans
from app.routes.sms import needs_category_spends
from app.routes.spends import spends_in_month
from app.services import nudges
from app.services.budget import check_budgets
from app.services.charts import daily_bars, donut_slices, percent_change
from app.services.months import month_start, previous_month_start
from app.services.summary import summarise
from app.templating import CHART_ORDER, render

router = APIRouter()

RECENT_COUNT = 5


def my_unpaid_bills(session: Session, user: User) -> list[nudges.BillDue]:
    """The user's unpaid shares of their family's bills."""
    family = user_family(session, user)
    if family is None:
        return []
    rows = session.exec(
        select(Bill, BillShare)
        .where(Bill.family_id == family.id)
        .where(BillShare.bill_id == Bill.id)
        .where(BillShare.user_id == user.id)
        .where(BillShare.paid == False)  # noqa: E712
    ).all()
    return [nudges.BillDue(bill.name, bill.due_date, share.share_paise) for bill, share in rows]


@router.get("/")
def dashboard(request: Request, user: User = Depends(current_user),
              session: Session = Depends(get_session)):
    today = today_ist()
    # Only this user's own spends, personal and family-marked alike.
    spends = spends_in_month(session, user, today)
    names = {c.id: c.name for c in user_categories(session, user)}
    summary = summarise(spends, names)

    limits = {names[cid]: b.limit_paise for cid, b in user_budgets(session, user).items()}
    budget_rows = check_budgets(limits, summary.by_category, today)
    unlimited = [c for c in summary.categories if c.name not in limits]

    total_limit = sum(limits.values())
    spent_in_limited = sum(r.status.spent_paise for r in budget_rows)

    # Last month, up to the same day of the month, for a fair "went well" comparison.
    last_month = [s for s in spends_in_month(session, user, previous_month_start(today))
                  if s.spent_on.day <= today.day]
    last_month_summary = summarise(last_month, names)

    goals = [(g.name, g.target_date, plan) for g, plan in user_goals_with_plans(session, user, today)]
    good = nudges.good_news_nudge(summary.by_category, last_month_summary.by_category, today)
    assistant = nudges.pick_nudges(
        nudges.budget_nudges(budget_rows)
        + nudges.bill_nudges(my_unpaid_bills(session, user), today)
        + nudges.goal_nudges(goals)
        + ([good] if good else [])
    )

    # Charts. The donut keeps the starting categories in a fixed order (so each
    # always has its own colour) and folds every other category into "Other".
    parts = [(name, summary.by_category.get(name, 0)) for name in CHART_ORDER]
    parts.append(("Other", sum(p for n, p in summary.by_category.items() if n not in CHART_ORDER)))

    return render(
        request, "dashboard.html", user=user, month=today,
        summary=summary, budget_rows=budget_rows, unlimited=unlimited,
        has_limits=bool(limits), money_left=total_limit - spent_in_limited,
        warnings=[r for r in budget_rows if r.message], nudges=assistant,
        recent=spends[:RECENT_COUNT], category_names=names,
        waiting=len(needs_category_spends(session, user)),
        slices=donut_slices(parts), day_bars=daily_bars(spends, month_start(today), today),
        change=percent_change(summary.total_paise, last_month_summary.total_paise),
    )
