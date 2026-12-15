from datetime import date

from sqlmodel import select

from app.clock import today_ist
from app.models import Budget
from app.services.budget import OK, OVER, PACE, budget_status, check_budgets, warning_message
from tests.conftest import csrf_from, sign_up
from tests.test_spends import add_spend, category_id, user_by_email

R = 100  # paise in a rupee, so 5000 * R means ₹5,000

DAY_10_OF_30 = date(2026, 11, 10)  # November has 30 days


# ---------------------------------------------------------------- the required example

def test_required_example_limit_5000_spent_3000_day_10_of_30():
    s = budget_status(limit_paise=5000 * R, spent_paise=3000 * R, today=DAY_10_OF_30)
    assert s.money_left_paise == 2000 * R
    assert s.days_left == 20
    assert s.safe_daily_paise == 100 * R
    assert s.expected_total_paise == 9000 * R
    assert s.daily_pace_paise == 300 * R
    assert s.runs_out_day == 17
    assert s.level == PACE
    assert warning_message(s) == "Slow down. ₹2,000 left for 20 days, so keep it under ₹100 a day."


# ---------------------------------------------------------------- other cases

def test_on_track_means_no_warning():
    s = budget_status(5000 * R, 1000 * R, DAY_10_OF_30)  # pace gives ₹3,000 for the month
    assert s.level == OK
    assert s.expected_total_paise == 3000 * R
    assert s.runs_out_day is None
    assert warning_message(s) is None


def test_limit_crossed_gives_stronger_warning():
    s = budget_status(5000 * R, 5500 * R, DAY_10_OF_30)
    assert s.level == OVER
    assert s.money_left_paise == -500 * R
    assert s.safe_daily_paise == 0
    assert warning_message(s) == "Limit crossed. You are ₹500 over this month's limit."


def test_no_pace_warning_in_first_3_days():
    for day in (1, 2, 3):
        s = budget_status(5000 * R, 1000 * R, date(2026, 11, day))  # fast pace
        assert s.expected_total_paise > s.limit_paise
        assert s.level == OK
    assert budget_status(5000 * R, 1000 * R, date(2026, 11, 4)).level == PACE


def test_crossed_limit_warns_even_in_first_3_days():
    assert budget_status(5000 * R, 6000 * R, date(2026, 11, 2)).level == OVER


def test_last_day_of_month_does_not_divide_by_zero():
    s = budget_status(5000 * R, 4000 * R, date(2026, 11, 30))
    assert s.days_left == 0
    assert s.safe_daily_paise is None
    assert s.expected_total_paise == 4000 * R
    assert s.level == OK
    over = budget_status(5000 * R, 6000 * R, date(2026, 11, 30))
    assert warning_message(over).startswith("Limit crossed.")


def test_safe_daily_amount_in_message_is_rounded_down_to_a_rupee():
    s = budget_status(5000 * R, 2884 * R, date(2026, 11, 14))  # ₹2,116 left for 16 days = ₹132.25
    assert s.safe_daily_paise == 13225
    assert warning_message(s) == "Slow down. ₹2,116 left for 16 days, so keep it under ₹132 a day."


def test_exactly_at_the_limit_is_not_crossed():
    s = budget_status(5000 * R, 5000 * R, DAY_10_OF_30)
    assert s.level == PACE
    assert s.money_left_paise == 0
    assert warning_message(s) == "Slow down. Only ₹0 left this month."


def test_one_day_left_says_day_not_days():
    s = budget_status(3000 * R, 2950 * R, date(2026, 11, 29))  # pace gives ₹3,051 for the month
    assert warning_message(s) == "Slow down. ₹50 left for 1 day, so keep it under ₹50 a day."


def test_nothing_spent():
    s = budget_status(5000 * R, 0, DAY_10_OF_30)
    assert s.level == OK and s.daily_pace_paise == 0 and s.runs_out_day is None


def test_check_budgets_puts_worst_first():
    rows = check_budgets({"Food": 5000 * R, "Fare": 1000 * R, "Bills": 2000 * R},
                         {"Food": 3000 * R, "Fare": 1200 * R}, DAY_10_OF_30)
    assert [(r.name, r.status.level) for r in rows] == [("Fare", OVER), ("Food", PACE), ("Bills", OK)]


# ---------------------------------------------------------------- pages

def save_limits(client, session, limits: dict[str, str]):
    token = csrf_from(client.get("/budgets").text)
    data = {f"limit_{category_id(session, name)}": value for name, value in limits.items()}
    data["csrf_token"] = token
    return client.post("/budgets", data=data, follow_redirects=False)


def test_set_change_and_clear_a_limit(client, session):
    sign_up(client)
    assert save_limits(client, session, {"Food": "5,000"}).status_code == 303
    assert session.exec(select(Budget)).one().limit_paise == 5000 * R
    assert 'value="5000"' in client.get("/budgets").text

    save_limits(client, session, {"Food": "6000"})
    session.expire_all()
    assert session.exec(select(Budget)).one().limit_paise == 6000 * R

    save_limits(client, session, {"Food": ""})
    assert session.exec(select(Budget)).first() is None


def test_bad_limit_shows_an_error(client, session):
    sign_up(client)
    response = save_limits(client, session, {"Food": "lots"})
    assert response.status_code == 400
    assert "Food: Amount must be a number" in response.text


def test_dashboard_shows_money_left_and_crossed_warning(client, session):
    sign_up(client)
    save_limits(client, session, {"Food": "1000"})
    add_spend(client, session, amount="1500", category="Food")
    home = client.get("/").text
    assert "-₹500" in home                     # money left
    assert "Limit crossed" in home
    assert "₹1,500 of ₹1,000" in home


def test_cannot_set_a_limit_on_another_users_category(client, other_client, session):
    sign_up(client)
    client.get("/budgets")
    ashas_food = category_id(session, "Food")

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    token = csrf_from(other_client.get("/budgets").text)
    other_client.post("/budgets", data={f"limit_{ashas_food}": "1", "csrf_token": token})
    assert session.exec(select(Budget)).first() is None


def test_budget_page_needs_login(client):
    assert client.get("/budgets", follow_redirects=False).headers["location"] == "/login"


def test_today_is_used_for_dashboard(client, session):
    # Smoke test: the dashboard works on whatever today is, including the last day of a month.
    sign_up(client)
    save_limits(client, session, {"Food": "100"})
    add_spend(client, session, amount="50", category="Food", spent_on=today_ist())
    assert client.get("/").status_code == 200
    assert user_by_email(session).id
