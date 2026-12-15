"""Monthly limits for each category."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.csrf import verify_csrf
from app.database import get_session
from app.models import Budget, User
from app.routes.categories import user_categories
from app.services.money import paise_to_input, parse_rupees
from app.templating import render

router = APIRouter()


def user_budgets(session: Session, user: User) -> dict[int, Budget]:
    """{category id: Budget} for this user."""
    budgets = session.exec(select(Budget).where(Budget.user_id == user.id)).all()
    return {b.category_id: b for b in budgets}


@router.get("/budgets")
def budgets_page(request: Request, user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    budgets = user_budgets(session, user)
    values = {cid: paise_to_input(b.limit_paise) for cid, b in budgets.items()}
    return render(request, "budgets.html", user=user,
                  categories=user_categories(session, user), values=values)


@router.post("/budgets", dependencies=[Depends(verify_csrf)])
async def save_budgets(request: Request, user: User = Depends(current_user),
                       session: Session = Depends(get_session)):
    form = await request.form()
    categories = user_categories(session, user)
    budgets = user_budgets(session, user)

    # Only this user's own categories are read from the form. Any other
    # field (for example a made-up "limit_999") is simply ignored.
    values, errors, new_limits = {}, [], {}
    for category in categories:
        typed = str(form.get(f"limit_{category.id}", "")).strip()
        values[category.id] = typed
        if typed == "":
            new_limits[category.id] = None  # blank means "no limit"
            continue
        try:
            new_limits[category.id] = parse_rupees(typed)
        except ValueError as e:
            errors.append(f"{category.name}: {e}")

    if errors:
        return render(request, "budgets.html", status_code=400, user=user,
                      categories=categories, values=values, errors=errors)

    for category_id, limit in new_limits.items():
        existing = budgets.get(category_id)
        if limit is None and existing:
            session.delete(existing)
        elif limit is not None and existing:
            existing.limit_paise = limit
            session.add(existing)
        elif limit is not None:
            session.add(Budget(user_id=user.id, category_id=category_id, limit_paise=limit))
    session.commit()
    return RedirectResponse("/", status_code=303)
