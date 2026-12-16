"""Family: create or join a family, family spends, bills, shares, goals, settling up and reports.

Privacy and permission rules enforced here, on the server, for every request:
- Only members of a family can see anything about it.
- Only spends their owner marked as Family are shown. Personal spends never are.
- A member can only mark their OWN share as paid.
- What a member may change depends on their role:
    admin        everything, including roles and removing members
    member       add bills, family goals and invite codes
    contributor  pay their own shares and add to family goals
    viewer       look only
"""

import secrets
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import now_ist, today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.forms import check_amount, check_date, check_text
from app.models import (
    Bill, BillShare, Category, Family, FamilyGoal, FamilyGoalContribution, FamilyInvite, FamilyMember, Income,
    Spend, SpendSplit, User,
)
from app.rate_limit import join_limiter
from app.services import alerts
from app.services.charts import daily_bars, percent_change
from app.services.goals import goal_plan
from app.services.money import format_inr, parse_rupees, parse_rupees_or_zero
from app.services.months import month_start, next_month_start, parse_month, previous_month_start
from app.services.split import equal_split, shares_add_up
from app.templating import render

router = APIRouter()

INVITE_HOURS = 48
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I, easy to read out loud
CODE_LENGTH = 8

ROLES = {
    "admin": "Admin",
    "member": "Member",
    "contributor": "Can contribute",
    "viewer": "View only",
}
CAN_ADD = {"admin", "member"}                       # bills, goals, invites
CAN_CONTRIBUTE = {"admin", "member", "contributor"}  # pay own share, add to goals


# ---------------------------------------------------------------- membership helpers

def membership(session: Session, user: User) -> FamilyMember | None:
    return session.exec(select(FamilyMember).where(FamilyMember.user_id == user.id)).first()


def user_family(session: Session, user: User) -> Family | None:
    member = membership(session, user)
    return session.get(Family, member.family_id) if member else None


def require_family(session: Session, user: User) -> Family:
    family = user_family(session, user)
    if family is None:
        raise HTTPException(status_code=404, detail="You are not in a family.")
    return family


def require_role(session: Session, user: User, allowed: set[str]) -> tuple[Family, FamilyMember]:
    """The user's family and membership, if their role is allowed. Otherwise 403 (or 404 outside a family)."""
    family = require_family(session, user)
    member = membership(session, user)
    if member.role not in allowed:
        raise HTTPException(status_code=403, detail="Your role in this family does not allow that. Ask the family admin.")
    return family, member


def family_members(session: Session, family: Family) -> list[User]:
    rows = session.exec(select(FamilyMember).where(FamilyMember.family_id == family.id)
                        .order_by(FamilyMember.id)).all()
    return [session.get(User, r.user_id) for r in rows]


def family_roles(session: Session, family: Family) -> dict[int, str]:
    rows = session.exec(select(FamilyMember).where(FamilyMember.family_id == family.id)).all()
    return {r.user_id: r.role for r in rows}


def family_bill(session: Session, family: Family, bill_id: int) -> Bill:
    """The bill, only if it belongs to this user's family."""
    bill = session.get(Bill, bill_id)
    if bill is None or bill.family_id != family.id:
        raise HTTPException(status_code=404, detail="Bill not found.")
    return bill


def family_spends_between(session: Session, member_ids: list[int], start: date, end: date) -> list[Spend]:
    """Spends marked Family by members of this family. Personal spends are never included."""
    return list(session.exec(
        select(Spend)
        .where(Spend.user_id.in_(member_ids))
        .where(Spend.is_family == True)  # noqa: E712
        .where(Spend.status == "completed")
        .where(Spend.spent_on >= start)
        .where(Spend.spent_on <= end)
        .order_by(Spend.spent_on.desc(), Spend.id.desc())
    ).all())


def family_spends_in_month(session: Session, member_ids: list[int], month: date) -> list[Spend]:
    return family_spends_between(session, member_ids, month_start(month), next_month_start(month) - timedelta(days=1))


