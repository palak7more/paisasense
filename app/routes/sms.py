"""The SMS reader.

- POST /api/sms: a phone sends a bank SMS here with the user's personal token.
- /sms: the user creates or deletes their token.
- /needs-category: spends the app could not categorise, with one-tap buttons.

Privacy: the SMS text is read, used, and thrown away. Only the amount, payee,
date and source ("sms") are saved, plus a one-way fingerprint to spot repeats.
The text is never logged.
"""

import hashlib
import hmac
import secrets

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.config import SECRET_KEY
from app.csrf import verify_csrf
from app.database import get_session
from app.models import ApiToken, Category, Spend, SmsReceipt, User
from app.rate_limit import sms_limiter
from app.routes.categories import (
    MAX_NAME_LENGTH, category_by_name, remember_choice, remembered_category,
)
from app.services.money import format_inr
from app.services.sms_parser import MAX_SMS_LENGTH, IgnoredSms, categorise, parse_sms, payee_key
from app.templating import render

router = APIRouter()


# ---------------------------------------------------------------- tokens

def hash_token(token: str) -> str:
    # A fast hash is fine here (unlike passwords): the token is 32 random bytes,
    # far too many possibilities to guess, so there is nothing to slow down.
    return hashlib.sha256(token.encode()).hexdigest()


def sms_fingerprint(user_id: int, text: str) -> str:
    """Same message from the same user -> same fingerprint. Cannot be turned back into text."""
    tidy = " ".join(text.lower().split())
    return hmac.new(SECRET_KEY.encode(), f"{user_id}:{tidy}".encode(), hashlib.sha256).hexdigest()


def check_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    if not sms_limiter.allow(ip):
        raise HTTPException(status_code=429, detail="Too many requests. Try again in a minute.")


def check_size(content_length: int = Header(0)) -> None:
    if content_length > MAX_SMS_LENGTH * 4 + 100:  # generous room for JSON and multi-byte text
        raise HTTPException(status_code=413, detail="Message is too long.")


