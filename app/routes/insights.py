"""Insights & forecast, daily spending and recipients pages."""

from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlmodel import Session

from app.auth import current_user
from app.clock import today_ist
from app.database import get_session
from app.models import User
from app.services import insights, ledger
from app.services.months import month_start
from app.templating import render

router = APIRouter()


@router.get("/insights")
def insights_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    today = today_ist()
    series = insights.monthly_series(session, user, today, months=6)
    tallest = max([max(m.income_paise, m.spend_paise) for m in series] + [1])
    return render(
        request, "insights.html", user=user, today=today,
        forecast=insights.forecast(session, user, today),
        series=series, tallest=tallest,
        comparison=insights.category_comparison(session, user, today),
        health=insights.health(session, user, today),
        recurring=insights.recurring_candidates(session, user, today),
        sts=ledger.current_safe_to_spend(session, user, today),
    )


@router.get("/daily")
def daily_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    today = today_ist()
    days = insights.daily_totals(session, user, today - timedelta(days=29), today)
    tallest = max([d.paise for d in days] + [1])
    sts = ledger.current_safe_to_spend(session, user, today)
    month_days = [d for d in days if d.day >= month_start(today)]
    spent_days = [d for d in days if d.paise]
    return render(
        request, "daily.html", user=user, days=days, tallest=tallest, sts=sts, today=today,
        average=sum(d.paise for d in days) // len(days),
        month_average=sum(d.paise for d in month_days) // max(len(month_days), 1),
        no_spend_days=len(days) - len(spent_days),
        limit_height=min(100, sts.daily_paise * 100 // tallest) if sts.daily_paise else None,
    )


@router.get("/recipients")
def recipients_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    today = today_ist()
    rows = insights.recipients(session, user, today, days=90)
    return render(request, "recipients.html", user=user, recipients=rows,
                  total=sum(r.total_paise for r in rows))
