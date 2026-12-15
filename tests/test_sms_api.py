import re
from datetime import date

from sqlmodel import select

from app.models import ApiToken, PayeeChoice, Spend, SmsReceipt
from app.rate_limit import RateLimiter
from tests.conftest import csrf_from, sign_up
from tests.test_spends import category_id

SWIGGY = "Rs 250 debited via UPI to SWIGGY on 15-12-26"
SHREE = "ICICI Bank Acct XX000 debited for Rs 1,110.50 on 15-Dec-26; SHREE STORES credited. UPI:000"


def make_token(client) -> str:
    token = csrf_from(client.get("/sms").text)
    page = client.post("/sms/token", data={"csrf_token": token}).text
    return re.search(r'<code class="token">([^<]+)</code>', page).group(1)


def send(client, token, text):
    return client.post("/api/sms", json={"text": text}, headers={"Authorization": f"Bearer {token}"})


def test_token_is_shown_once_and_only_its_hash_is_stored(client, session):
    sign_up(client)
    token = make_token(client)
    assert token.startswith("ps_")
    row = session.exec(select(ApiToken)).one()
    assert row.token_hash != token and len(row.token_hash) == 64
    assert token not in client.get("/sms").text   # not shown again


def test_sms_is_saved_with_category(client, session):
    sign_up(client)
    token = make_token(client)
    response = send(client, token, SWIGGY)
    assert response.status_code == 200
    assert response.json()["status"] == "saved"
    assert response.json()["category"] == "Food"

    spend = session.exec(select(Spend)).one()
    assert (spend.amount_paise, spend.payee, spend.source, spend.is_family) == (25000, "SWIGGY", "sms", False)
    assert spend.spent_on == date(2026, 12, 15)
    assert spend.category_id == category_id(session, "Food")


def test_sms_text_is_never_stored(client, session):
    sign_up(client)
    send(client, make_token(client), SWIGGY)
    # Look at every column of every saved row: the message must not be in any of them.
    for model in (Spend, SmsReceipt):
        for row in session.exec(select(model)).all():
            for value in row.model_dump().values():
                assert "debited via UPI" not in str(value)


def test_same_sms_twice_is_saved_once(client, session):
    sign_up(client)
    token = make_token(client)
    send(client, token, SWIGGY)
    again = send(client, token, "  " + SWIGGY.upper() + " ")  # extra spaces and case do not fool it
    assert again.json()["status"] == "duplicate"
    assert len(session.exec(select(Spend)).all()) == 1


def test_ignored_sms_saves_nothing(client, session):
    sign_up(client)
    response = send(client, make_token(client), "123456 is your OTP for Rs 500 to be paid to AMAZON")
    assert response.json() == {"status": "ignored", "reason": "otp"}
    assert session.exec(select(Spend)).first() is None


def test_bad_or_missing_token_is_refused(client, session):
    assert client.post("/api/sms", json={"text": SWIGGY}).status_code == 401
    assert send(client, "ps_made_up", SWIGGY).status_code == 401
    assert session.exec(select(Spend)).first() is None


def test_deleted_token_stops_working(client):
    sign_up(client)
    token = make_token(client)
    csrf = csrf_from(client.get("/sms").text)
    client.post("/sms/token/delete", data={"csrf_token": csrf})
    assert send(client, token, SWIGGY).status_code == 401


def test_new_token_replaces_the_old_one(client, session):
    sign_up(client)
    old = make_token(client)
    new = make_token(client)
    assert send(client, old, SWIGGY).status_code == 401
    assert send(client, new, SWIGGY).status_code == 200
    assert len(session.exec(select(ApiToken)).all()) == 1


def test_very_long_message_is_rejected(client, session):
    sign_up(client)
    response = send(client, make_token(client), "Rs 10 debited to X " + "a" * 700)
    assert response.status_code == 413
    assert session.exec(select(Spend)).first() is None


def test_too_many_requests_are_limited(client):
    sign_up(client)
    token = make_token(client)
    codes = [send(client, token, f"Rs {n} debited to SHOP{n}").status_code for n in range(1, 26)]
    assert codes[:20] == [200] * 20
    assert codes[20:] == [429] * 5