def token_user(authorization: str = Header(""), session: Session = Depends(get_session)) -> User:
    """The user whose token is in the header 'Authorization: Bearer <token>'."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Missing token.",
                            headers={"WWW-Authenticate": "Bearer"})
    row = session.exec(select(ApiToken).where(ApiToken.token_hash == hash_token(token.strip()))).first()
    user = session.get(User, row.user_id) if row else None
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid token.",
                            headers={"WWW-Authenticate": "Bearer"})
    return user


# ---------------------------------------------------------------- the API

class SmsIn(BaseModel):
    text: str


@router.post("/api/sms", dependencies=[Depends(check_rate_limit), Depends(check_size)])
def receive_sms(body: SmsIn, user: User = Depends(token_user), session: Session = Depends(get_session)):
    text = body.text
    if not text.strip():
        raise HTTPException(status_code=400, detail="Message is empty.")
    if len(text) > MAX_SMS_LENGTH:
        raise HTTPException(status_code=413, detail="Message is too long.")

    result = parse_sms(text)
    if isinstance(result, IgnoredSms):
        return {"status": "ignored", "reason": result.reason}

    fingerprint = sms_fingerprint(user.id, text)
    seen = session.exec(select(SmsReceipt).where(
        SmsReceipt.user_id == user.id, SmsReceipt.fingerprint == fingerprint)).first()
    if seen:
        return {"status": "duplicate"}

    # Category: the user's past choice for this payee, then shop rules, else "Needs a category".
    name = categorise(result.payee, remembered_category(session, user, result.payee))
    category = category_by_name(session, user, name) if name else None

    # Use the date in the message, unless it is missing or in the future.
    today = today_ist()
    spent_on = result.spent_on if result.spent_on and result.spent_on <= today else today

    spend = Spend(user_id=user.id, amount_paise=result.amount_paise, payee=result.payee,
                  category_id=category.id if category else None, spent_on=spent_on, source="sms")
    session.add(spend)
    session.flush()  # gives the spend its id
    session.add(SmsReceipt(user_id=user.id, fingerprint=fingerprint, spend_id=spend.id))
    session.commit()

    return {"status": "saved", "spend_id": spend.id, "amount": format_inr(spend.amount_paise),
            "payee": spend.payee, "category": category.name if category else "Needs a category"}


# ---------------------------------------------------------------- token page

def needs_category_spends(session: Session, user: User) -> list[Spend]:
    return list(session.exec(
        select(Spend).where(Spend.user_id == user.id, Spend.category_id == None)  # noqa: E711
        .order_by(Spend.spent_on.desc(), Spend.id.desc())
    ).all())


def sms_page(request, user, session, new_token=None):
    token = session.exec(select(ApiToken).where(ApiToken.user_id == user.id)).first()
    return render(request, "sms.html", user=user, token=token, new_token=new_token,
                  waiting=len(needs_category_spends(session, user)))


@router.get("/sms")
def sms_settings(request: Request, user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    return sms_page(request, user, session)


@router.post("/sms/token", dependencies=[Depends(verify_csrf)])
def create_token(request: Request, user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    # Creating a new token replaces the old one, so a lost phone can be cut off.
    old = session.exec(select(ApiToken).where(ApiToken.user_id == user.id)).first()
    if old:
        session.delete(old)
        session.flush()
    token = "ps_" + secrets.token_urlsafe(32)
    session.add(ApiToken(user_id=user.id, token_hash=hash_token(token)))
    session.commit()
    # Shown on this page once. It is not stored anywhere, so it cannot be shown again.
    return sms_page(request, user, session, new_token=token)


@router.post("/sms/token/delete", dependencies=[Depends(verify_csrf)])
def delete_token(user: User = Depends(current_user), session: Session = Depends(get_session)):
    old = session.exec(select(ApiToken).where(ApiToken.user_id == user.id)).first()
    if old:
        session.delete(old)
        session.commit()
    return RedirectResponse("/sms", status_code=303)


# ---------------------------------------------------------------- needs a category

QUICK_CHOICES = ["Fare", "Grocery"]


@router.get("/needs-category")
def needs_category_page(request: Request, user: User = Depends(current_user),
                        session: Session = Depends(get_session)):
    return render(request, "needs_category.html", user=user,
                  spends=needs_category_spends(session, user), quick=QUICK_CHOICES)


@router.post("/needs-category/{spend_id}", dependencies=[Depends(verify_csrf)])
def choose_category(spend_id: int, request: Request, choice: str = Form(""), other_name: str = Form(""),
                    user: User = Depends(current_user), session: Session = Depends(get_session)):
    spend = session.get(Spend, spend_id)
    if spend is None or spend.user_id != user.id:
        raise HTTPException(status_code=404, detail="Spend not found.")

    if choice in QUICK_CHOICES:
        category = category_by_name(session, user, choice)
    elif choice == "Other":
        typed = other_name.strip() or "Other"
        if len(typed) > MAX_NAME_LENGTH:
            return render(request, "needs_category.html", status_code=400, user=user,
                          spends=needs_category_spends(session, user), quick=QUICK_CHOICES,
                          errors=[f"Keep the category name under {MAX_NAME_LENGTH} characters."])
        category = category_by_name(session, user, typed)
        if category is None:  # a new category the user just typed
            category = Category(user_id=user.id, name=typed)
            session.add(category)
            session.flush()
    else:
        raise HTTPException(status_code=400, detail="Unknown choice.")

    # Put this spend, and any other waiting spends from the same payee, in the category.
    key = payee_key(spend.payee)
    for waiting in needs_category_spends(session, user):
        if payee_key(waiting.payee) == key:
            waiting.category_id = category.id
            session.add(waiting)
    remember_choice(session, user, spend.payee, category.id)  # next time it is automatic
    session.commit()
    return RedirectResponse("/needs-category", status_code=303)
