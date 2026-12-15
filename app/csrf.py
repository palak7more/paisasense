"""CSRF protection for HTML forms.

How it works: each session gets a random secret token. Every form we render
includes it as a hidden field. When a form is posted, we check the posted token
matches the one in the session. Another website cannot read our pages, so it
cannot know the token and cannot forge a form post on the user's behalf.
"""

import secrets

from fastapi import Form, HTTPException, Request

SESSION_KEY = "csrf_token"


def get_csrf_token(request: Request) -> str:
    """Return this session's token, creating one if needed."""
    token = request.session.get(SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        request.session[SESSION_KEY] = token
    return token


def verify_csrf(request: Request, csrf_token: str = Form("")) -> None:
    """FastAPI dependency for every form POST. Stops the request if the token is wrong."""
    expected = request.session.get(SESSION_KEY)
    # compare_digest takes the same time whether the strings match or not,
    # so an attacker cannot guess the token one character at a time.
    if not expected or not secrets.compare_digest(csrf_token, expected):
        raise HTTPException(status_code=403, detail="Form expired. Go back, reload the page and try again.")
