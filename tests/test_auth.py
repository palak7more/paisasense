import pytest
from sqlmodel import select

from app.auth import hash_password, signup_errors, verify_password
from app.models import User
from tests.conftest import TEST_DATABASE_URL, csrf_from, log_in, log_out, sign_up


# ---------------------------------------------------------------- plain functions

def test_password_is_hashed_not_stored_plain():
    h = hash_password("my-secret-pass")
    assert h != "my-secret-pass"
    assert h.startswith("$argon2")
    assert verify_password(h, "my-secret-pass")
    assert not verify_password(h, "wrong-pass")


def test_same_password_gives_different_hashes():
    # A random salt is added each time, so two users with the same password look different.
    assert hash_password("same-pass-123") != hash_password("same-pass-123")


def test_signup_errors():
    assert signup_errors("Asha", "asha@example.com", "longenough") == []
    assert signup_errors("", "asha@example.com", "longenough") == ["Please enter your name."]
    assert signup_errors("Asha", "not-an-email", "longenough") == ["Please enter a valid email address."]
    assert signup_errors("Asha", "asha@example.com", "short") == [
        "Password must be at least 8 characters."
    ]


# ---------------------------------------------------------------- sign up

def test_signup_logs_you_in(client, session):
    response = sign_up(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/"

    page = client.get("/")
    assert page.status_code == 200
    assert "Hi Asha!" in page.text

    user = session.exec(select(User)).one()
    assert user.email == "asha@example.com"
    assert user.password_hash != "correct-horse-1"


def test_signup_email_is_case_insensitive(client):
    sign_up(client, email="Asha@Example.com")
    log_out(client)
    response = sign_up(client, email="asha@example.com")
    assert response.status_code == 400
    assert "already exists" in response.text


def test_signup_rejects_short_password(client, session):
    response = sign_up(client, password="short")
    assert response.status_code == 400
    assert "at least 8 characters" in response.text
    assert session.exec(select(User)).first() is None


# ---------------------------------------------------------------- log in / log out

def test_login_with_correct_password(client):
    sign_up(client)
    log_out(client)
    response = log_in(client)
    assert response.status_code == 303
    assert "Hi Asha!" in client.get("/").text


def test_login_with_wrong_password(client):
    sign_up(client)
    log_out(client)
    response = log_in(client, password="wrong-password")
    assert response.status_code == 400
    assert "Email or password is wrong." in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_unknown_email_gives_same_message(client):
    response = log_in(client, email="nobody@example.com")
    assert response.status_code == 400
    assert "Email or password is wrong." in response.text


def test_logout_ends_the_session(client):
    sign_up(client)
    response = log_out(client)
    assert response.status_code == 303
    after = client.get("/", follow_redirects=False)
    assert after.status_code == 303
    assert after.headers["location"] == "/login"


def test_dashboard_needs_login(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


# ---------------------------------------------------------------- security rules

def test_forms_without_csrf_token_are_rejected(client, session):
    client.get("/signup")  # start a session
    response = client.post(
        "/signup",
        data={"name": "Asha", "email": "asha@example.com", "password": "correct-horse-1"},
    )
    assert response.status_code == 403
    assert session.exec(select(User)).first() is None


def test_forms_with_wrong_csrf_token_are_rejected(client):
    sign_up(client)
    response = client.post("/logout", data={"csrf_token": "guessed"}, follow_redirects=False)
    assert response.status_code == 403
    assert client.get("/").status_code == 200  # still logged in


def test_session_cookie_is_secure_and_http_only(client):
    response = sign_up(client)
    cookie = response.headers["set-cookie"].lower()
    assert "paisasense_session=" in cookie
    assert "httponly" in cookie
    assert "secure" in cookie
    assert "samesite=lax" in cookie


def test_login_starts_a_fresh_session(client):
    # The CSRF token from before login must not survive login (no session fixation).
    before = csrf_from(client.get("/login").text)
    sign_up(client)
    after = csrf_from(client.get("/").text)
    assert before != after


# ---------------------------------------------------------------- login rate limiting

def test_too_many_login_tries_for_one_email_are_blocked(client):
    sign_up(client)
    log_out(client)
    for _ in range(5):
        assert log_in(client, password="wrong-password").status_code == 400
    blocked = log_in(client)  # even the right password is refused while blocked
    assert blocked.status_code == 429
    assert "Too many tries" in blocked.text
    assert client.get("/", follow_redirects=False).status_code == 303  # not logged in


def test_email_limit_is_per_email(client):
    for _ in range(5):
        log_in(client, email="someone@example.com", password="wrong-password")
    sign_up(client)
    log_out(client)
    assert log_in(client).status_code == 303  # a different email still works


def test_too_many_login_tries_from_one_ip_are_blocked(client):
    codes = [log_in(client, email=f"guess{n}@example.com").status_code for n in range(21)]
    assert codes[:20] == [400] * 20
    assert codes[20] == 429


# ---------------------------------------------------------------- server-side sessions

def test_login_saves_only_a_hash_of_the_session_id(client, session):
    from app.models import UserSession
    sign_up(client)
    row = session.exec(select(UserSession)).one()
    assert len(row.token_hash) == 64
    assert row.token_hash not in client.cookies.get("paisasense_session", "")


def test_a_copied_cookie_stops_working_after_logout(client, other_client, session):
    from app.models import UserSession
    sign_up(client)
    stolen = client.cookies.get("paisasense_session")

    # The thief's browser works with the copied cookie, until the user logs out.
    other_client.cookies.set("paisasense_session", stolen)
    assert "Hi Asha!" in other_client.get("/").text

    log_out(client)
    assert session.exec(select(UserSession)).first() is None
    after = other_client.get("/", follow_redirects=False)
    assert after.status_code == 303 and after.headers["location"] == "/login"


def test_logging_out_one_browser_keeps_the_other_logged_in(client, other_client):
    sign_up(client)
    log_in(other_client)            # the same person on a second device
    log_out(client)
    assert "Hi Asha!" in other_client.get("/").text


def test_expired_session_needs_login_again(client, session):
    from datetime import timedelta
    from app.clock import now_ist
    from app.models import UserSession
    sign_up(client)
    row = session.exec(select(UserSession)).one()
    row.expires_at = now_ist() - timedelta(minutes=1)
    session.add(row)
    session.commit()
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"


# PostgreSQL never lets a session point at a missing user, so this case can only be set up in SQLite.
@pytest.mark.skipif(TEST_DATABASE_URL != "", reason="impossible in PostgreSQL")
@pytest.mark.no_foreign_keys
def test_deleted_user_is_logged_out(client, session):
    # A session for a user that no longer exists must not log anyone in.
    from app.models import UserSession
    sign_up(client)
    row = session.exec(select(UserSession)).one()
    row.user_id = 999
    session.add(row)
    session.commit()
    assert client.get("/", follow_redirects=False).status_code == 303
