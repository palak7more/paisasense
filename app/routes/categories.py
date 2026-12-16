"""The user's categories: the starting list plus their own."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.csrf import verify_csrf
from app.database import get_session
from app.models import Category, PayeeChoice, User
from app.services.sms_parser import payee_key
from app.templating import render

router = APIRouter()

STARTING_CATEGORIES = ["Food", "Grocery", "Fare", "Shopping", "Bills", "Health", "Recharge",
                       "Education", "Entertainment", "Household", "Other"]
MAX_NAME_LENGTH = 40


def user_categories(session: Session, user: User) -> list[Category]:
    """This user's categories. The first time, give them the starting list."""
    categories = session.exec(
        select(Category).where(Category.user_id == user.id).order_by(Category.id)
    ).all()
    if not categories:
        categories = [Category(user_id=user.id, name=name) for name in STARTING_CATEGORIES]
        session.add_all(categories)
        session.commit()
        for c in categories:
            session.refresh(c)
    return list(categories)


def own_category(session: Session, user: User, category_id: int) -> Category | None:
    """The category, but only if it belongs to this user."""
    category = session.get(Category, category_id)
    if category is None or category.user_id != user.id:
        return None
    return category


def category_by_name(session: Session, user: User, name: str) -> Category | None:
    """The user's category with this name (any case), or None."""
    for category in user_categories(session, user):
        if category.name.lower() == name.strip().lower():
            return category
    return None


def remember_choice(session: Session, user: User, payee: str, category_id: int) -> None:
    """Remember that this user puts this payee in this category (saved on the next commit)."""
    key = payee_key(payee)
    choice = session.exec(
        select(PayeeChoice).where(PayeeChoice.user_id == user.id, PayeeChoice.payee_key == key)
    ).first()
    if choice is None:
        choice = PayeeChoice(user_id=user.id, payee_key=key, category_id=category_id)
    choice.category_id = category_id
    session.add(choice)


def remembered_category(session: Session, user: User, payee: str) -> dict[str, str]:
    """{payee key: category name} for this payee, if the user chose one before."""
    key = payee_key(payee)
    choice = session.exec(
        select(PayeeChoice).where(PayeeChoice.user_id == user.id, PayeeChoice.payee_key == key)
    ).first()
    category = own_category(session, user, choice.category_id) if choice else None
    return {key: category.name} if category else {}


def category_name_error(name: str, existing: list[Category]) -> str | None:
    if not name:
        return "Please enter a name."
    if len(name) > MAX_NAME_LENGTH:
        return f"Keep the name under {MAX_NAME_LENGTH} characters."
    if any(c.name.lower() == name.lower() for c in existing):
        return f"You already have a category called {name}."
    return None


@router.get("/categories")
def categories_page(request: Request, user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    return render(request, "categories.html", user=user, categories=user_categories(session, user))


@router.post("/categories", dependencies=[Depends(verify_csrf)])
def add_category(request: Request, name: str = Form(""), user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    name = name.strip()
    categories = user_categories(session, user)
    error = category_name_error(name, categories)
    if error:
        return render(request, "categories.html", status_code=400, user=user,
                      categories=categories, errors=[error], name=name)

    session.add(Category(user_id=user.id, name=name))
    session.commit()
    return RedirectResponse("/categories", status_code=303)
