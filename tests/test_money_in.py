"""Income, accounts, transfers, balance, settings, failed spends, refunds and payment notifications."""

from datetime import timedelta

from sqlmodel import select

from app.clock import today_ist
from app.models import Account, Income, Notification, Spend, Transfer, UserSettings
from app.services import ledger
from tests.conftest import csrf_from, sign_up
from tests.test_spends import add_spend, category_id, user_by_email


def post(client, url, data, page="/"):
    token = csrf_from(client.get(page).text)
    return client.post(url, data={**data, "csrf_token": token}, follow_redirects=False)


def add_income(client, amount="25000", source="salary", payer="Acme", received_on=None, account_id=""):
    return post(client, "/income", {"amount": amount, "source": source, "payer": payer,
                                    "received_on": (received_on or today_ist()).isoformat(),
                                    "account_id": account_id, "note": ""}, "/income")


def set_plan(client, budget="", savings="", start_day="1", large="5000"):
    return post(client, "/settings", {"monthly_budget": budget, "savings_target": savings,
                                      "period_start_day": start_day, "large_payment": large, "language": "en",
                                      "notify_payments": "on", "notify_bills": "on", "notify_insights": "on",
                                      "notify_safety": "on"}, "/settings")


# ---------------------------------------------------------------- income

def test_add_income_and_see_it(client, session):
    sign_up(client)
    assert add_income(client, amount="18,500.50", source="stipend", payer="Startup").status_code == 303
    income = session.exec(select(Income)).one()
    assert income.amount_paise == 1850050
    assert income.source == "stipend"
    page = client.get("/income").text
    assert "Internship stipend" in page and "₹18,500.50" in page


def test_income_form_errors(client, session):
    sign_up(client)
    response = add_income(client, amount="-5", source="lottery", received_on=today_ist() + timedelta(days=2))
    assert response.status_code == 400
    assert "Please choose where the money came from." in response.text
    assert "cannot be in the future" in response.text
    assert session.exec(select(Income)).first() is None


def test_edit_and_delete_income(client, session):
    sign_up(client)
    add_income(client)
    income = session.exec(select(Income)).one()
    post(client, f"/income/{income.id}/edit", {"amount": "26000", "source": "salary", "payer": "Acme",
                                               "received_on": today_ist().isoformat(), "account_id": "",
                                               "note": "hike"}, f"/income/{income.id}/edit")
    session.refresh(income)
    assert income.amount_paise == 26_000_00 and income.note == "hike"
    post(client, f"/income/{income.id}/delete", {}, f"/income/{income.id}/edit")
    assert session.exec(select(Income)).first() is None


def test_other_user_cannot_touch_my_income(client, other_client, session):
    sign_up(client)
    add_income(client, payer="SecretEmployer")
    income = session.exec(select(Income)).one()
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert "SecretEmployer" not in other_client.get("/income").text
    assert other_client.get(f"/income/{income.id}/edit").status_code == 404
    token = csrf_from(other_client.get("/income").text)
    assert other_client.post(f"/income/{income.id}/delete", data={"csrf_token": token}).status_code == 404


def test_income_with_someone_elses_account_is_refused(client, other_client, session):
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    post(other_client, "/accounts", {"name": "Ravi bank", "kind": "bank", "opening": "100"}, "/accounts")
    ravis = session.exec(select(Account)).one()
    sign_up(client)
    response = add_income(client, account_id=str(ravis.id))
    assert response.status_code == 400
    assert "Please choose one of your accounts." in response.text


# ---------------------------------------------------------------- balance, accounts, transfers

def test_balance_without_accounts_is_income_minus_spends(client, session):
    sign_up(client)
    add_income(client, amount="10000")
    add_spend(client, session, amount="2500")
    balance = ledger.balances(session, user_by_email(session))
    assert balance.total_paise == 7_500_00
    assert "₹7,500" in client.get("/").text


