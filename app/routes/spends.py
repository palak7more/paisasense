"""Add, edit, delete and list spends.

Privacy rule: every spend lookup goes through own_spend(), which only finds
spends belonging to the logged-in user. Anyone else gets "404 Not found",
so they cannot even learn that the spend exists.

A spend can be "completed" (counted everywhere) or "failed" (a payment that did
not go through, kept only for the record). Family spends can be split with other
family members, who then owe the payer their share.
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.forms import EARLIEST_DATE, own_account
from app.models import FamilyMember, Income, SmsReceipt, Spend, SpendSplit, User
from app.routes.categories import own_category, remember_choice, user_categories
from app.routes.money import user_accounts
from app.services import alerts, ledger
from app.services.money import format_inr, paise_to_input, parse_rupees
from app.services.months import month_start, next_month_start, parse_month, previous_month_start
from app.services.split import equal_split
from app.templating import render

router = APIRouter()

STATUSES = {"completed": "Paid", "failed": "Failed (money did not go)"}


# ---------------------------------------------------------------- helpers

def own_spend(session: Session, user: User, spend_id: int) -> Spend:
    """The spend, if this user owns it. Otherwise 404."""
    spend = session.get(Spend, spend_id)
    if spend is None or spend.user_id != user.id:
        raise HTTPException(status_code=404, detail="Spend not found.")
    return spend


def spends_in_month(session: Session, user: User, month: date, include_failed: bool = False) -> list[Spend]:
    """This user's spends in the month that contains `month`, newest first. Failed ones left out."""
    return ledger.spends_between(session, user.id, month_start(month),
                                 next_month_start(month) - timedelta(days=1), include_failed)


def family_members_of(session: Session, user: User) -> list[User]:
    """The other members of the user's family (empty when not in one)."""
    family_id = ledger.family_id_of(session, user)
    if family_id is None:
        return []
    rows = session.exec(select(FamilyMember).where(FamilyMember.family_id == family_id)
                        .order_by(FamilyMember.id)).all()
    return [session.get(User, r.user_id) for r in rows if r.user_id != user.id]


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

    clean["account_id"], error = own_account(session, user, form.get("account_id", ""))
    if error:
        errors.append(error)
    clean["status"] = "failed" if form.get("status") == "failed" else "completed"
    return clean, errors


def check_split(session: Session, user: User, form: dict, clean: dict) -> tuple[list[tuple[int, int]], list[str]]:
    """[(member id, share)] for the members picked to split with. The payer keeps their own share."""
    if not clean.get("is_family") or not form.get("split_with"):
        return [], []
    members = {m.id: m for m in family_members_of(session, user)}
    picked = []
    for text in form["split_with"]:
        if not str(text).isdigit() or int(text) not in members:
            return [], ["You can only split with members of your family."]
        if int(text) not in picked:
            picked.append(int(text))
    if not picked or "amount_paise" not in clean:
        return [], []
    shares = equal_split(clean["amount_paise"], len(picked) + 1)
    # The payer takes the first share (it may hold a leftover paisa); the others owe the rest.
    return list(zip(picked, shares[1:])), []


def form_page(request, user, session, form, spend=None, errors=None, duplicate=None):
    return render(
        request, "spend_form.html", status_code=400 if errors else 200,
        user=user, form=form, spend=spend, errors=errors, duplicate=duplicate,
        categories=user_categories(session, user), today=today_ist().isoformat(),
        accounts=user_accounts(session, user), members=family_members_of(session, user), statuses=STATUSES,
        splits=spend_splits(session, spend) if spend else [],
    )


def spend_splits(session: Session, spend: Spend) -> list[SpendSplit]:
    return list(session.exec(select(SpendSplit).where(SpendSplit.spend_id == spend.id)).all())


async def read_spend_form(request: Request) -> dict:
    data = await request.form()
    return {
        "amount": str(data.get("amount", "")), "payee": str(data.get("payee", "")),
        "category_id": str(data.get("category_id", "")), "spent_on": str(data.get("spent_on", "")),
        "note": str(data.get("note", "")), "kind": str(data.get("kind", "personal")),
        "account_id": str(data.get("account_id", "")), "status": str(data.get("status", "completed")),
        "split_with": [str(v) for v in data.getlist("split_with")],
        "confirm_duplicate": data.get("confirm_duplicate") == "yes",
    }


# ---------------------------------------------------------------- pages

