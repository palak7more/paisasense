"""Sign up, log in, log out, and finding out who is logged in."""

import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.clock import now_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.models import User, UserSession
from app.rate_limit import login_email_limiter, login_ip_limiter
from app.templating import render

router = APIRouter()

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 200

# ---------------------------------------------------------------- passwords

_hasher = PasswordHasher()  # Argon2, the current recommended password hash


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


# Used when the email is unknown, so a wrong email takes as long as a wrong
# password. Otherwise an attacker could time responses to find real emails.
_DUMMY_HASH = hash_password("not-a-real-password")


# ---------------------------------------------------------------- input checks

def normalise_email(email: str) -> str:
    return email.strip().lower()


def signup_errors(name: str, email: str, password: str) -> list[str]:
    """Return a list of problems with the sign-up form (empty list = all good)."""
    errors = []
    if not name.strip():
        errors.append("Please enter your name.")
    elif len(name.strip()) > 100:
        errors.append("Name is too long.")
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > 254:
        errors.append("Please enter a valid email address.")
    if len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    elif len(password) > MAX_PASSWORD_LENGTH:
        errors.append("Password is too long.")
    return errors


# ---------------------------------------------------------------- sessions

# How it works: at login we make a random session id, save its hash in the
# UserSession table, and put the id in the (signed) cookie. Every request looks
# the id up in the table. Logging out deletes the row, so even a copy of the
# cookie taken earlier is useless from then on.

SESSION_DAYS = 7  # log in again after a week


class LoginRequired(Exception):
    """Raised when a page needs a logged-in user. main.py turns it into a redirect."""


def hash_token(token: str) -> str:
    # A fast hash is fine for tokens (unlike passwords): they are 32 random bytes,
    # far too many possibilities to guess, so there is nothing to slow down.
    return hashlib.sha256(token.encode()).hexdigest()


def find_session(request: Request, session: Session) -> UserSession | None:
    """The database row for this browser's session, if it exists and has not expired."""
    session_id = request.session.get("sid")
    if not session_id:
        return None
    row = session.exec(select(UserSession).where(UserSession.token_hash == hash_token(session_id))).first()
    if row is None or row.expires_at <= now_ist():
        return None
    return row


def log_in(request: Request, session: Session, user: User) -> None:
    # Tidy up this user's old, expired sessions.
    for old in session.exec(select(UserSession).where(
            UserSession.user_id == user.id, UserSession.expires_at <= now_ist())).all():
        session.delete(old)

    session_id = secrets.token_urlsafe(32)
    session.add(UserSession(user_id=user.id, token_hash=hash_token(session_id),
                            expires_at=now_ist() + timedelta(days=SESSION_DAYS)))
    session.commit()

    # Start a fresh cookie on login, so anything planted in it before login is useless.
    request.session.clear()
    request.session["sid"] = session_id


def current_user(request: Request, session: Session = Depends(get_session)) -> User:
    """FastAPI dependency: the logged-in user, or a redirect to the login page."""
    row = find_session(request, session)
    user = session.get(User, row.user_id) if row else None
    if user is None:
        raise LoginRequired()
    return user


# ---------------------------------------------------------------- pages

@router.get("/signup")
def signup_page(request: Request):
    return render(request, "signup.html")


@router.post("/signup", dependencies=[Depends(verify_csrf)])
def signup(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    session: Session = Depends(get_session),
):
    email = normalise_email(email)
    errors = signup_errors(name, email, password)
    if not errors and session.exec(select(User).where(User.email == email)).first():
        errors.append("An account with this email already exists. Try logging in.")
    if errors:
        return render(request, "signup.html", status_code=400, errors=errors, name=name, email=email)

    user = User(name=name.strip(), email=email, password_hash=hash_password(password))
    session.add(user)
    session.commit()
    session.refresh(user)

    log_in(request, session, user)
    return RedirectResponse("/", status_code=303)


@router.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@router.post("/login", dependencies=[Depends(verify_csrf)])
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    session: Session = Depends(get_session),
):
    email = normalise_email(email)

    # Check the limits before looking at the password, so blocked tries learn nothing.
    ip = request.client.host if request.client else "unknown"
    if not login_ip_limiter.allow(ip) or not login_email_limiter.allow(email):
        return render(request, "login.html", status_code=429, email=email,
                      errors=["Too many tries. Wait a minute and try again."])

    user = session.exec(select(User).where(User.email == email)).first()

    if user is None:
        verify_password(_DUMMY_HASH, password)  # same delay as a real check
        ok = False
    else:
        ok = verify_password(user.password_hash, password)

    if not ok:
        # Same message either way, so nobody can find out which emails have accounts.
        return render(request, "login.html", status_code=400,
                      errors=["Email or password is wrong."], email=email)

    log_in(request, session, user)
    return RedirectResponse("/", status_code=303)


@router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request, session: Session = Depends(get_session)):
    # Delete the session from the database: from now on this session id is
    # worthless, even in a copy of the cookie someone took earlier.
    row = find_session(request, session)
    if row:
        session.delete(row)
        session.commit()
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
