from datetime import date, timedelta

import pytest
from sqlmodel import select

from app.clock import today_ist
from app.models import Goal
from app.services.goals import ACTIVE, DUE_TODAY, OVERDUE, REACHED, goal_plan
from app.services.money import parse_rupees_or_zero
from tests.conftest import csrf_from, sign_up

R = 100  # paise in a rupee


# ---------------------------------------------------------------- the required example

def test_required_example_30000_from_15_dec_2026_to_1_jul_2027():
    plan = goal_plan(30000 * R, 0, target_date=date(2027, 7, 1), today=date(2026, 12, 15))
    assert plan.days_left == 198
    assert plan.per_day_paise == 152 * R     # 30000 / 198 = 151.52, rounded up to ₹152
    assert plan.state == ACTIVE


# ---------------------------------------------------------------- other cases

def test_missed_days_raise_the_daily_amount():
    # Same goal, still nothing saved, but a month later: the daily amount goes up.
    later = goal_plan(30000 * R, 0, date(2027, 7, 1), today=date(2027, 1, 15))
    assert later.days_left == 167
    assert later.per_day_paise == 180 * R    # 30000 / 167 = 179.64 -> ₹180


def test_saving_some_lowers_the_daily_amount():
    plan = goal_plan(30000 * R, 10000 * R, date(2027, 7, 1), date(2026, 12, 15))
    assert plan.remaining_paise == 20000 * R
    assert plan.per_day_paise == 102 * R     # 20000 / 198 = 101.01 -> ₹102
    assert plan.percent == 33


def test_whole_rupee_amount_is_not_rounded_up_further():
    plan = goal_plan(1000 * R, 0, date(2027, 1, 10), date(2026, 12, 31))  # 10 days
    assert plan.per_day_paise == 100 * R


def test_per_month_amount():
    plan = goal_plan(30000 * R, 0, date(2027, 7, 1), date(2026, 12, 15))
    assert plan.per_month_paise == 4546 * R  # 30000 x 30 / 198 = 4545.45 -> ₹4,546


def test_per_month_never_more_than_what_is_left():
    plan = goal_plan(1000 * R, 0, date(2026, 12, 25), date(2026, 12, 15))  # 10 days left
    assert plan.per_month_paise == 1000 * R


def test_goal_already_reached():
    plan = goal_plan(5000 * R, 6000 * R, date(2027, 7, 1), date(2026, 12, 15))
    assert plan.state == REACHED
    assert plan.remaining_paise == 0 and plan.per_day_paise is None and plan.percent == 100


def test_goal_whose_date_has_passed():
    plan = goal_plan(5000 * R, 1000 * R, date(2026, 12, 1), date(2026, 12, 15))
    assert plan.state == OVERDUE
    assert plan.remaining_paise == 4000 * R
    assert plan.per_day_paise is None


def test_target_date_is_today_does_not_divide_by_zero():
    plan = goal_plan(5000 * R, 1000 * R, date(2026, 12, 15), date(2026, 12, 15))
    assert plan.state == DUE_TODAY
    assert plan.per_day_paise == 4000 * R


def test_behind_compared_with_steady_saving():
    # 100-day goal of ₹10,000, 50 days in: a steady saver would have ₹5,000.
    start, target, today = date(2027, 1, 1), date(2027, 4, 11), date(2027, 2, 20)
    assert goal_plan(10000 * R, 3000 * R, target, today, start).behind is True
    assert goal_plan(10000 * R, 6000 * R, target, today, start).behind is False


@pytest.mark.parametrize("typed, paise", [("", 0), ("0", 0), ("0.00", 0), ("150.50", 15050)])
def test_saved_so_far_can_be_zero(typed, paise):
    assert parse_rupees_or_zero(typed) == paise


# ---------------------------------------------------------------- pages

def add_goal(client, name="New phone", target="30000", saved="", target_date=None):
    token = csrf_from(client.get("/goals").text)
    target_date = target_date or (today_ist() + timedelta(days=100))
    return client.post("/goals", data={"name": name, "target": target, "saved": saved,
                                       "target_date": target_date.isoformat(), "csrf_token": token},
                       follow_redirects=False)


def test_add_goal_and_see_daily_amount(client, session):
    sign_up(client)
    assert add_goal(client).status_code == 303
    goal = session.exec(select(Goal)).one()
    assert (goal.target_paise, goal.saved_paise, goal.start_date) == (30000 * R, 0, today_ist())

    page = client.get("/goals").text
    assert "New phone" in page
    assert "₹300 a day" in page   # 30000 / 100 days


def test_goal_date_must_be_in_the_future(client, session):
    sign_up(client)
    response = add_goal(client, target_date=today_ist())
    assert response.status_code == 400
    assert "must be after today" in response.text
    assert session.exec(select(Goal)).first() is None


def test_edit_and_delete_goal(client, session):
    sign_up(client)
    add_goal(client)
    goal_id = session.exec(select(Goal)).one().id
    page = client.get(f"/goals/{goal_id}/edit")
    client.post(f"/goals/{goal_id}/edit", data={
        "name": "Phone", "target": "30000", "saved": "5000",
        "target_date": (today_ist() + timedelta(days=100)).isoformat(), "csrf_token": csrf_from(page.text),
    })
    session.expire_all()
    assert session.exec(select(Goal)).one().saved_paise == 5000 * R

    token = csrf_from(client.get("/goals").text)
    client.post(f"/goals/{goal_id}/delete", data={"csrf_token": token})
    assert session.exec(select(Goal)).first() is None


def test_other_user_cannot_see_or_change_my_goal(client, other_client, session):
    sign_up(client)
    add_goal(client, name="Secret trip")
    goal_id = session.exec(select(Goal)).one().id

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    token = csrf_from(other_client.get("/goals").text)
    assert "Secret trip" not in other_client.get("/goals").text
    assert other_client.get(f"/goals/{goal_id}/edit").status_code == 404
    assert other_client.post(f"/goals/{goal_id}/delete", data={"csrf_token": token}).status_code == 404
    assert session.exec(select(Goal)).one().name == "Secret trip"