def test_rate_limiter_window_moves_on():
    limiter = RateLimiter(max_requests=2, per_seconds=60)
    assert limiter.allow("ip", now=0) and limiter.allow("ip", now=1)
    assert not limiter.allow("ip", now=2)
    assert limiter.allow("ip", now=61)  # the first request has left the window


# ---------------------------------------------------------------- needs a category

def test_needs_category_one_tap_and_remembered(client, session):
    sign_up(client)
    token = make_token(client)
    send(client, token, SHREE)
    spend = session.exec(select(Spend)).one()
    assert spend.category_id is None
    assert "1 spend needs a category" in client.get("/").text

    page = client.get("/needs-category")
    assert "SHREE STORES" in page.text
    client.post(f"/needs-category/{spend.id}", data={"choice": "Grocery", "csrf_token": csrf_from(page.text)})
    session.expire_all()
    assert session.get(Spend, spend.id).category_id == category_id(session, "Grocery")

    # Next time the same payee is categorised automatically.
    second = send(client, token, SHREE.replace("1,110.50", "99"))
    assert second.json()["category"] == "Grocery"


def test_other_lets_you_type_a_new_category(client, session):
    sign_up(client)
    send(client, make_token(client), SHREE)
    spend = session.exec(select(Spend)).one()
    token = csrf_from(client.get("/needs-category").text)
    client.post(f"/needs-category/{spend.id}",
                data={"choice": "Other", "other_name": "Stationery", "csrf_token": token})
    session.expire_all()
    assert session.get(Spend, spend.id).category_id == category_id(session, "Stationery")


def test_other_with_nothing_typed_uses_other(client, session):
    sign_up(client)
    send(client, make_token(client), SHREE)
    spend = session.exec(select(Spend)).one()
    token = csrf_from(client.get("/needs-category").text)
    client.post(f"/needs-category/{spend.id}", data={"choice": "Other", "other_name": "", "csrf_token": token})
    session.expire_all()
    assert session.get(Spend, spend.id).category_id == category_id(session, "Other")


def test_fixing_an_sms_spend_category_is_remembered(client, session):
    sign_up(client)
    token = make_token(client)
    send(client, token, SWIGGY)                       # Food by shop rule
    spend = session.exec(select(Spend)).one()
    page = client.get(f"/spends/{spend.id}/edit")
    client.post(f"/spends/{spend.id}/edit", data={
        "amount": "250", "payee": "SWIGGY", "category_id": category_id(session, "Other"),
        "spent_on": "2026-12-15", "note": "", "kind": "personal", "csrf_token": csrf_from(page.text),
    })
    assert session.exec(select(PayeeChoice)).one().payee_key == "swiggy"
    assert send(client, token, SWIGGY + " Ref 2").json()["category"] == "Other"   # past choice beats shop rule


def test_other_user_cannot_categorise_my_spend(client, other_client, session):
    sign_up(client)
    send(client, make_token(client), SHREE)
    spend = session.exec(select(Spend)).one()

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    page = other_client.get("/needs-category")
    assert "SHREE STORES" not in page.text
    response = other_client.post(f"/needs-category/{spend.id}",
                                 data={"choice": "Fare", "csrf_token": csrf_from(page.text)})
    assert response.status_code == 404
    session.expire_all()
    assert session.get(Spend, spend.id).category_id is None


def test_deleting_an_sms_spend_keeps_its_receipt(client, session):
    sign_up(client)
    token = make_token(client)
    spend_id = send(client, token, SWIGGY).json()["spend_id"]
    page = client.get(f"/spends/{spend_id}/edit").text
    assert client.post(f"/spends/{spend_id}/delete", data={"csrf_token": csrf_from(page)}).status_code == 200
    assert session.exec(select(Spend)).all() == []
    assert session.exec(select(SmsReceipt)).one().spend_id is None
    assert send(client, token, SWIGGY).json()["status"] == "duplicate"   # still not saved twice
