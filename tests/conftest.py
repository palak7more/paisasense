"""Shared test setup: a fresh, empty database for every test."""

import os
import re

# These must be set before the app is imported, because app.config reads them on import.
os.environ["SECRET_KEY"] = "test-secret-key-only-for-tests"
os.environ["DATABASE_URL"] = "sqlite://"   # in memory, so tests never touch paisasense.db
os.environ["SESSION_COOKIE_SECURE"] = "true"
os.environ["DEMO_MODE"] = "false"

# Normally every test gets a fresh in-memory SQLite database. To run the same tests
# against PostgreSQL (GitHub Actions does this), set TEST_DATABASE_URL to an EMPTY
# test database: its tables are created and dropped around every test.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlalchemy import event
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (registers the tables)
from app.config import normalise_database_url
from app.database import get_session
from app.main import app
from app.rate_limit import assistant_limiter, join_limiter, login_email_limiter, login_ip_limiter, sms_limiter


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    sms_limiter.reset()
    assistant_limiter.reset()
    join_limiter.reset()
    login_email_limiter.reset()
    login_ip_limiter.reset()


def pytest_configure(config):
    config.addinivalue_line("markers", "no_foreign_keys: let SQLite skip foreign-key checks in this test")


@pytest.fixture
def session(request):
    if TEST_DATABASE_URL:
        engine = create_engine(normalise_database_url(TEST_DATABASE_URL))
        SQLModel.metadata.drop_all(engine)
    else:
        # StaticPool keeps one connection open, so the in-memory database lives for the whole test.
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        # PostgreSQL always checks foreign keys; make SQLite check them too, so tests behave the same.
        if not request.node.get_closest_marker("no_foreign_keys"):
            event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    SQLModel.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def client(session):
    app.dependency_overrides[get_session] = lambda: session
    # https so the browser-like client sends our Secure cookie, just as a real browser would.
    with TestClient(app, base_url="https://testserver") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def other_client(client):
    """A second browser, with its own cookies, for testing what another user can see."""
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def csrf_from(html: str) -> str:
    """Pull the hidden CSRF token out of a page, like a browser submitting the form would."""
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "page has no CSRF token"
    return match.group(1)


def sign_up(client, name="Asha", email="asha@example.com", password="correct-horse-1"):
    token = csrf_from(client.get("/signup").text)
    return client.post(
        "/signup",
        data={"name": name, "email": email, "password": password, "csrf_token": token},
        follow_redirects=False,
    )


def log_in(client, email="asha@example.com", password="correct-horse-1"):
    token = csrf_from(client.get("/login").text)
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": token},
        follow_redirects=False,
    )


def log_out(client):
    token = csrf_from(client.get("/").text)
    return client.post("/logout", data={"csrf_token": token}, follow_redirects=False)
