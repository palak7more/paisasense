"""Bills, subscriptions, EMIs and income dates; bill upload with reading; the money calendar.

Privacy: every lookup goes through own_commitment(), which only finds the user's own.
"""

import calendar as cal
from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.forms import check_amount, check_date, check_text, own_account
from app.models import (
    Bill, BillShare, Category, Commitment, Document, FamilyGoal, Goal, Income, Spend, User,
)
from app.routes.categories import category_by_name, user_categories
from app.routes.money import user_accounts
from app.services import ai, alerts, bill_reader, ledger
from app.services.money import paise_to_input
from app.services.months import month_start, next_month_start, parse_month, previous_month_start
from app.services.schedule import FREQUENCIES, monthly_equivalent, next_occurrence, occurrences
from app.templating import render
from app.uploads import read_upload, safe_filename

router = APIRouter()

KINDS_OUT = {
    "electricity": "Electricity", "water": "Water", "gas": "Gas", "internet": "Internet / broadband",
    "rent": "Rent", "mobile": "Mobile recharge / bill", "ott": "OTT subscription", "gym": "Gym membership",
    "insurance": "Insurance", "emi": "Loan EMI", "credit_card": "Credit card bill", "education": "Fees / education",
    "other": "Other",
}
KINDS_IN = {"salary": "Salary", "stipend": "Stipend", "pocket_money": "Pocket money", "other_income": "Other income"}
# The starting category a kind of bill goes into when it is paid.
KIND_CATEGORY = {
    "electricity": "Bills", "water": "Bills", "gas": "Bills", "internet": "Bills", "rent": "Bills",
    "insurance": "Bills", "emi": "Bills", "credit_card": "Bills", "mobile": "Recharge",
    "ott": "Entertainment", "gym": "Health", "education": "Education", "other": "Other",
}
INCOME_SOURCE = {"salary": "salary", "stipend": "stipend", "pocket_money": "pocket_money", "other_income": "other"}


def own_commitment(session: Session, user: User, commitment_id: int) -> Commitment:
    c = session.get(Commitment, commitment_id)
    if c is None or c.user_id != user.id:
        raise HTTPException(status_code=404, detail="Bill not found.")
    return c


def empty_form(direction: str = "out", name: str = "", amount: str = "") -> dict:
    return {"name": name[:60], "provider": "", "kind": "other" if direction == "out" else "salary",
            "direction": direction, "amount": amount[:20], "frequency": "monthly", "next_due": "",
            "issue_date": "", "category_id": "", "remind_days_before": "3", "paid_now": False,
            "account_id": "", "document_id": ""}


def check_form(session: Session, user: User, form: dict) -> tuple[dict, list[str]]:
    clean, errors = {}, []
    clean["direction"] = "in" if form["direction"] == "in" else "out"
    kinds = KINDS_IN if clean["direction"] == "in" else KINDS_OUT
    clean["name"], e = check_text(form["name"], "a name", 60)
    errors += [e] if e else []
    clean["provider"], e = check_text(form["provider"], "the provider", 100, required=False)
    errors += [e] if e else []
    if form["kind"] not in kinds:
        errors.append("Please choose what kind it is.")
    clean["kind"] = form["kind"]
    clean["amount_paise"], e = check_amount(form["amount"])
    errors += [e] if e else []
    if form["frequency"] not in FREQUENCIES:
        errors.append("Please choose how often it repeats.")
    clean["frequency"] = form["frequency"]
    clean["next_due"], e = check_date(form["next_due"], "due date", allow_future=True)
    errors += [e] if e else []
    clean["issue_date"] = None
    if form["issue_date"].strip():
        clean["issue_date"], e = check_date(form["issue_date"], "bill date")
        errors += [e] if e else []
    clean["category_id"] = None
    if form["category_id"].isdigit():
        category = session.get(Category, int(form["category_id"]))
        if category is None or category.user_id != user.id:
            errors.append("Please choose one of your categories.")
        else:
            clean["category_id"] = category.id
    days = form["remind_days_before"].strip()
    if not days.isdigit() or int(days) > 30:
        errors.append("Remind me between 0 and 30 days before.")
    else:
        clean["remind_days_before"] = int(days)
    clean["document_id"] = None
    if form["document_id"].isdigit():
        doc = session.get(Document, int(form["document_id"]))
        if doc and doc.user_id == user.id:
            clean["document_id"] = doc.id
    return clean, errors


