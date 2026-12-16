"""Notifications: payment confirmations, bill reminders, budget and safety alerts.

Rules:
- Each alert has a dedupe key, so the same alert is never made twice.
- The user's notification settings are respected for every kind.
- At most MAX_INSIGHTS_PER_DAY insight alerts a day, so it never nags.
- Safety alerts say what was seen. They never claim to detect or stop fraud.
"""

import re
from urllib.parse import quote
from datetime import date, timedelta
from statistics import median

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select

from app.clock import now_ist
from app.models import Category, Notification, Spend, User, UserSettings
from app.services import ledger
from app.services.money import format_inr
from app.services.sms_parser import payee_key

MAX_INSIGHTS_PER_DAY = 3
NEW_PAYEE_ALERT_PAISE = 2_000_00      # a first payment to someone new above ₹2,000 gets a note
UNUSUAL_TIMES_MEDIAN = 3              # 3x the usual amount for that category is unusual
UNUSUAL_MIN_HISTORY = 5               # ...but only with at least 5 earlier spends to compare with

# Which setting turns each kind of notification on or off.
SETTING_FOR_KIND = {
    "payment": "notify_payments",
    "bill": "notify_bills",
    "budget": "notify_insights",
    "insight": "notify_insights",
    "goal": "notify_insights",
    "safety": "notify_safety",
}


def allowed(settings: UserSettings, kind: str) -> bool:
    setting = SETTING_FOR_KIND.get(kind)
    return getattr(settings, setting) if setting else True


def notify(session: Session, user: User, kind: str, title: str, body: str, key: str,
           link: str = "", settings: UserSettings | None = None) -> Notification | None:
    """Add a notification unless the user turned this kind off or it already exists.

    Commits on success. Returns the new notification, or None when nothing was added.
    """
    settings = settings or ledger.get_settings(session, user)
    if not allowed(settings, kind):
        return None
    if session.exec(select(Notification).where(Notification.user_id == user.id,
                                               Notification.dedupe_key == key)).first():
        return None
    if kind in ("insight", "budget", "goal"):
        start_of_day = now_ist().replace(hour=0, minute=0, second=0, microsecond=0)
        today_count = session.exec(select(func.count()).select_from(Notification).where(
            Notification.user_id == user.id, Notification.kind.in_(["insight", "budget", "goal"]),
            Notification.created_at >= start_of_day)).one()
        if today_count >= MAX_INSIGHTS_PER_DAY:
            return None
    note = Notification(user_id=user.id, kind=kind, title=title[:120], body=body[:400],
                        link=link[:200], dedupe_key=key[:120])
    session.add(note)
    try:
        session.commit()
    except IntegrityError:  # made at the same moment by another request
        session.rollback()
        return None
    session.refresh(note)
    return note


def unread_count(session: Session, user: User) -> int:
    return session.exec(select(func.count()).select_from(Notification).where(
        Notification.user_id == user.id, Notification.read == False)).one()  # noqa: E712


# ---------------------------------------------------------------- after a payment

def similar_spends(session: Session, spend: Spend, days: int = 1) -> list[Spend]:
    """Other completed spends to the same payee, same amount, within `days` days."""
    key = payee_key(spend.payee)
    query = select(Spend).where(Spend.user_id == spend.user_id)
    if spend.id is not None:  # a spend not saved yet has no id
        query = query.where(Spend.id != spend.id)
    rows = session.exec(query.where(Spend.amount_paise == spend.amount_paise,
        Spend.status == ledger.COMPLETED,
        Spend.spent_on >= spend.spent_on - timedelta(days=days),
        Spend.spent_on <= spend.spent_on + timedelta(days=days))).all()
    return [s for s in rows if payee_key(s.payee) == key]


def is_new_payee(session: Session, spend: Spend) -> bool:
    key = payee_key(spend.payee)
    for s in session.exec(select(Spend).where(Spend.user_id == spend.user_id, Spend.id != spend.id)).all():
        if payee_key(s.payee) == key:
            return False
    return True


def usual_amounts(session: Session, spend: Spend, today: date) -> list[int]:
    """Earlier amounts in the same category over the last 90 days."""
    if spend.category_id is None:
        return []
    rows = session.exec(select(Spend.amount_paise).where(
        Spend.user_id == spend.user_id, Spend.id != spend.id, Spend.category_id == spend.category_id,
        Spend.status == ledger.COMPLETED, Spend.spent_on >= today - timedelta(days=90))).all()
    return list(rows)