def test_account_balances_and_transfers_are_not_spending(client, session):
    sign_up(client)
    post(client, "/accounts", {"name": "SBI", "kind": "bank", "opening": "20000"}, "/accounts")
    post(client, "/accounts", {"name": "Cash", "kind": "cash", "opening": "500"}, "/accounts")
    sbi, cash = session.exec(select(Account).order_by(Account.id)).all()

    response = post(client, "/transfers", {"from_id": str(sbi.id), "to_id": str(cash.id), "amount": "2000",
                                           "moved_on": today_ist().isoformat(), "note": "ATM"}, "/accounts")
    assert response.status_code == 303
    token = csrf_from(client.get("/spends/new").text)
    client.post("/spends/new", data={"amount": "300", "payee": "Chaiwala", "category_id": category_id(session, "Food"),
                                     "spent_on": today_ist().isoformat(), "note": "", "kind": "personal",
                                     "account_id": str(cash.id), "csrf_token": token})

    lines = {l.name: l.balance_paise for l in ledger.balances(session, user_by_email(session)).lines}
    assert lines == {"SBI": 18_000_00, "Cash": 2_200_00}
    # The transfer is not a spend: only the ₹300 counts as spending this month.
    assert sum(s.amount_paise for s in session.exec(select(Spend)).all()) == 300_00


def test_transfer_needs_two_different_own_accounts(client, session):
    sign_up(client)
    post(client, "/accounts", {"name": "SBI", "kind": "bank", "opening": "0"}, "/accounts")
    sbi = session.exec(select(Account)).one()
    response = post(client, "/transfers", {"from_id": str(sbi.id), "to_id": str(sbi.id), "amount": "10",
                                           "moved_on": today_ist().isoformat(), "note": ""}, "/accounts")
    assert response.status_code == 400
    assert session.exec(select(Transfer)).first() is None


def test_credit_card_can_start_negative_and_delete_keeps_spends(client, session):
    sign_up(client)
    post(client, "/accounts", {"name": "Card", "kind": "card", "opening": "-1,500"}, "/accounts")
    card = session.exec(select(Account)).one()
    assert card.opening_balance_paise == -1_500_00
    token = csrf_from(client.get("/spends/new").text)
    client.post("/spends/new", data={"amount": "100", "payee": "Shop", "category_id": category_id(session, "Shopping"),
                                     "spent_on": today_ist().isoformat(), "kind": "personal",
                                     "account_id": str(card.id), "csrf_token": token, "note": ""})
    post(client, f"/accounts/{card.id}/delete", {}, "/accounts")
    spend = session.exec(select(Spend)).one()
    assert spend.account_id is None
    assert session.exec(select(Account)).first() is None


# ---------------------------------------------------------------- settings and Safe-to-Spend on the dashboard

def test_settings_saved_and_validated(client, session):
    sign_up(client)
    bad = set_plan(client, budget="10000", savings="12000", start_day="31")
    assert bad.status_code == 400
    assert "from 1 to 28" in bad.text
    assert set_plan(client, budget="30000", savings="5000", start_day="7").status_code == 303
    row = session.exec(select(UserSettings)).one()
    assert (row.monthly_budget_paise, row.savings_target_paise, row.period_start_day) == (30_000_00, 5_000_00, 7)
    assert row.ai_enabled is False


def test_dashboard_safe_to_spend_from_income(client, session):
    sign_up(client)
    home = client.get("/").text
    assert "Set a monthly budget" in home      # no plan yet
    add_income(client, amount="31000")
    sts = ledger.current_safe_to_spend(session, user_by_email(session), today_ist())
    assert sts.plan_source == "income" and sts.plan_paise == 31_000_00
    assert sts.daily_paise > 0
    assert "Safe to spend today" in client.get("/").text


def test_failed_spend_is_listed_but_never_counted(client, session):
    sign_up(client)
    add_spend(client, session, amount="500", payee="Kirana")
    token = csrf_from(client.get("/spends/new").text)
    client.post("/spends/new", data={"amount": "999", "payee": "FailedShop", "category_id": category_id(session, "Food"),
                                     "spent_on": today_ist().isoformat(), "kind": "personal", "status": "failed",
                                     "csrf_token": token, "note": ""})
    page = client.get("/spends").text
    assert "FailedShop" in page and "Failed" in page
    assert "₹500" in page
    assert ledger.balances(session, user_by_email(session)).total_paise == -500_00
    # No payment confirmation for a payment that failed.
    failed = session.exec(select(Spend).where(Spend.payee == "FailedShop")).one()
    assert session.exec(select(Notification).where(Notification.dedupe_key == f"payment:{failed.id}")).first() is None


