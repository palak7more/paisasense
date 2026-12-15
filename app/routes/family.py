"""Family: create or join a family, family spends, bills, shares and who has paid.

Privacy rules enforced here, on the server, for every request:
- Only members of a family can see anything about it.
- Only spends their owner marked as Family are shown. Personal spends never are.
- A member can only mark their OWN share as paid.
"""

import secrets
from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import now_ist, today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.models import Bill, BillShare, Family, FamilyInvite, FamilyMember, Spend, User
from app.rate_limit import join_limiter
from app.services.money import format_inr, parse_rupees, parse_rupees_or_zero
from app.services.charts import daily_bars, percent_change
from app.services.months import month_start, next_month_start, previous_month_start
from app.services.split import equal_split, shares_add_up
from app.templating import render

router = APIRouter()

INVITE_HOURS = 48
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I, easy to read out loud
CODE_LENGTH = 8


# ---------------------------------------------------------------- membership helpers

def user_family(session: Session, user: User) -> Family | None:
    member = session.exec(select(FamilyMember).where(FamilyMember.user_id == user.id)).first()
    return session.get(Family, member.family_id) if member else None


def require_family(session: Session, user: User) -> Family:
    family = user_family(session, user)
    if family is None:
        raise HTTPException(status_code=404, detail="You are not in a family.")
    return family


def family_members(session: Session, family: Family) -> list[User]:
    rows = session.exec(select(FamilyMember).where(FamilyMember.family_id == family.id)
                        .order_by(FamilyMember.id)).all()
    return [session.get(User, r.user_id) for r in rows]


def family_bill(session: Session, family: Family, bill_id: int) -> Bill:
    """The bill, only if it belongs to this user's family."""
    bill = session.get(Bill, bill_id)
    if bill is None or bill.family_id != family.id:
        raise HTTPException(status_code=404, detail="Bill not found.")
    return bill


def family_spends_in_month(session: Session, member_ids: list[int], month: date) -> list[Spend]:
    """Spends marked Family by members of this family. Personal spends are never included."""
    return list(session.exec(
        select(Spend)
        .where(Spend.user_id.in_(member_ids))
        .where(Spend.is_family == True)  # noqa: E712
        .where(Spend.spent_on >= month_start(month))
        .where(Spend.spent_on < next_month_start(month))
        .order_by(Spend.spent_on.desc(), Spend.id.desc())
    ).all())


@dataclass
class BillView:
    bill: Bill
    shares: list[BillShare]
    my_share: BillShare | None
    days_until_due: int

    @property
    def all_paid(self) -> bool:
        return all(s.paid for s in self.shares)


def bills_for(session: Session, family: Family, user: User, today: date) -> list[BillView]:
    views = []
    for bill in session.exec(select(Bill).where(Bill.family_id == family.id)).all():
        shares = list(session.exec(select(BillShare).where(BillShare.bill_id == bill.id)
                                   .order_by(BillShare.id)).all())
        mine = next((s for s in shares if s.user_id == user.id), None)
        views.append(BillView(bill, shares, mine, (bill.due_date - today).days))
    # Bills still being paid first, soonest due first.
    views.sort(key=lambda v: (v.all_paid, v.bill.due_date))
    return views


def new_invite_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


# ---------------------------------------------------------------- pages

def family_page(request, user, session, errors=None, form=None):
    family = user_family(session, user)
    status = 400 if errors else 200
    if family is None:
        return render(request, "family_start.html", status_code=status, user=user, errors=errors)

    today = today_ist()
    members = family_members(session, family)
    names = {m.id: m.name for m in members}
    spends = family_spends_in_month(session, list(names), today)
    last_month = [s for s in family_spends_in_month(session, list(names), previous_month_start(today))
                  if s.spent_on.day <= today.day]
    member_totals = {m.id: sum(s.amount_paise for s in spends if s.user_id == m.id) for m in members}
    invites = session.exec(select(FamilyInvite).where(
        FamilyInvite.family_id == family.id, FamilyInvite.expires_at > now_ist())).all()
    return render(
        request, "family.html", status_code=status, user=user, errors=errors, family=family,
        members=members, names=names, spends=spends, spends_total=sum(s.amount_paise for s in spends),
        bills=bills_for(session, family, user, today), invites=invites, month=today,
        form=form or {"name": "", "amount": "", "due_date": "", "shares": {}},
        member_totals=member_totals, day_bars=daily_bars(spends, month_start(today), today),
        change=percent_change(sum(s.amount_paise for s in spends), sum(s.amount_paise for s in last_month)),
    )


