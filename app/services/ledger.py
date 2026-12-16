"""Reads a user's money records from the database, in one place.

Every page, the assistant, the alerts and the insights use these helpers, so a
number shown in one place is always worked out the same way everywhere else.

Rules kept here:
- Only "completed" spends count. Failed payments are kept for the record only.
- Transfers between the user's own accounts are never spends or income.
- Only the user's own rows are read (every query filters on user_id).
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import (
    Account, Bill, BillShare, Commitment, FamilyMember, Income, Spend, SpendSplit, Transfer, User,
    UserSettings,
)
from app.services.safe_to_spend import SafeToSpend, period_bounds, safe_to_spend
from app.services.schedule import occurrences

COMPLETED = "completed"
FAILED = "failed"


# ---------------------------------------------------------------- settings

def get_settings(session: Session, user: User) -> UserSettings:
    """The user's settings row, made with the defaults the first time it is needed."""
    row = session.exec(select(UserSettings).where(UserSettings.user_id == user.id)).first()
    if row is None:
        row = UserSettings(user_id=user.id)
        session.add(row)
        session.commit()
        session.refresh(row)
    return row


# ---------------------------------------------------------------- spends and income

def spends_between(session: Session, user_id: int, start: date, end: date,
                   include_failed: bool = False) -> list[Spend]:
    """The user's spends from start to end (both included), newest first."""
    query = (select(Spend).where(Spend.user_id == user_id)
             .where(Spend.spent_on >= start).where(Spend.spent_on <= end))
    if not include_failed:
        query = query.where(Spend.status == COMPLETED)
    return list(session.exec(query.order_by(Spend.spent_on.desc(), Spend.id.desc())).all())


def incomes_between(session: Session, user_id: int, start: date, end: date) -> list[Income]:
    return list(session.exec(
        select(Income).where(Income.user_id == user_id)
        .where(Income.received_on >= start).where(Income.received_on <= end)
        .order_by(Income.received_on.desc(), Income.id.desc())
    ).all())


def total(rows) -> int:
    return sum(r.amount_paise for r in rows)


# ---------------------------------------------------------------- accounts and balance

@dataclass
class AccountLine:
    name: str
    kind: str
    balance_paise: int
    account: Account | None = None   # None = money not linked to any account


@dataclass
class Balance:
    lines: list[AccountLine] = field(default_factory=list)
    total_paise: int = 0
    has_accounts: bool = False
    known: bool = False    # False until there is an account or some income: spends alone are not a balance


def balances(session: Session, user: User) -> Balance:
    """Balance of each account: opening balance + income in - spends out +/- transfers.

    Only records dated on or after the day an account was added change its balance
    (the opening balance already includes what happened before). Income and spends
    not linked to an account are shown together on one line.
    """
    accounts = list(session.exec(select(Account).where(Account.user_id == user.id).order_by(Account.id)).all())
    by_id = {a.id: AccountLine(a.name, a.kind, a.opening_balance_paise, a) for a in accounts}
    since = {a.id: a.created_at.date() for a in accounts}
    unlinked = AccountLine("Not linked to an account", "none", 0)

    def line_for(account_id, day) -> AccountLine | None:
        if account_id in by_id:
            return by_id[account_id] if day >= since[account_id] else None
        return unlinked

    for s in session.exec(select(Spend).where(Spend.user_id == user.id, Spend.status == COMPLETED)).all():
        line = line_for(s.account_id, s.spent_on)
        if line:
            line.balance_paise -= s.amount_paise
    incomes = session.exec(select(Income).where(Income.user_id == user.id)).all()
    for i in incomes:
        line = line_for(i.account_id, i.received_on)
        if line:
            line.balance_paise += i.amount_paise
    for t in session.exec(select(Transfer).where(Transfer.user_id == user.id)).all():
        if t.from_account_id in by_id and t.moved_on >= since[t.from_account_id]:
            by_id[t.from_account_id].balance_paise -= t.amount_paise
        if t.to_account_id in by_id and t.moved_on >= since[t.to_account_id]:
            by_id[t.to_account_id].balance_paise += t.amount_paise

    lines = list(by_id.values())
    if unlinked.balance_paise or not lines:
        lines.append(unlinked)
    return Balance(lines, sum(l.balance_paise for l in lines), bool(accounts), bool(accounts or incomes))