@router.get("/spends")
def list_spends(request: Request, month: str = "", user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    today = today_ist()
    shown = parse_month(month) or month_start(today)
    spends = spends_in_month(session, user, shown, include_failed=True)
    names = {c.id: c.name for c in user_categories(session, user)}
    return render(
        request, "spends.html", user=user, spends=spends, category_names=names,
        month=shown, total=sum(s.amount_paise for s in spends if s.status == "completed"),
        failed=sum(1 for s in spends if s.status == "failed"),
        prev_month=previous_month_start(shown).strftime("%Y-%m"),
        next_month=next_month_start(shown).strftime("%Y-%m") if shown < month_start(today) else None,
    )


@router.get("/spends/new")
def new_spend_page(request: Request, amount: str = "", payee: str = "", category: str = "",
                   user: User = Depends(current_user), session: Session = Depends(get_session)):
    # category is a name (from the assistant); it only picks one of this user's own categories.
    picked = next((c.id for c in user_categories(session, user) if c.name.lower() == category.strip().lower()), "")
    form = {"amount": amount[:20], "payee": payee[:100], "category_id": str(picked), "spent_on": today_ist().isoformat(),
            "note": "", "kind": "personal", "account_id": "", "status": "completed", "split_with": []}
    return form_page(request, user, session, form)


@router.post("/spends/new", dependencies=[Depends(verify_csrf)])
async def add_spend(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    form = await read_spend_form(request)
    clean, errors = check_spend_form(session, user, form)
    splits, split_errors = check_split(session, user, form, clean)
    errors += split_errors
    if errors:
        return form_page(request, user, session, form, errors=errors)

    spend = Spend(user_id=user.id, **clean)

    # Same payee, same amount, within a day: ask before saving a second time.
    if not form["confirm_duplicate"] and spend.status == "completed":
        twins = alerts.similar_spends(session, spend)  # the new spend is not saved yet
        if twins:
            return form_page(request, user, session, form, duplicate=twins[0])

    session.add(spend)
    session.flush()
    for member_id, share in splits:
        session.add(SpendSplit(spend_id=spend.id, user_id=member_id, share_paise=share))
    session.commit()
    session.refresh(spend)
    alerts.after_spend(session, user, spend, today_ist())
    return RedirectResponse(f"/?recorded={spend.id}", status_code=303)


@router.get("/spends/{spend_id}/edit")
def edit_spend_page(spend_id: int, request: Request, user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    spend = own_spend(session, user, spend_id)
    form = {"amount": paise_to_input(spend.amount_paise), "payee": spend.payee,
            "category_id": str(spend.category_id or ""), "spent_on": spend.spent_on.isoformat(),
            "note": spend.note, "kind": "family" if spend.is_family else "personal",
            "account_id": str(spend.account_id or ""), "status": spend.status,
            "split_with": [str(s.user_id) for s in spend_splits(session, spend)]}
    return form_page(request, user, session, form, spend=spend)


@router.post("/spends/{spend_id}/edit", dependencies=[Depends(verify_csrf)])
async def edit_spend(spend_id: int, request: Request, user: User = Depends(current_user),
                     session: Session = Depends(get_session)):
    spend = own_spend(session, user, spend_id)
    form = await read_spend_form(request)
    clean, errors = check_spend_form(session, user, form)
    splits, split_errors = check_split(session, user, form, clean)
    errors += split_errors

    existing = spend_splits(session, spend)
    settled = [s for s in existing if s.settled]
    if settled and (clean.get("amount_paise") != spend.amount_paise
                    or sorted(form["split_with"]) != sorted(str(s.user_id) for s in existing)):
        errors.append("Someone already paid you back for this spend, so its amount and split cannot change.")
    if errors:
        return form_page(request, user, session, form, spend=spend, errors=errors)

    # If the user fixes the category of a spend that came from SMS, remember it for that payee.
    if spend.source == "sms" and clean["category_id"] != spend.category_id:
        remember_choice(session, user, clean["payee"], clean["category_id"])

    for key, value in clean.items():
        setattr(spend, key, value)
    session.add(spend)
    if not settled:
        for old in existing:
            session.delete(old)
        session.flush()
        for member_id, share in splits:
            session.add(SpendSplit(spend_id=spend.id, user_id=member_id, share_paise=share))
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
    # Splits go with the spend. Repayments already made stay as their own records.
    for split in spend_splits(session, spend):
        session.delete(split)
    # Refunds pointing at this spend stay, unlinked.
    for refund in session.exec(select(Income).where(Income.refund_of_spend_id == spend.id)).all():
        refund.refund_of_spend_id = None
        session.add(refund)
    session.flush()  # the database must see the unlinks before the spend is deleted
    session.delete(spend)
    session.commit()
    return RedirectResponse(f"/spends?month={month}", status_code=303)


@router.post("/spends/{spend_id}/refund", dependencies=[Depends(verify_csrf)])
async def record_refund(spend_id: int, request: Request, user: User = Depends(current_user),
                        session: Session = Depends(get_session)):
    """Money came back for this spend: record it as income linked to the spend."""
    spend = own_spend(session, user, spend_id)
    data = await request.form()
    try:
        amount = parse_rupees(str(data.get("amount", "")))
    except ValueError as e:
        return form_page(request, user, session, edit_form_of(spend, session), spend=spend, errors=[f"Refund: {e}"])
    already = sum(i.amount_paise for i in session.exec(select(Income).where(Income.refund_of_spend_id == spend.id)).all())
    if amount + already > spend.amount_paise:
        return form_page(request, user, session, edit_form_of(spend, session), spend=spend,
                         errors=[f"Refunds cannot add up to more than the spend ({format_inr(spend.amount_paise)})."])
    session.add(Income(user_id=user.id, amount_paise=amount, source="refund", payer=spend.payee,
                       received_on=today_ist(), refund_of_spend_id=spend.id, account_id=spend.account_id,
                       note=f"Refund for {spend.payee} ({spend.spent_on:%d %b})"))
    session.commit()
    return RedirectResponse(f"/spends/{spend.id}/edit", status_code=303)


def edit_form_of(spend: Spend, session: Session) -> dict:
    return {"amount": paise_to_input(spend.amount_paise), "payee": spend.payee,
            "category_id": str(spend.category_id or ""), "spent_on": spend.spent_on.isoformat(),
            "note": spend.note, "kind": "family" if spend.is_family else "personal",
            "account_id": str(spend.account_id or ""), "status": spend.status,
            "split_with": [str(s.user_id) for s in spend_splits(session, spend)]}