def after_spend(session: Session, user: User, spend: Spend, today: date) -> list[Notification]:
    """Run after a spend is saved: payment confirmation plus any safety notes."""
    if spend.status != ledger.COMPLETED:
        return []
    settings = ledger.get_settings(session, user)
    made = []
    category = session.get(Category, spend.category_id) if spend.category_id else None
    category_name = category.name if category else "Needs a category"
    amount = format_inr(spend.amount_paise)

    sts = ledger.current_safe_to_spend(session, user, today)
    if sts.status == "no_plan":
        sts_text = "Set a monthly budget or add income to see your Safe-to-Spend."
    elif sts.remaining_paise < 0:
        sts_text = f"You are {format_inr(-sts.remaining_paise)} over this period's plan."
    else:
        sts_text = (f"Safe-to-Spend: {format_inr(sts.daily_paise)}/day for {sts.days_left} "
                    f"day{'s' if sts.days_left != 1 else ''}. "
                    f"Left today: {format_inr(max(sts.left_today_paise, 0))}.")
    made.append(notify(session, user, "payment", f"{amount} paid to {spend.payee}",
                       f"{category_name} · {spend.spent_on.strftime('%d %b')}. {sts_text}",
                       f"payment:{spend.id}", f"/spends/{spend.id}/edit", settings))

    if spend.amount_paise >= settings.large_payment_paise:
        made.append(notify(session, user, "safety", f"Large payment: {amount}",
                           f"{amount} to {spend.payee}. If you did not make this payment, "
                           "contact your bank at once.", f"large:{spend.id}", f"/spends/{spend.id}/edit", settings))

    twins = similar_spends(session, spend)
    if twins:
        made.append(notify(session, user, "safety", "Possible duplicate payment",
                           f"{amount} to {spend.payee} was also recorded on "
                           f"{twins[0].spent_on.strftime('%d %b')}. Check it was not paid twice.",
                           f"dup:{spend.id}", f"/spends/{spend.id}/edit", settings))

    if spend.amount_paise >= NEW_PAYEE_ALERT_PAISE and is_new_payee(session, spend):
        made.append(notify(session, user, "safety", "First payment to a new recipient",
                           f"{amount} to {spend.payee}, someone you have not paid before. "
                           "Make sure you know who they are.", f"newpayee:{spend.id}",
                           f"/spends/{spend.id}/edit", settings))

    usual = usual_amounts(session, spend, today)
    if len(usual) >= UNUSUAL_MIN_HISTORY:
        typical = int(median(usual))
        if typical > 0 and spend.amount_paise > typical * UNUSUAL_TIMES_MEDIAN:
            made.append(notify(session, user, "insight", f"Unusual {category_name} spend",
                               f"{amount} at {spend.payee} is much more than your usual "
                               f"{category_name} spend of about {format_inr(typical)}.",
                               f"unusual:{spend.id}", f"/spends/{spend.id}/edit", settings))
    return [m for m in made if m]


# ---------------------------------------------------------------- checks run when pages load

def refresh(session: Session, user: User, today: date) -> None:
    """Make any bill, budget, goal and forecast alerts that are due. Safe to call often."""
    from app.services import insights  # here to avoid a circular import

    settings = ledger.get_settings(session, user)

    # Bills, EMIs, subscriptions: within their reminder window, or overdue.
    for c in ledger.active_commitments(session, user):
        days = (c.next_due - today).days
        if c.direction == "out" and days <= c.remind_days_before:
            when = ("is overdue" if days < 0 else "is due today" if days == 0
                    else f"is due in {days} day{'s' if days != 1 else ''}")
            notify(session, user, "bill", f"{c.name} {when}",
                   f"{format_inr(c.amount_paise)} due on {c.next_due.strftime('%d %b')}.",
                   f"bill:{c.id}:{c.next_due.isoformat()}", "/bills", settings)
        elif c.direction == "in" and days == 0:
            notify(session, user, "bill", f"{c.name} expected today",
                   f"{format_inr(c.amount_paise)} expected. Record it when it arrives.",
                   f"income:{c.id}:{c.next_due.isoformat()}", "/bills", settings)

    for d in ledger.unpaid_family_shares(session, user):
        if (d.due - today).days <= 3:
            notify(session, user, "bill", f"{d.name} due {d.due.strftime('%d %b')}",
                   f"Your share is {format_inr(d.amount_paise)}.",
                   f"fbill:{d.name}:{d.due.isoformat()}", "/family", settings)

    # Safe-to-Spend: over the plan for this period.
    sts = ledger.current_safe_to_spend(session, user, today)
    if sts.status == "over":
        notify(session, user, "budget", "Over this period's plan",
               f"You have spent {format_inr(-sts.remaining_paise)} more than the plan allows, after "
               "bills and savings.", f"sts_over:{sts.period_start.isoformat()}", "/", settings)

    # Forecast: on course to spend more than the plan (a prediction, and labelled so).
    forecast = insights.forecast(session, user, today)
    if forecast.plan_paise and forecast.shortfall_paise > 0 and today.day > 5:
        notify(session, user, "insight", "Heads up: possible shortfall",
               f"At your usual pace you may spend about {format_inr(forecast.predicted_total_paise)} "
               f"this month, {format_inr(forecast.shortfall_paise)} above your plan. This is an estimate.",
               f"shortfall:{sts.period_start.isoformat()}", "/insights", settings)

    # Payments that look like a subscription but are not on the Bills page.
    for item in insights.recurring_candidates(session, user, today):
        notify(session, user, "insight", f"{item.payee} looks like a regular payment",
               f"About {format_inr(item.typical_paise)} in {item.months} different months. "
               "Add it to Bills to plan for it, or check it is expected.",
               f"recurring:{re.sub(r'[^a-z0-9]+', '-', item.key)}", "/bills/new?name=" + quote(item.payee), settings)
