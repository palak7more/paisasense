"""Savings goals: add, edit, delete, and see how much to save each day."""

from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.models import Goal, User
from app.services.goals import goal_plan
from app.services.money import paise_to_input, parse_rupees, parse_rupees_or_zero
from app.templating import render

router = APIRouter()


def own_goal(session: Session, user: User, goal_id: int) -> Goal:
    goal = session.get(Goal, goal_id)
    if goal is None or goal.user_id != user.id:
        raise HTTPException(status_code=404, detail="Goal not found.")
    return goal


def user_goals_with_plans(session: Session, user: User, today: date) -> list[tuple[Goal, object]]:
    goals = session.exec(select(Goal).where(Goal.user_id == user.id).order_by(Goal.target_date)).all()
    return [(g, goal_plan(g.target_paise, g.saved_paise, g.target_date, today, g.start_date)) for g in goals]


def check_goal_form(form: dict, today: date, old_target_date: date | None = None):
    errors, clean = [], {}

    name = form["name"].strip()
    if not name:
        errors.append("Please give the goal a name.")
    elif len(name) > 60:
        errors.append("Keep the name under 60 characters.")
    clean["name"] = name

    try:
        clean["target_paise"] = parse_rupees(form["target"])
    except ValueError as e:
        errors.append(f"Target: {e}")

    try:
        clean["saved_paise"] = parse_rupees_or_zero(form["saved"])
    except ValueError as e:
        errors.append(f"Saved so far: {e}")

    try:
        target_date = date.fromisoformat(form["target_date"])
        # A new date must be in the future. An old, unchanged date may have passed.
        if target_date != old_target_date and target_date <= today:
            errors.append("The target date must be after today.")
        clean["target_date"] = target_date
    except ValueError:
        errors.append("Please enter a valid target date.")

    return clean, errors


def goals_page(request, user, session, form=None, errors=None):
    today = today_ist()
    form = form or {"name": "", "target": "", "saved": "", "target_date": ""}
    return render(request, "goals.html", status_code=400 if errors else 200, user=user,
                  goals=user_goals_with_plans(session, user, today), form=form, errors=errors)


@router.get("/goals")
def list_goals(request: Request, user: User = Depends(current_user),
               session: Session = Depends(get_session)):
    return goals_page(request, user, session)


@router.post("/goals", dependencies=[Depends(verify_csrf)])
def add_goal(request: Request, name: str = Form(""), target: str = Form(""), saved: str = Form(""),
             target_date: str = Form(""), user: User = Depends(current_user),
             session: Session = Depends(get_session)):
    form = {"name": name, "target": target, "saved": saved, "target_date": target_date}
    today = today_ist()
    clean, errors = check_goal_form(form, today)
    if errors:
        return goals_page(request, user, session, form, errors)
    session.add(Goal(user_id=user.id, start_date=today, **clean))
    session.commit()
    return RedirectResponse("/goals", status_code=303)


@router.get("/goals/{goal_id}/edit")
def edit_goal_page(goal_id: int, request: Request, user: User = Depends(current_user),
                   session: Session = Depends(get_session)):
    goal = own_goal(session, user, goal_id)
    form = {"name": goal.name, "target": paise_to_input(goal.target_paise),
            "saved": paise_to_input(goal.saved_paise), "target_date": goal.target_date.isoformat()}
    return render(request, "goal_form.html", user=user, goal=goal, form=form)


@router.post("/goals/{goal_id}/edit", dependencies=[Depends(verify_csrf)])
def edit_goal(goal_id: int, request: Request, name: str = Form(""), target: str = Form(""),
              saved: str = Form(""), target_date: str = Form(""),
              user: User = Depends(current_user), session: Session = Depends(get_session)):
    goal = own_goal(session, user, goal_id)
    form = {"name": name, "target": target, "saved": saved, "target_date": target_date}
    clean, errors = check_goal_form(form, today_ist(), old_target_date=goal.target_date)
    if errors:
        return render(request, "goal_form.html", status_code=400, user=user, goal=goal,
                      form=form, errors=errors)
    for key, value in clean.items():
        setattr(goal, key, value)
    session.add(goal)
    session.commit()
    return RedirectResponse("/goals", status_code=303)


@router.post("/goals/{goal_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_goal(goal_id: int, user: User = Depends(current_user),
                session: Session = Depends(get_session)):
    session.delete(own_goal(session, user, goal_id))
    session.commit()
    return RedirectResponse("/goals", status_code=303)
