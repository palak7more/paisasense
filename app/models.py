"""Database tables."""

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Column, LargeBinary, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.clock import now_ist


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(max_length=100)
    # Stored in lower case so "Asha@x.com" and "asha@x.com" are the same account.
    email: str = Field(max_length=254, unique=True, index=True)
    # Only the Argon2 hash is stored, never the password itself.
    password_hash: str
    created_at: datetime = Field(default_factory=now_ist)


class UserSession(SQLModel, table=True):
    """One logged-in browser. Logging out deletes the row, so the cookie stops working.

    The cookie holds a random session id; only its SHA-256 hash is stored here,
    so someone who reads the database still cannot log in as anyone.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    token_hash: str = Field(unique=True, index=True)
    created_at: datetime = Field(default_factory=now_ist)
    expires_at: datetime


class Category(SQLModel, table=True):
    """Each user has their own list: the starting categories plus any they add."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str = Field(max_length=40)


class Spend(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    # The owner. Only this user can see, edit or delete the spend.
    user_id: int = Field(foreign_key="user.id", index=True)
    # Whole paise, never a float: ₹1,110.50 is stored as 111050.
    amount_paise: int
    payee: str = Field(max_length=100)
    # None means "Needs a category".
    category_id: Optional[int] = Field(default=None, foreign_key="category.id")
    spent_on: date = Field(index=True)  # the date in Indian time
    note: str = Field(default="", max_length=200)
    # Personal by default. Only spends marked Family will show on the family dashboard.
    is_family: bool = Field(default=False)
    source: str = Field(default="manual", max_length=20)  # "manual", "sms", "voice", "csv" or "settlement"
    created_at: datetime = Field(default_factory=now_ist)
    # Which of the user's accounts the money left from. None = not recorded.
    account_id: Optional[int] = Field(default=None, foreign_key="account.id")
    # "completed" counts in every total. "failed" is kept for the record but never counted.
    status: str = Field(default="completed", max_length=12)
    # Set when this spend paid a bill, subscription or EMI from the Bills page.
    commitment_id: Optional[int] = Field(default=None, foreign_key="commitment.id")


class Budget(SQLModel, table=True):
    """A monthly limit for one of the user's categories. It applies every month."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    category_id: int = Field(foreign_key="category.id", unique=True)
    limit_paise: int


class Goal(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str = Field(max_length=60)
    target_paise: int
    saved_paise: int = 0
    start_date: date      # the day the goal was made, used to tell if it is behind
    target_date: date


class ApiToken(SQLModel, table=True):
    """The personal token a phone uses to send SMS to /api/sms. One per user.

    Only a SHA-256 hash is stored. The token itself is shown to the user once.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", unique=True)
    token_hash: str = Field(unique=True, index=True)
    created_at: datetime = Field(default_factory=now_ist)


class PayeeChoice(SQLModel, table=True):
    """Remembers the category a user picked for a payee, for next time."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    payee_key: str = Field(max_length=100)  # lower case, single spaces
    category_id: int = Field(foreign_key="category.id")


class SmsReceipt(SQLModel, table=True):
    """Stops the same SMS being saved twice.

    The fingerprint is a keyed one-way hash (HMAC) of the message. The message
    cannot be rebuilt from it, so no SMS text is ever stored.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    fingerprint: str = Field(index=True, max_length=64)
    spend_id: Optional[int] = Field(default=None, foreign_key="spend.id")


class Family(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(max_length=60)
    created_by: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=now_ist)


class FamilyMember(SQLModel, table=True):
    """A user belongs to at most one family (user_id is unique).

    role decides what they may do in the family (never in anyone's personal data):
      admin        everything, including changing roles and removing members
      member       add bills, family goals and shared spends; pay and contribute
      contributor  pay their own shares and contribute to goals, nothing else
      viewer       look only
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    family_id: int = Field(foreign_key="family.id", index=True)
    user_id: int = Field(foreign_key="user.id", unique=True)
    joined_at: datetime = Field(default_factory=now_ist)
    role: str = Field(default="member", max_length=12)


class FamilyInvite(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    family_id: int = Field(foreign_key="family.id", index=True)
    code: str = Field(unique=True, index=True, max_length=12)
    expires_at: datetime
    created_by: int = Field(foreign_key="user.id")


class Bill(SQLModel, table=True):
    """A family bill such as electricity, EMI or rent."""

    id: Optional[int] = Field(default=None, primary_key=True)
    family_id: int = Field(foreign_key="family.id", index=True)
    name: str = Field(max_length=60)
    amount_paise: int
    due_date: date
    created_by: int = Field(foreign_key="user.id")


class BillShare(SQLModel, table=True):
    """One person's part of a bill. All shares of a bill add up exactly to the bill."""

    id: Optional[int] = Field(default=None, primary_key=True)
    bill_id: int = Field(foreign_key="bill.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    share_paise: int
    paid: bool = False
    paid_on: Optional[date] = None


# ====================================================================== money in, accounts

class Account(SQLModel, table=True):
    """A place money sits: a bank account, UPI wallet, cash, card. Only for the user's own records."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str = Field(max_length=40)
    kind: str = Field(default="bank", max_length=12)  # bank, cash, wallet, card
    # What was in it on the day it was added to PaisaSense. Can be negative (a card).
    opening_balance_paise: int = 0
    created_at: datetime = Field(default_factory=now_ist)


class Income(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    amount_paise: int
    # salary, stipend, pocket_money, freelance, refund, reimbursement, gift, other
    source: str = Field(max_length=20)
    payer: str = Field(default="", max_length=100)
    received_on: date = Field(index=True)
    note: str = Field(default="", max_length=200)
    account_id: Optional[int] = Field(default=None, foreign_key="account.id")
    commitment_id: Optional[int] = Field(default=None, foreign_key="commitment.id")
    # For a refund: the spend it gave money back for, if known.
    refund_of_spend_id: Optional[int] = Field(default=None, foreign_key="spend.id")
    origin: str = Field(default="manual", max_length=20)  # manual, sms, csv, settlement
    created_at: datetime = Field(default_factory=now_ist)


class Transfer(SQLModel, table=True):
    """Money moved between two of the user's own accounts. Never a spend, never income."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    from_account_id: int = Field(foreign_key="account.id")
    to_account_id: int = Field(foreign_key="account.id")
    amount_paise: int
    moved_on: date
    note: str = Field(default="", max_length=200)
    created_at: datetime = Field(default_factory=now_ist)


class UserSettings(SQLModel, table=True):
    """One row per user. Missing row = all defaults (see services/settings)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", unique=True)
    # The whole month's spending plan. None = use the income recorded in the period.
    monthly_budget_paise: Optional[int] = None
    # Money set aside for savings each period, kept out of Safe-to-Spend.
    savings_target_paise: int = 0
    # The day of the month a budget period starts (salary or stipend day). 1-28.
    period_start_day: int = 1
    # A payment this big gets a "large payment" alert.
    large_payment_paise: int = 5_000_00
    notify_payments: bool = True
    notify_bills: bool = True
    notify_insights: bool = True
    notify_safety: bool = True
    # Off by default. Only when on (and the server has a key) may data go to Claude.
    ai_enabled: bool = False
    language: str = Field(default="en", max_length=5)  # en, hi, mr


# ====================================================================== bills, subscriptions, income dates

class Commitment(SQLModel, table=True):
    """A payment that will happen: a bill, subscription, rent, EMI, or an expected income date.

    frequency "once" is a single bill. Paying it records a spend (or an income for
    direction "in") and moves next_due on, or closes a one-off bill.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str = Field(max_length=60)
    provider: str = Field(default="", max_length=100)
    # electricity, water, gas, internet, rent, mobile, ott, gym, insurance, emi,
    # credit_card, education, other; for money in: salary, stipend, pocket_money, other_income
    kind: str = Field(default="other", max_length=20)
    direction: str = Field(default="out", max_length=3)  # "out" or "in"
    amount_paise: int
    frequency: str = Field(default="monthly", max_length=10)  # once, weekly, monthly, quarterly, yearly
    next_due: date = Field(index=True)
    issue_date: Optional[date] = None
    category_id: Optional[int] = Field(default=None, foreign_key="category.id")
    remind_days_before: int = 3
    active: bool = True
    last_paid_on: Optional[date] = None
    document_id: Optional[int] = Field(default=None, foreign_key="document.id")
    created_at: datetime = Field(default_factory=now_ist)


# ====================================================================== notifications

class Notification(SQLModel, table=True):
    """In-app notification. dedupe_key stops the same alert being made twice."""

    __table_args__ = (UniqueConstraint("user_id", "dedupe_key", name="uq_notification_user_key"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    kind: str = Field(max_length=20)  # payment, bill, budget, insight, safety, family, goal
    title: str = Field(max_length=120)
    body: str = Field(max_length=400)
    link: str = Field(default="", max_length=200)
    dedupe_key: str = Field(max_length=120)
    created_at: datetime = Field(default_factory=now_ist)
    read: bool = False


# ====================================================================== documents

class Document(SQLModel, table=True):
    """A file in the user's vault. The bytes live in the database (hosts like Render and
    Vercel have no lasting disk) and are only ever sent to the owner."""

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    title: str = Field(max_length=100)
    # bill, receipt, payment_proof, insurance, financial_record, other
    category: str = Field(default="other", max_length=20)
    original_name: str = Field(max_length=150)
    content_type: str = Field(max_length=40)
    size_bytes: int
    data: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    note: str = Field(default="", max_length=200)
    uploaded_at: datetime = Field(default_factory=now_ist)


# ====================================================================== goals history, family goals

class GoalDeposit(SQLModel, table=True):
    """Money put towards a personal goal, so the goal has a history."""

    id: Optional[int] = Field(default=None, primary_key=True)
    goal_id: int = Field(foreign_key="goal.id", index=True)
    amount_paise: int  # negative for money taken back out
    deposited_on: date
    note: str = Field(default="", max_length=200)


class FamilyGoal(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    family_id: int = Field(foreign_key="family.id", index=True)
    name: str = Field(max_length=60)
    target_paise: int
    start_date: date
    target_date: date
    created_by: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=now_ist)


class FamilyGoalContribution(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    goal_id: int = Field(foreign_key="familygoal.id", index=True)
    user_id: int = Field(foreign_key="user.id")
    amount_paise: int
    contributed_on: date
    note: str = Field(default="", max_length=200)


# ====================================================================== shared spends

class SpendSplit(SQLModel, table=True):
    """One family member's part of a Family spend someone else paid for.

    The payer is the spend's owner. Each row is what user_id owes them.
    Settling records the money moving: a spend for the person paying back,
    an income (reimbursement) for the payer.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    spend_id: int = Field(foreign_key="spend.id", index=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    share_paise: int
    settled: bool = False
    settled_on: Optional[date] = None


# ====================================================================== assistant

class ChatMessage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    role: str = Field(max_length=10)  # user, assistant
    text: str = Field(max_length=4000)
    created_at: datetime = Field(default_factory=now_ist)
