"""Settings (budget plan, notifications, AI, language) and notifications."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user, find_session
from app.clock import today_ist
from app.config import AI_AVAILABLE
from app.csrf import verify_csrf
from app.database import get_session
from app.models import Notification, User
from app.services import alerts, ledger
from app.services.money import format_inr, paise_to_input, parse_rupees, parse_rupees_or_zero
from app.templating import render

router = APIRouter()

LANGUAGES = {"en": "English", "hi": "हिन्दी (Hindi)", "mr": "मराठी (Marathi)"}
NOTIFY_FIELDS = {
    "notify_payments": "Payment confirmations, with your updated Safe-to-Spend",
    "notify_bills": "Bill, EMI and subscription reminders",
    "notify_insights": "Budget alerts and spending insights (at most 3 a day)",
    "notify_safety": "Safety alerts: large, duplicate or first-time payments",
}


def settings_form(settings) -> dict:
    return {
        "monthly_budget": paise_to_input(settings.monthly_budget_paise) if settings.monthly_budget_paise else "",
        "savings_target": paise_to_input(settings.savings_target_paise) if settings.savings_target_paise else "",
        "period_start_day": str(settings.period_start_day),
        "large_payment": paise_to_input(settings.large_payment_paise),
        "language": settings.language,
        "ai_enabled": settings.ai_enabled,
        **{f: getattr(settings, f) for f in NOTIFY_FIELDS},
    }


def settings_page(request, user, session, form=None, errors=None, saved=False):
    settings = ledger.get_settings(session, user)
    return render(request, "settings.html", status_code=400 if errors else 200, user=user, errors=errors,
                  form=form or settings_form(settings), languages=LANGUAGES, notify_fields=NOTIFY_FIELDS,
                  ai_available=AI_AVAILABLE, saved=saved)


@router.get("/settings")
def settings_home(request: Request, saved: str = "", user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    return settings_page(request, user, session, saved=bool(saved))


@router.post("/settings", dependencies=[Depends(verify_csrf)])
async def save_settings(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    data = await request.form()
    form = {
        "monthly_budget": str(data.get("monthly_budget", "")).strip(),
        "savings_target": str(data.get("savings_target", "")).strip(),
        "period_start_day": str(data.get("period_start_day", "1")).strip(),
        "large_payment": str(data.get("large_payment", "")).strip(),
        "language": str(data.get("language", "en")),
        "ai_enabled": data.get("ai_enabled") == "on",
        **{f: data.get(f) == "on" for f in NOTIFY_FIELDS},
    }
    errors, clean = [], {}
    try:
        clean["monthly_budget_paise"] = parse_rupees(form["monthly_budget"]) if form["monthly_budget"] else None
    except ValueError as e:
        errors.append(f"Monthly budget: {e}")
    try:
        clean["savings_target_paise"] = parse_rupees_or_zero(form["savings_target"])
    except ValueError as e:
        errors.append(f"Savings each month: {e}")
    try:
        clean["large_payment_paise"] = parse_rupees(form["large_payment"])
    except ValueError as e:
        errors.append(f"Large payment alert: {e}")
    day = form["period_start_day"]
    if not day.isdigit() or not 1 <= int(day) <= 28:
        errors.append("The budget month must start on a day from 1 to 28.")
    else:
        clean["period_start_day"] = int(day)
    if form["language"] not in LANGUAGES:
        errors.append("Please choose a language.")
    if (not errors and clean["monthly_budget_paise"] is not None
            and clean["savings_target_paise"] >= clean["monthly_budget_paise"]):
        errors.append(f"Savings ({format_inr(clean['savings_target_paise'])}) must be less than the monthly budget.")
    if errors:
        return settings_page(request, user, session, form=form, errors=errors)

    settings = ledger.get_settings(session, user)
    for key, value in clean.items():
        setattr(settings, key, value)
    settings.language = form["language"]
    settings.ai_enabled = form["ai_enabled"]
    for f in NOTIFY_FIELDS:
        setattr(settings, f, form[f])
    session.add(settings)
    session.commit()
    return RedirectResponse("/settings?saved=1", status_code=303)


# ====================================================================== notifications

@router.get("/notifications")
def notifications_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    alerts.refresh(session, user, today_ist())
    rows = session.exec(select(Notification).where(Notification.user_id == user.id)
                        .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(100)).all()
    return render(request, "notifications.html", user=user, notifications=rows)


@router.post("/notifications/read-all", dependencies=[Depends(verify_csrf)])
def read_all(user: User = Depends(current_user), session: Session = Depends(get_session)):
    for n in session.exec(select(Notification).where(Notification.user_id == user.id,
                                                     Notification.read == False)).all():  # noqa: E712
        n.read = True
        session.add(n)
    session.commit()
    return RedirectResponse("/notifications", status_code=303)


@router.post("/notifications/{note_id}/open", dependencies=[Depends(verify_csrf)])
def open_notification(note_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    note = session.get(Notification, note_id)
    if note is None or note.user_id != user.id:
        raise HTTPException(status_code=404, detail="Notification not found.")
    note.read = True
    session.add(note)
    session.commit()
    # Only links inside the app, never somewhere else.
    target = note.link if note.link.startswith("/") and not note.link.startswith("//") else "/notifications"
    return RedirectResponse(target, status_code=303)


@router.get("/api/me/notifications")
def poll_notifications(request: Request, after: int = 0, session: Session = Depends(get_session)):
    """For the page's script: new unread notifications since `after`, to show as device notifications.

    Uses the browser's login cookie. Answers 401 (not a redirect) when logged out.
    """
    row = find_session(request, session)
    if row is None:
        raise HTTPException(status_code=401, detail="Not logged in.")
    notes = session.exec(select(Notification).where(
        Notification.user_id == row.user_id, Notification.read == False, Notification.id > after)  # noqa: E712
        .order_by(Notification.id).limit(10)).all()
    count = len(session.exec(select(Notification.id).where(
        Notification.user_id == row.user_id, Notification.read == False)).all())  # noqa: E712
    return {"unread": count,
            "items": [{"id": n.id, "title": n.title, "body": n.body, "kind": n.kind} for n in notes]}