# ---------------------------------------------------------------- family links

def family_id_of(session: Session, user: User) -> int | None:
    member = session.exec(select(FamilyMember).where(FamilyMember.user_id == user.id)).first()
    return member.family_id if member else None


@dataclass
class DuePayment:
    """Something the user still has to pay (or receive), on a date."""
    name: str
    due: date
    amount_paise: int
    kind: str          # commitment kind, or "family_bill", "owed"
    direction: str     # "out" or "in"
    link: str
    commitment: Commitment | None = None


def unpaid_family_shares(session: Session, user: User) -> list[DuePayment]:
    family_id = family_id_of(session, user)
    if family_id is None:
        return []
    rows = session.exec(
        select(Bill, BillShare).where(Bill.family_id == family_id).where(BillShare.bill_id == Bill.id)
        .where(BillShare.user_id == user.id).where(BillShare.paid == False)  # noqa: E712
    ).all()
    return [DuePayment(f"{bill.name} (your share)", bill.due_date, share.share_paise, "family_bill", "out",
                       "/family") for bill, share in rows]


def owed_by_me(session: Session, user: User) -> list[tuple[SpendSplit, Spend]]:
    """Shares of family spends others paid for, that this user has not paid back yet."""
    return list(session.exec(
        select(SpendSplit, Spend).where(SpendSplit.spend_id == Spend.id)
        .where(SpendSplit.user_id == user.id).where(SpendSplit.settled == False)  # noqa: E712
        .where(Spend.status == COMPLETED)
    ).all())


def owed_to_me(session: Session, user: User) -> list[tuple[SpendSplit, Spend]]:
    return list(session.exec(
        select(SpendSplit, Spend).where(SpendSplit.spend_id == Spend.id)
        .where(Spend.user_id == user.id).where(SpendSplit.settled == False)  # noqa: E712
        .where(Spend.status == COMPLETED)
    ).all())


# ---------------------------------------------------------------- commitments

def active_commitments(session: Session, user: User) -> list[Commitment]:
    return list(session.exec(
        select(Commitment).where(Commitment.user_id == user.id, Commitment.active == True)  # noqa: E712
        .order_by(Commitment.next_due)
    ).all())


def due_until(session: Session, user: User, until: date, direction: str = "out",
              include_family: bool = True) -> list[DuePayment]:
    """Unpaid payments due on or before `until`, overdue ones included, soonest first."""
    items = []
    for c in active_commitments(session, user):
        if c.direction != direction:
            continue
        for day in occurrences(c.next_due, c.frequency, until):
            items.append(DuePayment(c.name, day, c.amount_paise, c.kind, c.direction, "/bills", c))
    if direction == "out" and include_family:
        items += [d for d in unpaid_family_shares(session, user) if d.due <= until]
        for split, spend in owed_by_me(session, user):
            items.append(DuePayment(f"Pay back: {spend.payee}", spend.spent_on, split.share_paise, "owed", "out",
                                    "/family/settle"))
    items.sort(key=lambda d: (d.due, d.name))
    return items


# ---------------------------------------------------------------- Safe-to-Spend

def current_safe_to_spend(session: Session, user: User, today: date) -> SafeToSpend:
    settings = get_settings(session, user)
    start, end = period_bounds(today, settings.period_start_day)

    if settings.monthly_budget_paise:
        plan, source = settings.monthly_budget_paise, "budget"
    else:
        plan = total(incomes_between(session, user.id, start, end))
        source = "income" if plan > 0 else "none"

    spends = spends_between(session, user.id, start, today)
    spent_today = sum(s.amount_paise for s in spends if s.spent_on == today)
    commitments = sum(d.amount_paise for d in due_until(session, user, end))

    return safe_to_spend(
        plan_paise=plan, plan_source=source, savings_reserve_paise=settings.savings_target_paise,
        commitments_paise=commitments, spent_before_today_paise=total(spends) - spent_today,
        spent_today_paise=spent_today, today=today, period_start=start, period_end=end,
    )


def last_n_days(session: Session, user: User, today: date, days: int) -> list[Spend]:
    return spends_between(session, user.id, today - timedelta(days=days - 1), today)
