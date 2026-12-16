"""Starts the PaisaSense app.

Run it with:  uvicorn app.main:app --reload
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import auth
from app.auth import SESSION_DAYS, LoginRequired
from app.config import DEMO_MODE, ON_VERCEL, SECRET_KEY, SESSION_COOKIE_SECURE
from app.database import run_migrations
from app.routes import (
    assistant, bills, budgets, categories, dashboard, documents, family, goals, importer, insights, money, safety,
    settings, sms, spends,
)
from app.templating import render


def prepare_database() -> None:
    """Applies any new migrations, and in demo mode adds the demo accounts.

    Safe to run more than once: both steps do nothing if there is nothing to do.
    """
    run_migrations()
    if DEMO_MODE:
        from app import demo
        demo.main()  # does nothing if the demo accounts already exist


@asynccontextmanager
async def lifespan(app: FastAPI):
    prepare_database()  # runs once when the server starts
    yield


app = FastAPI(title="PaisaSense", lifespan=lifespan)

# Vercel finds this file by itself and runs `app` as a serverless function. It may
# not run the startup step above, so prepare the database as soon as the app loads.
if ON_VERCEL:
    prepare_database()

# The cookie carries a random session id (checked against the UserSession table
# in auth.py) and the CSRF token. It is signed, so the browser can carry it but
# cannot change it without the server noticing.
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="paisasense_session",
    max_age=SESSION_DAYS * 24 * 60 * 60,  # same lifetime as the server-side session
    same_site="lax",               # not sent on most cross-site requests
    https_only=SESSION_COOKIE_SECURE,  # "Secure" flag: HTTPS only
)                                  # The cookie is always HttpOnly: page JavaScript cannot read it.

app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(spends.router)
app.include_router(categories.router)
app.include_router(budgets.router)
app.include_router(goals.router)
app.include_router(sms.router)
app.include_router(family.router)
app.include_router(money.router)
app.include_router(settings.router)
app.include_router(insights.router)
app.include_router(assistant.router)
app.include_router(bills.router)
app.include_router(safety.router)
app.include_router(documents.router)
app.include_router(importer.router)


@app.exception_handler(LoginRequired)
def redirect_to_login(request: Request, exc: LoginRequired):
    return RedirectResponse("/login", status_code=303)


# ---------------------------------------------------------------- friendly errors
# The API (/api/...) answers errors in JSON for the phone. People in a browser get a page.

ERROR_TITLES = {
    400: "Something was not right",
    403: "Not allowed",
    404: "Not found",
    405: "Not found",
    413: "Too big",
    429: "Slow down",
}


def is_api(request: Request) -> bool:
    return request.url.path.startswith("/api/")


def error_page(request: Request, status: int, message: str):
    return render(request, "error.html", status_code=status, user=None,
                  title=ERROR_TITLES.get(status, "Something went wrong"), message=message)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if is_api(request):
        return await http_exception_handler(request, exc)
    # Our own errors carry a friendly message. Starlette's built-in ones ("Not Found") get ours.
    if exc.detail in ("Not Found", "Method Not Allowed"):
        message = "We could not find that page."
    else:
        message = exc.detail
    return error_page(request, exc.status_code, message)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if is_api(request):
        return await request_validation_exception_handler(request, exc)
    return error_page(request, 400, "That address or form was not right. Go back and try again.")


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    # No details are shown to the user: they could reveal how the app works inside.
    if is_api(request):
        return JSONResponse({"detail": "Something went wrong."}, status_code=500)
    return error_page(request, 500, "Sorry, something went wrong on our side. Please try again.")
