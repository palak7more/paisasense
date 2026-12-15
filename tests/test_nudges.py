from datetime import date, timedelta

from app.clock import today_ist
from app.services.budget import check_budgets
from app.services.goals import goal_plan
from app.services.nudges import (
    BillDue, Nudge, bill_nudges, budget_nudges, goal_nudges, good_news_nudge, pick_nudges,
)
from tests.conftest import sign_up
from tests.test_budget import save_limits
from tests.test_family import add_bill, make_family
from tests.test_spends import add_spend

R = 100
DAY_10 = date(2026, 11, 10)


def test_budget_nudges():
    rows = check_budgets({"Food": 5000 * R, "Fare": 1000 * R, "Bills": 9000 * R},
                         {"Food": 3000 * R, "Fare": 1500 * R, "Bills": 100 * R}, DAY_10)
    result = budget_nudges(rows)
    assert [n.kind for n in result] == ["over", "pace"]
    assert result[0].text == "Fare is over its limit. Limit crossed. You are ₹500 over this month's limit."
    assert result[1].text == "Food: Slow down. ₹2,000 left for 20 days, so keep it under ₹100 a day."


def test_bill_nudges_only_within_3_days():
    today = date(2026, 12, 15)
    bills = [
        BillDue("Electricity", date(2026, 12, 17), 45050),
        BillDue("Rent", date(2026, 12, 25), 500000),       # too far away
        BillDue("EMI", date(2026, 12, 15), 300000),
        BillDue("Water", date(2026, 12, 13), 20000),
    ]
    texts = [n.text for n in bill_nudges(bills, today)]
    assert texts == [
        "Electricity is due in 2 days. Your share is ₹450.50.",
        "EMI is due today. Your share is ₹3,000.",
        "Water was due 2 days ago. Your share is ₹200.",
    ]


def test_goal_nudge_when_behind_has_new_daily_amount():
    start, target, today = date(2027, 1, 1), date(2027, 4, 11), date(2027, 2, 20)
    behind = goal_plan(10000 * R, 3000 * R, target, today, start)
    ahead = goal_plan(10000 * R, 6000 * R, target, today, start)
    result = goal_nudges([("Phone", target, behind), ("Trip", target, ahead)])
    assert [n.text for n in result] == ["Phone is a little behind. Save ₹140 a day to reach it by 11 Apr."]


def test_good_news_nudge():
    nudge = good_news_nudge({"Food": 1500 * R}, {"Food": 2000 * R, "Fare": 50 * R}, DAY_10)
    assert nudge.text == "Nice! You have spent ₹500 less on Food than by this day last month."
    assert good_news_nudge({"Food": 2500 * R}, {"Food": 2000 * R}, DAY_10) is None   # spent more
    assert good_news_nudge({}, {"Food": 2000 * R}, date(2026, 11, 2)) is None      # too early


def test_at_most_3_most_urgent_first():
    picked = pick_nudges([Nudge(5, "good", "e"), Nudge(2, "pace", "c"), Nudge(0, "over", "a"),
                          Nudge(4, "goal", "d"), Nudge(1, "bill", "b")])
    assert [n.text for n in picked] == ["a", "b", "c"]


def test_no_nudges_when_nothing_to_say():
    assert pick_nudges([]) == []


# ---------------------------------------------------------------- on the dashboard

def test_dashboard_shows_nudges(client, session):
    sign_up(client)
    save_limits(client, session, {"Food": "100"})
    add_spend(client, session, amount="150", category="Food")
    page = client.get("/").text
    assert "For you" in page
    assert "Food is over its limit." in page


def test_dashboard_shows_my_bill_share_due_soon(client, other_client, session):
    make_family(client, other_client)
    add_bill(client, name="Electricity", amount="901", due=today_ist() + timedelta(days=1))
    page = other_client.get("/").text
    assert "Electricity is due in 1 day. Your share is ₹450.50." in page


def test_dashboard_with_no_data_has_no_assistant(client):
    sign_up(client)
    assert "For you" not in client.get("/").text
