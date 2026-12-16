"""Family roles, family goals, splitting and settling up, household report; insights and goal history."""

from datetime import timedelta

from sqlmodel import select

from app.clock import today_ist
from app.models import (
    Bill, FamilyGoal, FamilyGoalContribution, FamilyMember, Goal, GoalDeposit, Income, Spend, SpendSplit,
)
from app.services import insights
from app.services.months import month_start, previous_month_start
from tests.conftest import csrf_from, sign_up
from tests.test_family import make_family, post
from tests.test_spends import category_id, user_by_email


def role_of(session, email):
    user = user_by_email(session, email)
    session.expire_all()
    return session.exec(select(FamilyMember).where(FamilyMember.user_id == user.id)).one().role


def set_role(admin, session, email, role):
    user = user_by_email(session, email)
    return post(admin, f"/family/members/{user.id}/role", {"role": role})


def add_bill(client, name="Rent", amount="1000"):
    return post(client, "/family/bills", {"name": name, "amount": amount,
                                          "due_date": (today_ist() + timedelta(days=5)).isoformat()})


# ---------------------------------------------------------------- roles

def test_creator_is_admin_and_joiner_is_member(client, other_client, session):
    make_family(client, other_client)
    assert role_of(session, "asha@example.com") == "admin"
    assert role_of(session, "ravi@example.com") == "member"


def test_viewer_can_look_but_not_add_or_pay(client, other_client, session):
    make_family(client, other_client)
    add_bill(client)
    set_role(client, session, "ravi@example.com", "viewer")
    page = other_client.get("/family").text
    assert "Rent" in page
    assert "Add a bill" not in page
    assert add_bill(other_client, name="Sneaky").status_code == 403
    bill = session.exec(select(Bill)).one()
    assert post(other_client, f"/family/bills/{bill.id}/paid").status_code == 403
    assert post(other_client, "/family/invite").status_code == 403


def test_contributor_can_pay_own_share_but_not_add_bills(client, other_client, session):
    make_family(client, other_client)
    add_bill(client)
    set_role(client, session, "ravi@example.com", "contributor")
    bill = session.exec(select(Bill)).one()
    assert post(other_client, f"/family/bills/{bill.id}/paid").status_code == 303
    assert add_bill(other_client, name="Sneaky").status_code == 403


def test_only_admin_changes_roles_and_last_admin_is_protected(client, other_client, session):
    make_family(client, other_client)
    asha = user_by_email(session, "asha@example.com")
    assert post(other_client, f"/family/members/{asha.id}/role", {"role": "viewer"}).status_code == 403
    assert post(client, f"/family/members/{asha.id}/role", {"role": "viewer"}).status_code == 400
    assert role_of(session, "asha@example.com") == "admin"


def test_admin_can_remove_a_member_and_delete_any_bill(client, other_client, session):
    make_family(client, other_client)
    add_bill(other_client, name="Ravi bill")
    bill = session.exec(select(Bill)).one()
    assert post(client, f"/family/bills/{bill.id}/delete").status_code == 303
    ravi = user_by_email(session, "ravi@example.com")
    post(client, f"/family/members/{ravi.id}/remove")
    assert "Join a family" in other_client.get("/family").text


def test_when_the_admin_leaves_someone_else_becomes_admin(client, other_client, session):
    make_family(client, other_client)
    post(client, "/family/leave")
    assert role_of(session, "ravi@example.com") == "admin"


def test_new_bill_notifies_other_members(client, other_client, session):
    make_family(client, other_client)
    add_bill(client, name="Electricity", amount="900")
    data = other_client.get("/api/me/notifications").json()
    assert any("New family bill: Electricity" == i["title"] for i in data["items"])


# ---------------------------------------------------------------- family goals

def test_family_goal_contributions_by_member(client, other_client, session):
    make_family(client, other_client)
    target_date = (today_ist() + timedelta(days=100)).isoformat()
    assert post(client, "/family/goals", {"name": "Goa trip", "target": "20000", "target_date": target_date},
                "/family/goals").status_code == 303
    goal = session.exec(select(FamilyGoal)).one()
    post(client, f"/family/goals/{goal.id}/contribute", {"amount": "3000", "note": ""}, "/family/goals")
    post(other_client, f"/family/goals/{goal.id}/contribute", {"amount": "1500.50", "note": "Diwali"}, "/family/goals")
    assert sum(c.amount_paise for c in session.exec(select(FamilyGoalContribution)).all()) == 4_500_50
    page = other_client.get("/family/goals").text
    assert "₹4,500.50 saved together" in page and "Diwali" in page


def test_viewer_cannot_contribute_and_outsider_cannot_see_goals(client, other_client, session):
    make_family(client, other_client)
    post(client, "/family/goals", {"name": "Fridge", "target": "30000",
                                   "target_date": (today_ist() + timedelta(days=60)).isoformat()}, "/family/goals")
    goal = session.exec(select(FamilyGoal)).one()
    set_role(client, session, "ravi@example.com", "viewer")
    assert post(other_client, f"/family/goals/{goal.id}/contribute", {"amount": "10"}, "/family/goals").status_code == 403
    post(other_client, "/family/leave")
    assert other_client.get("/family/goals").status_code == 404


# ---------------------------------------------------------------- split and settle