def test_duplicate_spend_asks_before_saving(client, session):
    sign_up(client)
    add_spend(client, session, amount="250", payee="Swiggy")
    again = add_spend(client, session, amount="250", payee="SWIGGY ")
    assert again.status_code == 200
    assert "looks like a repeat" in again.text
    assert len(session.exec(select(Spend)).all()) == 1

    token = csrf_from(client.get("/spends/new").text)
    client.post("/spends/new", data={"amount": "250", "payee": "Swiggy", "category_id": category_id(session, "Food"),
                                     "spent_on": today_ist().isoformat(), "kind": "personal", "note": "",
                                     "confirm_duplicate": "yes", "csrf_token": token})
    assert len(session.exec(select(Spend)).all()) == 2


def test_payment_notification_with_updated_safe_to_spend(client, session):
    sign_up(client)
    set_plan(client, budget="30000")
    response = add_spend(client, session, amount="450", payee="Zomato")
    spend = session.exec(select(Spend)).one()
    assert response.headers["location"] == f"/?recorded={spend.id}"
    note = session.exec(select(Notification).where(Notification.dedupe_key == f"payment:{spend.id}")).one()
    assert note.title == "₹450 paid to Zomato"
    assert "Food" in note.body and "Safe-to-Spend" in note.body
    home = client.get(response.headers["location"]).text
    assert "₹450 paid to Zomato" in home


def test_large_and_new_payee_safety_alerts(client, session):
    sign_up(client)
    add_spend(client, session, amount="8000", payee="Unknown Person", category="Other")
    keys = {n.dedupe_key.split(":")[0] for n in session.exec(select(Notification)).all()}
    assert {"payment", "large", "newpayee"} <= keys


def test_turning_off_payment_notifications_is_respected(client, session):
    sign_up(client)
    token = csrf_from(client.get("/settings").text)
    client.post("/settings", data={"monthly_budget": "", "savings_target": "", "period_start_day": "1",
                                   "large_payment": "5000", "language": "en", "csrf_token": token})
    add_spend(client, session, amount="9000", payee="Big Shop")
    assert session.exec(select(Notification)).first() is None


def test_refund_is_income_and_capped(client, session):
    sign_up(client)
    add_spend(client, session, amount="1000", payee="Myntra", category="Shopping")
    spend = session.exec(select(Spend)).one()
    post(client, f"/spends/{spend.id}/refund", {"amount": "400"}, f"/spends/{spend.id}/edit")
    refund = session.exec(select(Income)).one()
    assert refund.source == "refund" and refund.refund_of_spend_id == spend.id and refund.amount_paise == 400_00
    too_much = post(client, f"/spends/{spend.id}/refund", {"amount": "700"}, f"/spends/{spend.id}/edit")
    assert too_much.status_code == 400
    assert len(session.exec(select(Income)).all()) == 1
    # Deleting the spend keeps the refund, unlinked.
    post(client, f"/spends/{spend.id}/delete", {}, f"/spends/{spend.id}/edit")
    assert session.exec(select(Income)).one().refund_of_spend_id is None


def test_notification_poll_api_needs_login_and_shows_only_mine(client, other_client, session):
    assert client.get("/api/me/notifications").status_code == 401
    sign_up(client)
    add_spend(client, session, amount="300")
    data = client.get("/api/me/notifications").json()
    assert data["unread"] >= 1 and data["items"][0]["title"].startswith("₹300 paid")
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert other_client.get("/api/me/notifications").json() == {"unread": 0, "items": []}


def test_opening_a_notification_marks_it_read_and_stays_inside_the_app(client, session):
    sign_up(client)
    add_spend(client, session, amount="300")
    note = session.exec(select(Notification)).first()
    note.link = "https://evil.example"
    session.add(note)
    session.commit()
    response = post(client, f"/notifications/{note.id}/open", {}, "/notifications")
    assert response.headers["location"] == "/notifications"
    session.refresh(note)
    assert note.read is True
