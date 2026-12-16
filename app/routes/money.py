"""Income, accounts and transfers between the user's own accounts.

Privacy: every lookup goes through own_income / own_account_or_404 / own_transfer,
which only find rows belonging to the logged-in user. Anyone else gets 404.
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.forms import check_amount, check_date, check_signed_amount, check_text, own_account
from app.models import Account, Income, Spend, Transfer, User
from app.services import ledger
from app.services.money import paise_to_input
from app.services.months import month_start, next_month_start, parse_month, previous_month_start
from app.templating import render

router = APIRouter()

INCOME_SOURCES = {
    "salary": "Salary",
    "stipend": "Internship stipend",
    "pocket_money": "Pocket money / allowance",
    "freelance": "Freelance",
    "refund": "Refund",
    "reimbursement": "Paid back by someone",
    "gift": "Gift",
    "other": "Other income",
}
ACCOUNT_KINDS = {"bank": "Bank account", "wallet": "UPI / wallet", "cash": "Cash", "card": "Credit card"}


def user_accounts(session: Session, user: User) -> list[Account]:
    return list(session.exec(select(Account).where(Account.user_id == user.id).order_by(Account.id)).all())


# ====================================================================== income

def own_income(session: Session, user: User, income_id: int) -> Income:
    income = session.get(Income, income_id)
    if income is None or income.user_id != user.id:
        raise HTTPException(status_code=404, detail="Income not found.")
    return income


def check_income_form(session: Session, user: User, form: dict) -> tuple[dict, list[str]]:
    clean, errors = {}, []
    clean["amount_paise"], e = check_amount(form["amount"])
    errors += [e] if e else []
    if form["source"] not in INCOME_SOURCES:
        errors.append("Please choose where the money came from.")
    clean["source"] = form["source"]
    clean["payer"], e = check_text(form["payer"], "who paid you", 100, required=False)
    errors += [e] if e else []
    clean["received_on"], e = check_date(form["received_on"])
    errors += [e] if e else []
    clean["account_id"], e = own_account(session, user, form["account_id"])
    errors += [e] if e else []
    clean["note"], e = check_text(form["note"], "the note", 200, required=False)
    errors += [e] if e else []
    return clean, errors


def income_page(request, user, session, month: date, form=None, errors=None, income=None):
    today = today_ist()
    rows = ledger.incomes_between(session, user.id, month_start(month), next_month_start(month) - timedelta(days=1))
    form = form or {"amount": "", "source": "salary", "payer": "", "received_on": today.isoformat(),
                    "account_id": "", "note": ""}
    by_source: dict[str, int] = {}
    for r in rows:
        by_source[r.source] = by_source.get(r.source, 0) + r.amount_paise
    return render(
        request, "income.html", status_code=400 if errors else 200, user=user, incomes=rows,
        total=ledger.total(rows), by_source=by_source, month=month, form=form, errors=errors, income=income,
        sources=INCOME_SOURCES, accounts=user_accounts(session, user), today=today.isoformat(),
        prev_month=previous_month_start(month).strftime("%Y-%m"),
        next_month=next_month_start(month).strftime("%Y-%m") if month < month_start(today) else None,
    )


@router.get("/income")
def list_income(request: Request, month: str = "", user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    return income_page(request, user, session, parse_month(month) or month_start(today_ist()))


def income_form(amount="", source="salary", payer="", received_on="", account_id="", note=""):
    return {"amount": amount, "source": source, "payer": payer, "received_on": received_on,
            "account_id": account_id, "note": note}


@router.post("/income", dependencies=[Depends(verify_csrf)])
def add_income(request: Request, amount: str = Form(""), source: str = Form(""), payer: str = Form(""),
               received_on: str = Form(""), account_id: str = Form(""), note: str = Form(""),
               user: User = Depends(current_user), session: Session = Depends(get_session)):
    form = income_form(amount, source, payer, received_on, account_id, note)
    clean, errors = check_income_form(session, user, form)
    if errors:
        return income_page(request, user, session, month_start(today_ist()), form, errors)
    session.add(Income(user_id=user.id, **clean))
    session.commit()
    return RedirectResponse(f"/income?month={clean['received_on']:%Y-%m}&saved=1", status_code=303)


@router.get("/income/{income_id}/edit")
def edit_income_page(income_id: int, request: Request, user: User = Depends(current_user),
                     session: Session = Depends(get_session)):
    income = own_income(session, user, income_id)
    form = income_form(paise_to_input(income.amount_paise), income.source, income.payer,
                       income.received_on.isoformat(), str(income.account_id or ""), income.note)
    return render(request, "income_form.html", user=user, income=income, form=form, sources=INCOME_SOURCES,
                  accounts=user_accounts(session, user), today=today_ist().isoformat())


@router.post("/income/{income_id}/edit", dependencies=[Depends(verify_csrf)])
def edit_income(income_id: int, request: Request, amount: str = Form(""), source: str = Form(""),
                payer: str = Form(""), received_on: str = Form(""), account_id: str = Form(""),
                note: str = Form(""), user: User = Depends(current_user), session: Session = Depends(get_session)):
    income = own_income(session, user, income_id)
    form = income_form(amount, source, payer, received_on, account_id, note)
    clean, errors = check_income_form(session, user, form)
    if errors:
        return render(request, "income_form.html", status_code=400, user=user, income=income, form=form,
                      errors=errors, sources=INCOME_SOURCES, accounts=user_accounts(session, user),
                      today=today_ist().isoformat())
    for key, value in clean.items():
        setattr(income, key, value)
    session.add(income)
    session.commit()
    return RedirectResponse(f"/income?month={income.received_on:%Y-%m}", status_code=303)


@router.post("/income/{income_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_income(income_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    income = own_income(session, user, income_id)
    month = income.received_on.strftime("%Y-%m")
    session.delete(income)
    session.commit()
    return RedirectResponse(f"/income?month={month}", status_code=303)


# ====================================================================== accounts and transfers

def own_account_or_404(session: Session, user: User, account_id: int) -> Account:
    account = session.get(Account, account_id)
    if account is None or account.user_id != user.id:
        raise HTTPException(status_code=404, detail="Account not found.")
    return account


def accounts_page(request, user, session, form=None, transfer_form=None, errors=None):
    today = today_ist()
    accounts = user_accounts(session, user)
    names = {a.id: a.name for a in accounts}
    transfers = session.exec(select(Transfer).where(Transfer.user_id == user.id)
                             .order_by(Transfer.moved_on.desc(), Transfer.id.desc()).limit(20)).all()
    return render(
        request, "accounts.html", status_code=400 if errors else 200, user=user, errors=errors,
        balance=ledger.balances(session, user), accounts=accounts, names=names, transfers=transfers,
        kinds=ACCOUNT_KINDS, today=today.isoformat(),
        form=form or {"name": "", "kind": "bank", "opening": ""},
        transfer_form=transfer_form or {"from_id": "", "to_id": "", "amount": "", "moved_on": today.isoformat(), "note": ""},
    )


@router.get("/accounts")
def accounts_home(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    return accounts_page(request, user, session)


@router.post("/accounts", dependencies=[Depends(verify_csrf)])
def add_account(request: Request, name: str = Form(""), kind: str = Form("bank"), opening: str = Form(""),
                user: User = Depends(current_user), session: Session = Depends(get_session)):
    form = {"name": name, "kind": kind, "opening": opening}
    errors = []
    clean_name, e = check_text(name, "a name", 40)
    errors += [e] if e else []
    if kind not in ACCOUNT_KINDS:
        errors.append("Please choose the kind of account.")
    balance, e = check_signed_amount(opening, "Balance today")
    errors += [e] if e else []
    if any(a.name.lower() == clean_name.lower() for a in user_accounts(session, user)):
        errors.append(f"You already have an account called {clean_name}.")
    if errors:
        return accounts_page(request, user, session, form=form, errors=errors)
    session.add(Account(user_id=user.id, name=clean_name, kind=kind, opening_balance_paise=balance))
    session.commit()
    return RedirectResponse("/accounts", status_code=303)


@router.post("/accounts/{account_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_account(account_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    account = own_account_or_404(session, user, account_id)
    # Spends and income stay; they just stop pointing at this account. Its transfers go with it.
    for model in (Spend, Income):
        for row in session.exec(select(model).where(model.account_id == account.id)).all():
            row.account_id = None
            session.add(row)
    for t in session.exec(select(Transfer).where(
            (Transfer.from_account_id == account.id) | (Transfer.to_account_id == account.id))).all():
        session.delete(t)
    session.flush()
    session.delete(account)
    session.commit()
    return RedirectResponse("/accounts", status_code=303)


@router.post("/transfers", dependencies=[Depends(verify_csrf)])
def add_transfer(request: Request, from_id: str = Form(""), to_id: str = Form(""), amount: str = Form(""),
                 moved_on: str = Form(""), note: str = Form(""), user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    form = {"from_id": from_id, "to_id": to_id, "amount": amount, "moved_on": moved_on, "note": note}
    errors = []
    source, e1 = own_account(session, user, from_id)
    target, e2 = own_account(session, user, to_id)
    if e1 or e2 or source is None or target is None:
        errors.append("Choose two of your accounts.")
    elif source == target:
        errors.append("Choose two different accounts.")
    paise, e = check_amount(amount)
    errors += [e] if e else []
    day, e = check_date(moved_on)
    errors += [e] if e else []
    clean_note, e = check_text(note, "the note", 200, required=False)
    errors += [e] if e else []
    if errors:
        return accounts_page(request, user, session, transfer_form=form, errors=errors)
    session.add(Transfer(user_id=user.id, from_account_id=source, to_account_id=target, amount_paise=paise,
                         moved_on=day, note=clean_note))
    session.commit()
    return RedirectResponse("/accounts", status_code=303)


@router.post("/transfers/{transfer_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_transfer(transfer_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    transfer = session.get(Transfer, transfer_id)
    if transfer is None or transfer.user_id != user.id:
        raise HTTPException(status_code=404, detail="Transfer not found.")
    session.delete(transfer)
    session.commit()
    return RedirectResponse("/accounts", status_code=303)
