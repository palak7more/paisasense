"""Add, edit, delete and list spends.

Privacy rule: every spend lookup goes through own_spend(), which only finds
spends belonging to the logged-in user. Anyone else gets "404 Not found",
so they cannot even learn that the spend exists.
"""

from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.models import SmsReceipt, Spend, User
from app.routes.categories import own_category, remember_choice, user_categories
from app.services.money import paise_to_input, parse_rupees
from app.services.months import month_start, next_month_start, parse_month, previous_month_start
from app.templating import render

router = APIRouter()

EARLIEST_DATE = date(2000, 1, 1)


# ---------------------------------------------------------------- helpers

def own_spend(session: Session, user: User, spend_id: int) -> Spend:
    """The spend, if this user owns it. Otherwise 404."""
    spend = session.get(Spend, spend_id)
    if spend is None or spend.user_id != user.id:
        raise HTTPException(status_code=404, detail="Spend not found.")
    return spend


def spends_in_month(session: Session, user: User, month: date) -> list[Spend]:
    """This user's spends in the month that contains `month`, newest first."""
    return list(session.exec(
        select(Spend)
        .where(Spend.user_id == user.id)
        .where(Spend.spent_on >= month_start(month))
        .where(Spend.spent_on < next_month_start(month))
        .order_by(Spend.spent_on.desc(), Spend.id.desc())
    ).all())


def check_spend_form(session: Session, user: User, form: dict) -> tuple[dict, list[str]]:
    """Check what the user typed. Returns (clean values, list of problems)."""
    errors = []
    clean = {}

    try:
        clean["amount_paise"] = parse_rupees(form["amount"])
    except ValueError as e:
        errors.append(str(e))

    payee = form["payee"].strip()
    if not payee:
        errors.append("Please enter who you paid.")
    elif len(payee) > 100:
        errors.append("Payee name is too long.")
    clean["payee"] = payee

    # The category must be one of this user's own categories.
    category = None
    if form["category_id"].isdigit():
        category = own_category(session, user, int(form["category_id"]))
    if category is None:
        errors.append("Please choose a category.")
    else:
        clean["category_id"] = category.id

    try:
        spent_on = date.fromisoformat(form["spent_on"])
        if spent_on > today_ist():
            errors.append("The date cannot be in the future.")
        elif spent_on < EARLIEST_DATE:
            errors.append("Please check the date.")
        clean["spent_on"] = spent_on
    except ValueError:
        errors.append("Please enter a valid date.")

    note = form["note"].strip()
    if len(note) > 200:
        errors.append("Keep the note under 200 characters.")
    clean["note"] = note

    # Anything other than "family" counts as personal: personal is the safe default.
    clean["is_family"] = form["kind"] == "family"
    return clean, errors


def form_page(request, user, session, form, spend=None, errors=None):
    return render(
        request, "spend_form.html", status_code=400 if errors else 200,
        user=user, form=form, spend=spend, errors=errors,
        categories=user_categories(session, user), today=today_ist().isoformat(),
    )


# ---------------------------------------------------------------- pages

@router.get("/spends")
def list_spends(request: Request, month: str = "", user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    today = today_ist()
    shown = parse_month(month) or month_start(today)
    spends = spends_in_month(session, user, shown)
    names = {c.id: c.name for c in user_categories(session, user)}
    return render(
        request, "spends.html", user=user, spends=spends, category_names=names,
        month=shown, total=sum(s.amount_paise for s in spends),
        prev_month=previous_month_start(shown).strftime("%Y-%m"),
        next_month=next_month_start(shown).strftime("%Y-%m") if shown < month_start(today) else None,
    )


@router.get("/spends/new")
def new_spend_page(request: Request, user: User = Depends(current_user),
                   session: Session = Depends(get_session)):
    form = {"amount": "", "payee": "", "category_id": "", "spent_on": today_ist().isoformat(),
            "note": "", "kind": "personal"}
    return form_page(request, user, session, form)


@router.post("/spends/new", dependencies=[Depends(verify_csrf)])
def add_spend(
    request: Request,
    amount: str = Form(""), payee: str = Form(""), category_id: str = Form(""),
    spent_on: str = Form(""), note: str = Form(""), kind: str = Form("personal"),
    user: User = Depends(current_user), session: Session = Depends(get_session),
):
    form = {"amount": amount, "payee": payee, "category_id": category_id,
            "spent_on": spent_on, "note": note, "kind": kind}
    clean, errors = check_spend_form(session, user, form)
    if errors:
        return form_page(request, user, session, form, errors=errors)

    session.add(Spend(user_id=user.id, **clean))
    session.commit()
    return RedirectResponse("/", status_code=303)


@router.get("/spends/{spend_id}/edit")
def edit_spend_page(spend_id: int, request: Request, user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    spend = own_spend(session, user, spend_id)
    form = {"amount": paise_to_input(spend.amount_paise), "payee": spend.payee,
            "category_id": str(spend.category_id or ""), "spent_on": spend.spent_on.isoformat(),
            "note": spend.note, "kind": "family" if spend.is_family else "personal"}
    return form_page(request, user, session, form, spend=spend)


@router.post("/spends/{spend_id}/edit", dependencies=[Depends(verify_csrf)])
def edit_spend(
    spend_id: int, request: Request,
    amount: str = Form(""), payee: str = Form(""), category_id: str = Form(""),
    spent_on: str = Form(""), note: str = Form(""), kind: str = Form("personal"),
    user: User = Depends(current_user), session: Session = Depends(get_session),
):
    spend = own_spend(session, user, spend_id)
    form = {"amount": amount, "payee": payee, "category_id": category_id,
            "spent_on": spent_on, "note": note, "kind": kind}
    clean, errors = check_spend_form(session, user, form)
    if errors:
        return form_page(request, user, session, form, spend=spend, errors=errors)

    # If the user fixes the category of a spend that came from SMS, remember it for that payee.
    if spend.source == "sms" and clean["category_id"] != spend.category_id:
        remember_choice(session, user, clean["payee"], clean["category_id"])

    for key, value in clean.items():
        setattr(spend, key, value)
    session.add(spend)
    session.commit()
    return RedirectResponse(f"/spends?month={spend.spent_on:%Y-%m}", status_code=303)


@router.post("/spends/{spend_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_spend(spend_id: int, user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    spend = own_spend(session, user, spend_id)
    month = spend.spent_on.strftime("%Y-%m")
    # Keep the SMS receipt, so the same message is not saved again, but unlink it from the spend.
    for receipt in session.exec(select(SmsReceipt).where(SmsReceipt.spend_id == spend.id)).all():
        receipt.spend_id = None
        session.add(receipt)
    session.flush()  # the database must see the unlink before the spend is deleted
    session.delete(spend)
    session.commit()
    return RedirectResponse(f"/spends?month={month}", status_code=303)