def form_page(request, user, session, form, commitment=None, errors=None, upload=None):
    return render(request, "bill_form.html", status_code=400 if errors else 200, user=user, form=form,
                  commitment=commitment, errors=errors, upload=upload, kinds_out=KINDS_OUT, kinds_in=KINDS_IN,
                  frequencies=FREQUENCIES, categories=user_categories(session, user),
                  accounts=user_accounts(session, user), today=today_ist().isoformat(),
                  history=payment_history(session, commitment) if commitment else [])


def payment_history(session: Session, c: Commitment) -> list:
    model, day = (Income, Income.received_on) if c.direction == "in" else (Spend, Spend.spent_on)
    return list(session.exec(select(model).where(model.commitment_id == c.id).order_by(day.desc()).limit(24)).all())


async def read_form(request: Request) -> dict:
    data = await request.form()
    form = empty_form()
    for key in form:
        if key != "paid_now":
            form[key] = str(data.get(key, form[key]))
    form["paid_now"] = data.get("paid_now") == "on"
    return form


def record_payment(session: Session, user: User, c: Commitment, amount: int, day: date,
                   account_id: int | None) -> Spend | Income:
    """Record the money moving, then move the due date on (or close a one-time bill)."""
    if c.direction == "in":
        row = Income(user_id=user.id, amount_paise=amount, source=INCOME_SOURCE.get(c.kind, "other"),
                     payer=c.provider or c.name, received_on=day, account_id=account_id, commitment_id=c.id)
    else:
        category_id = c.category_id
        if category_id is None:
            category = category_by_name(session, user, KIND_CATEGORY.get(c.kind, "Bills"))
            category_id = category.id if category else None
        row = Spend(user_id=user.id, amount_paise=amount, payee=c.provider or c.name, category_id=category_id,
                    spent_on=day, account_id=account_id, commitment_id=c.id, note=c.name)
    session.add(row)
    c.last_paid_on = day
    following = next_occurrence(c.next_due, c.frequency, c.next_due.day)
    if following is None:
        c.active = False
    else:
        c.next_due = following
    session.add(c)
    session.commit()
    session.refresh(row)
    return row


# ---------------------------------------------------------------- list

@router.get("/bills")
def bills_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    today = today_ist()
    all_rows = session.exec(select(Commitment).where(Commitment.user_id == user.id).order_by(Commitment.next_due)).all()
    active = [c for c in all_rows if c.active]
    out = [c for c in active if c.direction == "out"]
    return render(request, "bills.html", user=user, today=today, out=out,
                  money_in=[c for c in active if c.direction == "in"],
                  closed=[c for c in all_rows if not c.active][:20], kinds={**KINDS_OUT, **KINDS_IN},
                  frequencies=FREQUENCIES, accounts=user_accounts(session, user),
                  monthly_total=sum(monthly_equivalent(c.amount_paise, c.frequency) for c in out),
                  due_soon=sum(d.amount_paise for d in ledger.due_until(session, user, today + timedelta(days=30),
                                                                        include_family=False)))


@router.get("/bills/new")
def new_bill_page(request: Request, name: str = "", amount: str = "", direction: str = "out",
                  user: User = Depends(current_user), session: Session = Depends(get_session)):
    return form_page(request, user, session, empty_form("in" if direction == "in" else "out", name, amount))