@router.get("/family")
def family_home(request: Request, user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    return family_page(request, user, session)


@router.post("/family/create", dependencies=[Depends(verify_csrf)])
def create_family(request: Request, name: str = Form(""), user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    if user_family(session, user):
        return family_page(request, user, session, errors=["You are already in a family."])
    name = name.strip()
    if not name or len(name) > 60:
        return family_page(request, user, session, errors=["Please give the family a name (up to 60 letters)."])
    family = Family(name=name, created_by=user.id)
    session.add(family)
    session.flush()
    session.add(FamilyMember(family_id=family.id, user_id=user.id))
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/invite", dependencies=[Depends(verify_csrf)])
def create_invite(user: User = Depends(current_user), session: Session = Depends(get_session)):
    family = require_family(session, user)
    session.add(FamilyInvite(family_id=family.id, code=new_invite_code(), created_by=user.id,
                             expires_at=now_ist() + timedelta(hours=INVITE_HOURS)))
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/join", dependencies=[Depends(verify_csrf)])
def join_family(request: Request, code: str = Form(""), user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    # Limit tries, so nobody can guess codes by trying thousands of them.
    if not join_limiter.allow(f"user:{user.id}"):
        return family_page(request, user, session, errors=["Too many tries. Wait a minute and try again."])
    if user_family(session, user):
        return family_page(request, user, session, errors=["You are already in a family."])

    code = code.strip().upper().replace(" ", "")
    invite = session.exec(select(FamilyInvite).where(FamilyInvite.code == code)).first()
    if invite is None or invite.expires_at <= now_ist():
        return family_page(request, user, session, errors=["That code is wrong or has expired. Ask for a new one."])

    session.add(FamilyMember(family_id=invite.family_id, user_id=user.id))
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/leave", dependencies=[Depends(verify_csrf)])
def leave_family(user: User = Depends(current_user), session: Session = Depends(get_session)):
    member = session.exec(select(FamilyMember).where(FamilyMember.user_id == user.id)).first()
    if member:
        session.delete(member)
        session.commit()
    return RedirectResponse("/family", status_code=303)


# ---------------------------------------------------------------- bills

@router.post("/family/bills", dependencies=[Depends(verify_csrf)])
async def add_bill(request: Request, user: User = Depends(current_user),
                   session: Session = Depends(get_session)):
    family = require_family(session, user)
    members = family_members(session, family)
    data = await request.form()
    form = {"name": str(data.get("name", "")), "amount": str(data.get("amount", "")),
            "due_date": str(data.get("due_date", "")),
            "shares": {m.id: str(data.get(f"share_{m.id}", "")).strip() for m in members}}

    errors = []
    name = form["name"].strip()
    if not name or len(name) > 60:
        errors.append("Please give the bill a name, like Electricity, EMI or Rent.")
    amount = None
    try:
        amount = parse_rupees(form["amount"])
    except ValueError as e:
        errors.append(f"Amount: {e}")
    try:
        due_date = date.fromisoformat(form["due_date"])
    except ValueError:
        errors.append("Please enter a valid due date.")

    # Shares: all boxes empty means split equally. Otherwise every share is
    # taken as typed (empty = ₹0) and they must add up exactly to the bill.
    shares = None
    if amount is not None:
        if all(v == "" for v in form["shares"].values()):
            shares = equal_split(amount, len(members))
        else:
            try:
                shares = [parse_rupees_or_zero(form["shares"][m.id]) for m in members]
            except ValueError as e:
                errors.append(f"Shares: {e}")
            if shares is not None and not shares_add_up(shares, amount):
                errors.append(f"Shares add up to {format_inr(sum(shares))}, but the bill is "
                              f"{format_inr(amount)}. They must match exactly.")

    if errors:
        return family_page(request, user, session, errors=errors, form=form)

    bill = Bill(family_id=family.id, name=name, amount_paise=amount, due_date=due_date, created_by=user.id)
    session.add(bill)
    session.flush()
    for member, share in zip(members, shares):
        session.add(BillShare(bill_id=bill.id, user_id=member.id, share_paise=share))
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/bills/{bill_id}/paid", dependencies=[Depends(verify_csrf)])
def toggle_my_share_paid(bill_id: int, user: User = Depends(current_user),
                         session: Session = Depends(get_session)):
    family = require_family(session, user)
    bill = family_bill(session, family, bill_id)
    # Only YOUR share of the bill can be changed by you.
    share = session.exec(select(BillShare).where(
        BillShare.bill_id == bill.id, BillShare.user_id == user.id)).first()
    if share is None:
        raise HTTPException(status_code=404, detail="You have no share in this bill.")
    share.paid = not share.paid
    share.paid_on = today_ist() if share.paid else None
    session.add(share)
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/bills/{bill_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_bill(bill_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    family = require_family(session, user)
    bill = family_bill(session, family, bill_id)
    if bill.created_by != user.id:
        raise HTTPException(status_code=403, detail="Only the person who added this bill can delete it.")
    for share in session.exec(select(BillShare).where(BillShare.bill_id == bill.id)).all():
        session.delete(share)
    session.flush()  # the shares point at the bill, so they must go first
    session.delete(bill)
    session.commit()
    return RedirectResponse("/family", status_code=303)
