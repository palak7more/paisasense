"""Database tables."""

from datetime import date, datetime
from typing import Optional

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
    source: str = Field(default="manual", max_length=20)  # "manual" or "sms"
    created_at: datetime = Field(default_factory=now_ist)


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
    """A user belongs to at most one family (user_id is unique)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    family_id: int = Field(foreign_key="family.id", index=True)
    user_id: int = Field(foreign_key="user.id", unique=True)
    joined_at: datetime = Field(default_factory=now_ist)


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