@router.post("/bills/new", dependencies=[Depends(verify_csrf)])
async def add_bill(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    form = await read_form(request)
    clean, errors = check_form(session, user, form)
    account_id, e = own_account(session, user, form["account_id"])
    errors += [e] if e else []
    if errors:
        return form_page(request, user, session, form, errors=errors)
    c = Commitment(user_id=user.id, **clean)
    session.add(c)
    session.commit()
    session.refresh(c)
    if form["paid_now"]:
        row = record_payment(session, user, c, c.amount_paise, min(today_ist(), c.next_due), account_id)
        if isinstance(row, Spend):
            alerts.after_spend(session, user, row, today_ist())
    return RedirectResponse("/bills", status_code=303)


@router.get("/bills/{commitment_id}/edit")
def edit_bill_page(commitment_id: int, request: Request, user: User = Depends(current_user),
                   session: Session = Depends(get_session)):
    c = own_commitment(session, user, commitment_id)
    form = {"name": c.name, "provider": c.provider, "kind": c.kind, "direction": c.direction,
            "amount": paise_to_input(c.amount_paise), "frequency": c.frequency, "next_due": c.next_due.isoformat(),
            "issue_date": c.issue_date.isoformat() if c.issue_date else "", "category_id": str(c.category_id or ""),
            "remind_days_before": str(c.remind_days_before), "paid_now": False, "account_id": "",
            "document_id": str(c.document_id or "")}
    return form_page(request, user, session, form, commitment=c)


@router.post("/bills/{commitment_id}/edit", dependencies=[Depends(verify_csrf)])
async def edit_bill(commitment_id: int, request: Request, user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    c = own_commitment(session, user, commitment_id)
    form = await read_form(request)
    form["direction"] = c.direction   # money in stays money in
    clean, errors = check_form(session, user, form)
    if errors:
        return form_page(request, user, session, form, commitment=c, errors=errors)
    for key, value in clean.items():
        setattr(c, key, value)
    c.active = True
    session.add(c)
    session.commit()
    return RedirectResponse("/bills", status_code=303)


@router.post("/bills/{commitment_id}/pay", dependencies=[Depends(verify_csrf)])
def pay_bill(commitment_id: int, request: Request, amount: str = Form(""), account_id: str = Form(""),
             user: User = Depends(current_user), session: Session = Depends(get_session)):
    c = own_commitment(session, user, commitment_id)
    if not c.active:
        return RedirectResponse("/bills", status_code=303)   # already paid: never record it twice
    paise = c.amount_paise
    if amount.strip():
        paise, e = check_amount(amount)
        if e:
            raise HTTPException(status_code=400, detail=e)
    account, e = own_account(session, user, account_id)
    if e:
        raise HTTPException(status_code=400, detail=e)
    today = today_ist()
    row = record_payment(session, user, c, paise, today, account)
    if isinstance(row, Spend):
        alerts.after_spend(session, user, row, today)
        return RedirectResponse(f"/?recorded={row.id}", status_code=303)
    return RedirectResponse("/bills", status_code=303)


@router.post("/bills/{commitment_id}/skip", dependencies=[Depends(verify_csrf)])
def skip_bill(commitment_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    """Not due this time (e.g. a paused subscription): move to the next date without paying."""
    c = own_commitment(session, user, commitment_id)
    following = next_occurrence(c.next_due, c.frequency, c.next_due.day)
    if following is None:
        c.active = False
    else:
        c.next_due = following
    session.add(c)
    session.commit()
    return RedirectResponse("/bills", status_code=303)


@router.post("/bills/{commitment_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_bill(commitment_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    c = own_commitment(session, user, commitment_id)
    # Payments already made stay in the records, just no longer linked.
    for model in (Spend, Income):
        for row in session.exec(select(model).where(model.commitment_id == c.id)).all():
            row.commitment_id = None
            session.add(row)
    session.flush()
    session.delete(c)
    session.commit()
    return RedirectResponse("/bills", status_code=303)


# ---------------------------------------------------------------- upload a bill

@router.get("/bills/upload")
def upload_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    return render(request, "bill_upload.html", user=user, ai_on=ai.ai_allowed(ledger.get_settings(session, user)))


@router.post("/bills/upload", dependencies=[Depends(verify_csrf)])
async def upload_bill(request: Request, file: UploadFile | None = File(None), user: User = Depends(current_user),
                      session: Session = Depends(get_session)):
    data, content_type, error = await read_upload(file)
    settings = ledger.get_settings(session, user)
    if error:
        return render(request, "bill_upload.html", status_code=400, user=user, errors=[error],
                      ai_on=ai.ai_allowed(settings))
    doc = Document(user_id=user.id, title="Bill", category="bill", original_name=safe_filename(file.filename),
                   content_type=content_type, size_bytes=len(data), data=data)
    session.add(doc)
    session.commit()
    session.refresh(doc)

    fields, method = bill_reader.read(data, content_type, ai.ai_allowed(settings))
    today = today_ist()
    form = empty_form()
    form.update({
        "name": fields.name or "", "provider": fields.provider, "kind": fields.kind if fields.kind in KINDS_OUT else "other",
        "amount": paise_to_input(fields.amount_paise) if fields.amount_paise else "",
        "frequency": "once", "next_due": (fields.due_date or today).isoformat(),
        "issue_date": fields.issue_date.isoformat() if fields.issue_date and fields.issue_date <= today else "",
        "paid_now": fields.paid, "document_id": str(doc.id),
    })
    if fields.name:
        doc.title = f"{fields.name}{' · ' + fields.provider if fields.provider else ''}"[:100]
        session.add(doc)
        session.commit()
    return form_page(request, user, session, form, upload={"method": method, "found": fields.found, "doc": doc})


# ---------------------------------------------------------------- calendar

@router.get("/calendar")
def calendar_page(request: Request, month: str = "", user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    today = today_ist()
    shown = parse_month(month) or month_start(today)
    first, last = shown, next_month_start(shown) - timedelta(days=1)
    events: dict[date, list[dict]] = defaultdict(list)

    for c in ledger.active_commitments(session, user):
        for day in occurrences(c.next_due, c.frequency, last):
            if day >= first:
                events[day].append({"name": c.name, "amount": c.amount_paise, "kind": "in" if c.direction == "in" else "bill",
                                    "link": f"/bills/{c.id}/edit"})
    for model, day_col, kind, label in ((Spend, Spend.spent_on, "paid", "Paid"), (Income, Income.received_on, "in", "Received")):
        for row in session.exec(select(model).where(model.user_id == user.id, model.commitment_id != None,  # noqa: E711
                                                    day_col >= first, day_col <= last)).all():
            day = row.spent_on if model is Spend else row.received_on
            events[day].append({"name": f"{label}: {row.note or row.payee if model is Spend else row.payer}",
                                "amount": row.amount_paise, "kind": kind, "link": ""})
    family_id = ledger.family_id_of(session, user)
    if family_id:
        for bill in session.exec(select(Bill).where(Bill.family_id == family_id, Bill.due_date >= first,
                                                    Bill.due_date <= last)).all():
            share = session.exec(select(BillShare).where(BillShare.bill_id == bill.id,
                                                         BillShare.user_id == user.id)).first()
            events[bill.due_date].append({"name": f"{bill.name} (family)", "amount": share.share_paise if share else bill.amount_paise,
                                          "kind": "paid" if share and share.paid else "family", "link": "/family"})
        for g in session.exec(select(FamilyGoal).where(FamilyGoal.family_id == family_id, FamilyGoal.target_date >= first,
                                                       FamilyGoal.target_date <= last)).all():
            events[g.target_date].append({"name": f"Family goal: {g.name}", "amount": g.target_paise, "kind": "goal",
                                          "link": "/family/goals"})
    for g in session.exec(select(Goal).where(Goal.user_id == user.id, Goal.target_date >= first,
                                             Goal.target_date <= last)).all():
        events[g.target_date].append({"name": f"Goal: {g.name}", "amount": g.target_paise, "kind": "goal", "link": "/goals"})

    weeks = cal.Calendar(firstweekday=0).monthdatescalendar(shown.year, shown.month)
    return render(request, "calendar.html", user=user, month=shown, weeks=weeks, events=events, today=today,
                  agenda=sorted(events.items()),
                  prev_month=previous_month_start(shown).strftime("%Y-%m"),
                  next_month=next_month_start(shown).strftime("%Y-%m"))