def by_category_name(session: Session, spends: list[Spend]) -> list[tuple[str, int]]:
    """Totals per category name. Each person has their own categories, so names are joined up."""
    names = {}
    ids = {s.category_id for s in spends if s.category_id}
    if ids:
        names = {c.id: c.name for c in session.exec(select(Category).where(Category.id.in_(ids))).all()}
    totals: dict[str, int] = defaultdict(int)
    for s in spends:
        totals[names.get(s.category_id, "Needs a category")] += s.amount_paise
    return sorted(totals.items(), key=lambda kv: -kv[1])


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


# ---------------------------------------------------------------- settling up

@dataclass
class Debt:
    split: SpendSplit
    spend: Spend
    debtor: User
    payer: User


def open_debts(session: Session, member_ids: list[int]) -> list[Debt]:
    """Unsettled shares of family spends between these members."""
    rows = session.exec(
        select(SpendSplit, Spend).where(SpendSplit.spend_id == Spend.id)
        .where(SpendSplit.settled == False)  # noqa: E712
        .where(Spend.user_id.in_(member_ids)).where(SpendSplit.user_id.in_(member_ids))
        .where(Spend.status == "completed").order_by(Spend.spent_on)
    ).all()
    return [Debt(split, spend, session.get(User, split.user_id), session.get(User, spend.user_id))
            for split, spend in rows]


def net_balances(debts: list[Debt]) -> list[tuple[User, User, int]]:
    """Who owes whom, after netting both ways between each pair: [(debtor, creditor, paise)]."""
    pair: dict[tuple[int, int], int] = defaultdict(int)
    people = {}
    for d in debts:
        people[d.debtor.id], people[d.payer.id] = d.debtor, d.payer
        a, b = sorted((d.debtor.id, d.payer.id))
        # Positive means a owes b.
        pair[(a, b)] += d.split.share_paise if d.debtor.id == a else -d.split.share_paise
    result = []
    for (a, b), amount in pair.items():
        if amount > 0:
            result.append((people[a], people[b], amount))
        elif amount < 0:
            result.append((people[b], people[a], -amount))
    return sorted(result, key=lambda r: -r[2])


# ---------------------------------------------------------------- pages