def split_spend(client, session, amount="900", member_email="ravi@example.com"):
    member = user_by_email(session, member_email)
    token = csrf_from(client.get("/spends/new").text)
    return client.post("/spends/new", data={
        "amount": amount, "payee": "BigBasket", "category_id": category_id(session, "Grocery"),
        "spent_on": today_ist().isoformat(), "note": "", "kind": "family", "split_with": str(member.id),
        "csrf_token": token}, follow_redirects=False)


def test_split_and_settle_records_both_sides_once(client, other_client, session):
    make_family(client, other_client)
    assert split_spend(client, session, amount="901").status_code == 303
    split = session.exec(select(SpendSplit)).one()
    assert split.share_paise == 450_50          # ₹901 between 2: payer keeps ₹450.50, Ravi owes ₹450.50
    assert "You owe ₹450.50" in other_client.get("/family").text

    post(other_client, f"/family/settle/{split.id}", {}, "/family/settle")
    post(other_client, f"/family/settle/{split.id}", {}, "/family/settle")   # a second tap does nothing
    session.expire_all()
    ravi, asha = user_by_email(session, "ravi@example.com"), user_by_email(session, "asha@example.com")
    payback = session.exec(select(Spend).where(Spend.user_id == ravi.id)).all()
    received = session.exec(select(Income).where(Income.user_id == asha.id)).all()
    assert [s.amount_paise for s in payback] == [450_50] and payback[0].source == "settlement"
    assert [i.amount_paise for i in received] == [450_50] and received[0].source == "reimbursement"
    assert session.exec(select(SpendSplit)).one().settled is True


def test_outsider_cannot_settle_and_split_needs_family_members(client, other_client, session):
    make_family(client, other_client)
    split_spend(client, session)
    split = session.exec(select(SpendSplit)).one()
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app, base_url="https://testserver") as third:
        sign_up(third, name="Meena", email="meena@example.com")
        assert post(third, f"/family/settle/{split.id}", {}, "/").status_code == 404
        meena = user_by_email(session, "meena@example.com")
    response = split_spend(client, session, member_email="meena@example.com")
    assert response.status_code == 400 and "only split with members" in response.text


def test_settled_split_amount_cannot_change(client, other_client, session):
    make_family(client, other_client)
    split_spend(client, session)
    split = session.exec(select(SpendSplit)).one()
    post(other_client, f"/family/settle/{split.id}", {}, "/family/settle")
    spend = session.exec(select(Spend).where(Spend.payee == "BigBasket")).one()
    token = csrf_from(client.get(f"/spends/{spend.id}/edit").text)
    response = client.post(f"/spends/{spend.id}/edit", data={
        "amount": "1200", "payee": "BigBasket", "category_id": category_id(session, "Grocery"),
        "spent_on": today_ist().isoformat(), "kind": "family", "note": "",
        "split_with": str(user_by_email(session, "ravi@example.com").id), "csrf_token": token})
    assert response.status_code == 400 and "already paid you back" in response.text


def test_household_report(client, other_client, session):
    make_family(client, other_client)
    split_spend(client, session, amount="600")
    add_bill(client, name="Water", amount="300")
    page = other_client.get("/family/report").text
    assert "₹600" in page and "Grocery" in page and "Water" in page and "Asha" in page


# ---------------------------------------------------------------- insights and goal history

def test_insights_pages_render_and_forecast_is_labelled(client, session):
    sign_up(client)
    from tests.test_spends import add_spend
    add_spend(client, session, amount="300")
    page = client.get("/insights").text
    assert "Estimate" in page and "Financial health" in page
    assert client.get("/daily").status_code == 200
    assert "Swiggy" in client.get("/recipients").text


def test_recurring_payment_is_spotted(client, session):
    sign_up(client)
    user = user_by_email(session)
    client.get("/spends/new")   # creates categories
    month = month_start(today_ist())
    for _ in range(3):
        month = previous_month_start(month)
        session.add(Spend(user_id=user.id, amount_paise=649_00, payee="StreamFlix", spent_on=month.replace(day=3)))
    session.commit()
    found = insights.recurring_candidates(session, user, today_ist())
    assert [c.payee for c in found] == ["StreamFlix"]
    assert found[0].months == 3


def test_goal_deposits_keep_history_and_withdraw_is_capped(client, session):
    sign_up(client)
    post(client, "/goals", {"name": "Phone", "target": "10000", "saved": "",
                            "target_date": (today_ist() + timedelta(days=50)).isoformat()}, "/goals")
    goal = session.exec(select(Goal)).one()
    post(client, f"/goals/{goal.id}/deposit", {"amount": "1500", "action": "add"}, "/goals")
    too_much = post(client, f"/goals/{goal.id}/deposit", {"amount": "2000", "action": "withdraw"}, "/goals")
    assert too_much.status_code == 400
    post(client, f"/goals/{goal.id}/deposit", {"amount": "500", "action": "withdraw"}, "/goals")
    session.refresh(goal)
    assert goal.saved_paise == 1_000_00
    assert [d.amount_paise for d in session.exec(select(GoalDeposit).order_by(GoalDeposit.id)).all()] == [1_500_00, -500_00]
    assert "History" in client.get(f"/goals/{goal.id}/edit").text
    post(client, f"/goals/{goal.id}/delete", {}, f"/goals/{goal.id}/edit")
    assert session.exec(select(GoalDeposit)).first() is None
