"""Import a bank or UPI statement (CSV): preview every row, then save the ones the user ticks.

This is how transactions from UPI apps and banks reach PaisaSense without any
access to them: the user downloads their own statement and uploads it here.
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.forms import own_account
from app.models import Income, Spend, User
from app.routes.categories import category_by_name, own_category, remembered_category, user_categories
from app.routes.money import user_accounts
from app.services.money import parse_rupees
from app.services.sms_parser import payee_key
from app.services.statement import MAX_ROWS, parse_statement
from app.templating import render

router = APIRouter()

MAX_CSV_BYTES = 1024 * 1024
KINDS = {"spend": "Spend", "income": "Income", "refund": "Refund", "failed": "Failed payment", "skip": "Skip"}


def already_recorded(session: Session, user: User, day: date, amount: int, payee: str, direction: str) -> bool:
    model, column = (Spend, Spend.spent_on) if direction == "out" else (Income, Income.received_on)
    rows = session.exec(select(model).where(model.user_id == user.id, model.amount_paise == amount,
                                            column >= day - timedelta(days=1), column <= day + timedelta(days=1))).all()
    key = payee_key(payee)
    return any(payee_key(r.payee if direction == "out" else (r.payer or "")) == key or direction == "in" for r in rows)


@router.get("/import")
def import_page(request: Request, user: User = Depends(current_user)):
    return render(request, "import.html", user=user)


@router.post("/import", dependencies=[Depends(verify_csrf)])
async def preview(request: Request, file: UploadFile | None = File(None), user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    if file is None or not file.filename:
        return render(request, "import.html", status_code=400, user=user, errors=["Please choose a CSV file."])
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        return render(request, "import.html", status_code=400, user=user, errors=["That file is too big (1 MB limit)."])
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    if "\x00" in text:
        return render(request, "import.html", status_code=400, user=user, errors=["That is not a CSV text file."])
    rows, error = parse_statement(text)
    if error:
        return render(request, "import.html", status_code=400, user=user, errors=[error])

    categories = user_categories(session, user)
    view = []
    for r in rows:
        remembered = remembered_category(session, user, r.payee).get(payee_key(r.payee))
        category = category_by_name(session, user, remembered or r.category or "") if r.direction == "out" else None
        duplicate = already_recorded(session, user, r.day, r.amount_paise, r.payee, r.direction)
        kind = {"transfer": "skip"}.get(r.kind, r.kind)
        view.append({"row": r, "category_id": category.id if category else "", "duplicate": duplicate,
                     "kind": kind, "include": not duplicate and kind != "skip" and r.day <= today_ist()})
    return render(request, "import_preview.html", user=user, rows=view, categories=categories, kinds=KINDS,
                  accounts=user_accounts(session, user), truncated=len(rows) >= MAX_ROWS)


@router.post("/import/confirm", dependencies=[Depends(verify_csrf)])
async def confirm(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    data = await request.form()
    account_id, error = own_account(session, user, str(data.get("account_id", "")))
    if error:
        raise HTTPException(status_code=400, detail=error)
    today = today_ist()
    saved = 0
    count = min(int(data.get("count", "0") or 0) if str(data.get("count", "0")).isdigit() else 0, MAX_ROWS)
    for i in range(count):
        if data.get(f"include_{i}") != "on":
            continue
        kind = str(data.get(f"kind_{i}", "skip"))
        if kind not in KINDS or kind == "skip":
            continue
        try:
            day = date.fromisoformat(str(data.get(f"day_{i}", "")))
            amount = parse_rupees(str(data.get(f"amount_{i}", "")))
        except ValueError:
            continue
        if day > today:
            continue
        payee = " ".join(str(data.get(f"payee_{i}", "")).split())[:100] or "Unknown"
        if kind in ("spend", "failed"):
            category = None
            cat_text = str(data.get(f"category_{i}", ""))
            if cat_text.isdigit():
                category = own_category(session, user, int(cat_text))
            session.add(Spend(user_id=user.id, amount_paise=amount, payee=payee, spent_on=day, source="csv",
                              category_id=category.id if category else None, account_id=account_id,
                              status="failed" if kind == "failed" else "completed"))
        else:
            session.add(Income(user_id=user.id, amount_paise=amount, source="refund" if kind == "refund" else "other",
                               payer=payee, received_on=day, account_id=account_id, origin="csv"))
        saved += 1
    session.commit()
    return render(request, "import.html", user=user, saved=saved)
