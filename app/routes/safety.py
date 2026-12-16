"""Money safety: tips, your recent safety alerts, unusual payments, and a message checker."""

from datetime import timedelta

from fastapi import APIRouter, Depends, Form, Request
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.models import Notification, Spend, User
from app.services import ledger, safety
from app.services.sms_parser import payee_key
from app.templating import render

router = APIRouter()

MAX_MESSAGE = 2000


def safety_page(request, user, session, message="", signs=None, checked=False):
    today = today_ist()
    settings = ledger.get_settings(session, user)
    alerts = session.exec(select(Notification).where(Notification.user_id == user.id, Notification.kind == "safety")
                          .order_by(Notification.created_at.desc()).limit(10)).all()
    since = today - timedelta(days=30)
    recent = ledger.spends_between(session, user.id, since, today, include_failed=True)
    earlier_keys = {payee_key(p) for p in session.exec(select(Spend.payee).where(
        Spend.user_id == user.id, Spend.spent_on < since)).all()}
    large = [s for s in recent if s.status == ledger.COMPLETED and s.amount_paise >= settings.large_payment_paise]
    seen, new_payees = set(), []
    for s in sorted(recent, key=lambda s: (s.spent_on, s.id)):
        key = payee_key(s.payee)
        if key not in earlier_keys and key not in seen:
            seen.add(key)
            new_payees.append(s)
    failed = [s for s in recent if s.status == ledger.FAILED]
    return render(request, "safety.html", user=user, tips=safety.TIPS, alerts=alerts, large=large[-10:],
                  new_payees=new_payees[-10:], failed=failed[-10:], large_limit=settings.large_payment_paise,
                  message=message, signs=signs or [], checked=checked)


@router.get("/safety")
def safety_home(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    return safety_page(request, user, session)


@router.post("/safety/check", dependencies=[Depends(verify_csrf)])
def check(request: Request, message: str = Form(""), user: User = Depends(current_user),
          session: Session = Depends(get_session)):
    # The message is checked here and never stored.
    message = message.strip()[:MAX_MESSAGE]
    return safety_page(request, user, session, message=message, signs=safety.check_message(message),
                       checked=bool(message))