def family_page(request, user, session, errors=None, form=None):
    family = user_family(session, user)
    status = 400 if errors else 200
    if family is None:
        return render(request, "family_start.html", status_code=status, user=user, errors=errors)

    today = today_ist()
    members = family_members(session, family)
    names = {m.id: m.name for m in members}
    roles = family_roles(session, family)
    spends = family_spends_in_month(session, list(names), today)
    last_month = [s for s in family_spends_in_month(session, list(names), previous_month_start(today))
                  if s.spent_on.day <= today.day]
    member_totals = {m.id: sum(s.amount_paise for s in spends if s.user_id == m.id) for m in members}
    invites = session.exec(select(FamilyInvite).where(
        FamilyInvite.family_id == family.id, FamilyInvite.expires_at > now_ist())).all()
    debts = open_debts(session, list(names))
    goals = session.exec(select(FamilyGoal).where(FamilyGoal.family_id == family.id)
                         .order_by(FamilyGoal.target_date)).all()
    return render(
        request, "family.html", status_code=status, user=user, errors=errors, family=family,
        members=members, names=names, roles=roles, role_names=ROLES, my_role=roles.get(user.id, "viewer"),
        can_add=roles.get(user.id) in CAN_ADD, can_contribute=roles.get(user.id) in CAN_CONTRIBUTE,
        spends=spends, spends_total=sum(s.amount_paise for s in spends),
        bills=bills_for(session, family, user, today), invites=invites, month=today,
        form=form or {"name": "", "amount": "", "due_date": "", "shares": {}},
        member_totals=member_totals, day_bars=daily_bars(spends, month_start(today), today),
        change=percent_change(sum(s.amount_paise for s in spends), sum(s.amount_paise for s in last_month)),
        categories=by_category_name(session, spends), balances=net_balances(debts),
        goals=[(g, goal_total(session, g)) for g in goals],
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
    session.add(FamilyMember(family_id=family.id, user_id=user.id, role="admin"))
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/invite", dependencies=[Depends(verify_csrf)])
def create_invite(user: User = Depends(current_user), session: Session = Depends(get_session)):
    family, _ = require_role(session, user, CAN_ADD)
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

    session.add(FamilyMember(family_id=invite.family_id, user_id=user.id, role="member"))
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/leave", dependencies=[Depends(verify_csrf)])
def leave_family(user: User = Depends(current_user), session: Session = Depends(get_session)):
    member = membership(session, user)
    if member:
        family_id, was_admin = member.family_id, member.role == "admin"
        session.delete(member)
        session.flush()
        # A family is never left without an admin: the longest-standing member takes over.
        others = session.exec(select(FamilyMember).where(FamilyMember.family_id == family_id)
                              .order_by(FamilyMember.id)).all()
        if was_admin and others and not any(o.role == "admin" for o in others):
            others[0].role = "admin"
            session.add(others[0])
        session.commit()
    return RedirectResponse("/family", status_code=303)


# ---------------------------------------------------------------- roles

@router.post("/family/members/{member_user_id}/role", dependencies=[Depends(verify_csrf)])
def change_role(member_user_id: int, role: str = Form(""), user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    family, _ = require_role(session, user, {"admin"})
    if role not in ROLES:
        raise HTTPException(status_code=400, detail="Unknown role.")
    target = session.exec(select(FamilyMember).where(FamilyMember.family_id == family.id,
                                                     FamilyMember.user_id == member_user_id)).first()
    if target is None:
        raise HTTPException(status_code=404, detail="That person is not in your family.")
    admins = [r for r in family_roles(session, family).values() if r == "admin"]
    if target.role == "admin" and role != "admin" and len(admins) == 1:
        raise HTTPException(status_code=400, detail="The family needs at least one admin. Make someone else admin first.")
    target.role = role
    session.add(target)
    session.commit()
    return RedirectResponse("/family", status_code=303)


@router.post("/family/members/{member_user_id}/remove", dependencies=[Depends(verify_csrf)])
def remove_member(member_user_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    family, _ = require_role(session, user, {"admin"})
    if member_user_id == user.id:
        raise HTTPException(status_code=400, detail="To leave the family yourself, use Leave family.")
    target = session.exec(select(FamilyMember).where(FamilyMember.family_id == family.id,
                                                     FamilyMember.user_id == member_user_id)).first()
    if target is None:
        raise HTTPException(status_code=404, detail="That person is not in your family.")
    session.delete(target)
    session.commit()
    return RedirectResponse("/family", status_code=303)


# ---------------------------------------------------------------- bills

@router.post("/family/bills", dependencies=[Depends(verify_csrf)])
async def add_bill(request: Request, user: User = Depends(current_user),
                   session: Session = Depends(get_session)):
    family, _ = require_role(session, user, CAN_ADD)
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
    for member, share in zip(members, shares):
        if member.id != user.id and share > 0:
            alerts.notify(session, member, "family", f"New family bill: {name}",
                          f"{user.name} added {name} ({format_inr(amount)}), due {due_date:%d %b}. "
                          f"Your share is {format_inr(share)}.", f"familybill:{bill.id}", "/family")
    return RedirectResponse("/family", status_code=303)


@router.post("/family/bills/{bill_id}/paid", dependencies=[Depends(verify_csrf)])
def toggle_my_share_paid(bill_id: int, user: User = Depends(current_user),
                         session: Session = Depends(get_session)):
    family, _ = require_role(session, user, CAN_CONTRIBUTE)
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
    if bill.created_by != user.id and membership(session, user).role != "admin":
        raise HTTPException(status_code=403, detail="Only the person who added this bill can delete it.")
    for share in session.exec(select(BillShare).where(BillShare.bill_id == bill.id)).all():
        session.delete(share)
    session.flush()  # the shares point at the bill, so they must go first
    session.delete(bill)
    session.commit()
    return RedirectResponse("/family", status_code=303)


# ---------------------------------------------------------------- family goals

def goal_total(session: Session, goal: FamilyGoal) -> int:
    return sum(c.amount_paise for c in session.exec(
        select(FamilyGoalContribution).where(FamilyGoalContribution.goal_id == goal.id)).all())


def family_goal(session: Session, family: Family, goal_id: int) -> FamilyGoal:
    goal = session.get(FamilyGoal, goal_id)
    if goal is None or goal.family_id != family.id:
        raise HTTPException(status_code=404, detail="Goal not found.")
    return goal


def family_goals_page(request, user, session, form=None, errors=None):
    family = require_family(session, user)
    today = today_ist()
    names = {m.id: m.name for m in family_members(session, family)}
    roles = family_roles(session, family)
    views = []
    for g in session.exec(select(FamilyGoal).where(FamilyGoal.family_id == family.id)
                          .order_by(FamilyGoal.target_date)).all():
        history = list(session.exec(select(FamilyGoalContribution).where(FamilyGoalContribution.goal_id == g.id)
                                    .order_by(FamilyGoalContribution.contributed_on.desc(),
                                              FamilyGoalContribution.id.desc())).all())
        saved = sum(c.amount_paise for c in history)
        by_member: dict[int, int] = defaultdict(int)
        for c in history:
            by_member[c.user_id] += c.amount_paise
        views.append({"goal": g, "saved": saved, "history": history, "by_member": dict(by_member),
                      "plan": goal_plan(g.target_paise, saved, g.target_date, today, g.start_date)})
    return render(request, "family_goals.html", status_code=400 if errors else 200, user=user, family=family,
                  goals=views, names=names, errors=errors, today=today.isoformat(),
                  can_add=roles.get(user.id) in CAN_ADD, can_contribute=roles.get(user.id) in CAN_CONTRIBUTE,
                  is_admin=roles.get(user.id) == "admin",
                  form=form or {"name": "", "target": "", "target_date": ""})


@router.get("/family/goals")
def family_goals(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    return family_goals_page(request, user, session)


@router.post("/family/goals", dependencies=[Depends(verify_csrf)])
def add_family_goal(request: Request, name: str = Form(""), target: str = Form(""), target_date: str = Form(""),
                    user: User = Depends(current_user), session: Session = Depends(get_session)):
    family, _ = require_role(session, user, CAN_ADD)
    form = {"name": name, "target": target, "target_date": target_date}
    errors = []
    clean_name, e = check_text(name, "a goal name", 60)
    errors += [e] if e else []
    paise, e = check_amount(target, "Target")
    errors += [e] if e else []
    day, e = check_date(target_date, "target date", allow_future=True)
    errors += [e] if e else []
    if day and day <= today_ist():
        errors.append("The target date must be after today.")
    if errors:
        return family_goals_page(request, user, session, form, errors)
    session.add(FamilyGoal(family_id=family.id, name=clean_name, target_paise=paise, start_date=today_ist(),
                           target_date=day, created_by=user.id))
    session.commit()
    return RedirectResponse("/family/goals", status_code=303)


@router.post("/family/goals/{goal_id}/contribute", dependencies=[Depends(verify_csrf)])
def contribute(goal_id: int, request: Request, amount: str = Form(""), note: str = Form(""),
               user: User = Depends(current_user), session: Session = Depends(get_session)):
    family, _ = require_role(session, user, CAN_CONTRIBUTE)
    goal = family_goal(session, family, goal_id)
    paise, e = check_amount(amount)
    clean_note, e2 = check_text(note, "the note", 200, required=False)
    if e or e2:
        return family_goals_page(request, user, session, errors=[x for x in (e, e2) if x])
    session.add(FamilyGoalContribution(goal_id=goal.id, user_id=user.id, amount_paise=paise,
                                       contributed_on=today_ist(), note=clean_note))
    session.commit()
    return RedirectResponse("/family/goals", status_code=303)


@router.post("/family/goals/{goal_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_family_goal(goal_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    family = require_family(session, user)
    goal = family_goal(session, family, goal_id)
    if goal.created_by != user.id and membership(session, user).role != "admin":
        raise HTTPException(status_code=403, detail="Only the person who made this goal, or an admin, can delete it.")
    for c in session.exec(select(FamilyGoalContribution).where(FamilyGoalContribution.goal_id == goal.id)).all():
        session.delete(c)
    session.flush()
    session.delete(goal)
    session.commit()
    return RedirectResponse("/family/goals", status_code=303)


# ---------------------------------------------------------------- settle up

@router.get("/family/settle")
def settle_page(request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)):
    family = require_family(session, user)
    ids = [m.id for m in family_members(session, family)]
    debts = open_debts(session, ids)
    mine = [d for d in debts if user.id in (d.debtor.id, d.payer.id)]
    return render(request, "family_settle.html", user=user, family=family, debts=mine,
                  balances=net_balances(debts))


@router.post("/family/settle/{split_id}", dependencies=[Depends(verify_csrf)])
def settle(split_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    """Record that a share was paid back. Only the two people involved may do this.

    The money moving is recorded on both sides: a spend for the person paying back,
    and a "paid back by someone" income for the person who paid first.
    """
    split = session.get(SpendSplit, split_id)
    spend = session.get(Spend, split.spend_id) if split else None
    if split is None or spend is None or user.id not in (split.user_id, spend.user_id):
        raise HTTPException(status_code=404, detail="Not found.")
    if split.settled:
        return RedirectResponse("/family/settle", status_code=303)   # already done: never record it twice
    debtor, payer = session.get(User, split.user_id), session.get(User, spend.user_id)
    category = session.get(Category, spend.category_id) if spend.category_id else None
    debtor_category = None
    if category:
        debtor_category = session.exec(select(Category).where(
            Category.user_id == debtor.id, Category.name == category.name)).first()
    today = today_ist()
    session.add(Spend(user_id=debtor.id, amount_paise=split.share_paise, payee=payer.name,
                      category_id=debtor_category.id if debtor_category else None, spent_on=today,
                      note=f"Share of {spend.payee} ({spend.spent_on:%d %b})", source="settlement"))
    session.add(Income(user_id=payer.id, amount_paise=split.share_paise, source="reimbursement", payer=debtor.name,
                       received_on=today, note=f"Share of {spend.payee} ({spend.spent_on:%d %b})", origin="settlement"))
    split.settled, split.settled_on = True, today
    session.add(split)
    session.commit()
    other = payer if user.id == debtor.id else debtor
    alerts.notify(session, other, "family", f"Settled: {format_inr(split.share_paise)}",
                  f"{debtor.name} paid {payer.name} back for {spend.payee}.", f"settled:{split.id}", "/family/settle")
    return RedirectResponse("/family/settle", status_code=303)


# ---------------------------------------------------------------- household report

@router.get("/family/report")
def family_report(request: Request, month: str = "", user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    family = require_family(session, user)
    today = today_ist()
    shown = parse_month(month) or month_start(today)
    start, end = month_start(shown), next_month_start(shown) - timedelta(days=1)
    members = family_members(session, family)
    names = {m.id: m.name for m in members}
    spends = family_spends_between(session, list(names), start, end)
    bills = [b for b in bills_for(session, family, user, today) if start <= b.bill.due_date <= end]
    contributions = session.exec(
        select(FamilyGoalContribution, FamilyGoal).where(FamilyGoalContribution.goal_id == FamilyGoal.id)
        .where(FamilyGoal.family_id == family.id)
        .where(FamilyGoalContribution.contributed_on >= start).where(FamilyGoalContribution.contributed_on <= end)
    ).all()
    settled = session.exec(
        select(SpendSplit, Spend).where(SpendSplit.spend_id == Spend.id).where(SpendSplit.settled == True)  # noqa: E712
        .where(SpendSplit.settled_on >= start).where(SpendSplit.settled_on <= end)
        .where(Spend.user_id.in_(list(names)))
    ).all()
    return render(
        request, "family_report.html", user=user, family=family, month=shown, names=names,
        total=sum(s.amount_paise for s in spends), categories=by_category_name(session, spends),
        member_totals=[(m, sum(s.amount_paise for s in spends if s.user_id == m.id)) for m in members],
        bills=bills, contributions=contributions, settled=settled, spend_count=len(spends),
        prev_month=previous_month_start(shown).strftime("%Y-%m"),
        next_month=next_month_start(shown).strftime("%Y-%m") if shown < month_start(today) else None,
    )
