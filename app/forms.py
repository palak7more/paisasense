"""Small checks shared by many forms. Each returns (value, error message or None)."""

from datetime import date

from sqlmodel import Session

from app.clock import today_ist
from app.models import Account, User
from app.services.money import parse_rupees, parse_rupees_or_zero

EARLIEST_DATE = date(2000, 1, 1)
LATEST_FUTURE_YEARS = 30


def check_date(text: str, label: str = "date", allow_future: bool = False) -> tuple[date | None, str | None]:
    try:
        day = date.fromisoformat(text.strip())
    except ValueError:
        return None, f"Please enter a valid {label}."
    if day < EARLIEST_DATE:
        return None, f"Please check the {label}."
    if not allow_future and day > today_ist():
        return None, f"The {label} cannot be in the future."
    if day.year > today_ist().year + LATEST_FUTURE_YEARS:
        return None, f"Please check the {label}."
    return day, None


def check_amount(text: str, label: str = "Amount") -> tuple[int | None, str | None]:
    try:
        return parse_rupees(text), None
    except ValueError as e:
        return None, f"{label}: {e}"


def check_signed_amount(text: str, label: str) -> tuple[int | None, str | None]:
    """An amount that may be zero or negative, like a credit card's opening balance."""
    cleaned = text.strip()
    negative = cleaned.startswith("-")
    try:
        value = parse_rupees_or_zero(cleaned.lstrip("-"))
    except ValueError as e:
        return None, f"{label}: {e}"
    return -value if negative else value, None


def check_text(text: str, label: str, max_length: int, required: bool = True) -> tuple[str, str | None]:
    value = " ".join(text.split())
    if required and not value:
        return value, f"Please enter {label}."
    if len(value) > max_length:
        return value, f"Keep {label} under {max_length} characters."
    return value, None


def own_account(session: Session, user: User, text: str) -> tuple[int | None, str | None]:
    """An optional account choice. Empty = none. Anything not the user's own is refused."""
    if not text.strip():
        return None, None
    if not text.strip().isdigit():
        return None, "Please choose one of your accounts."
    account = session.get(Account, int(text))
    if account is None or account.user_id != user.id:
        return None, "Please choose one of your accounts."
    return account.id, None
