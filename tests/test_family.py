import re
from datetime import timedelta

import pytest
from sqlmodel import select

from app.clock import now_ist, today_ist
from app.main import app
from app.models import Bill, BillShare, FamilyInvite, FamilyMember, Spend
from app.services.split import equal_split, shares_add_up
from tests.conftest import csrf_from, sign_up
from tests.test_goals import add_goal
from tests.test_sms_api import SHREE, make_token, send
from tests.test_spends import add_spend, user_by_email

R = 100


# ---------------------------------------------------------------- split maths

def test_required_100_rupees_between_3_adds_up_exactly():
    shares = equal_split(100 * R, 3)
    assert shares == [3334, 3333, 3333]
    assert sum(shares) == 100 * R


@pytest.mark.parametrize("total, people", [(1, 3), (99999, 7), (250000, 4), (10, 1)])
def test_equal_split_always_adds_up(total, people):
    shares = equal_split(total, people)
    assert sum(shares) == total and len(shares) == people
    assert max(shares) - min(shares) <= 1


def test_shares_add_up():
    assert shares_add_up([6000, 4000], 10000)
    assert not shares_add_up([6000, 3999], 10000)
    assert not shares_add_up([11000, -1000], 10000)


# ---------------------------------------------------------------- helpers

def post(client, url, data=None, page="/family"):
    data = dict(data or {})
    data["csrf_token"] = csrf_from(client.get(page).text)
    return client.post(url, data=data, follow_redirects=False)


def make_family(asha, ravi):
    """Asha creates a family and Ravi joins it with an invite code."""
    sign_up(asha)
    post(asha, "/family/create", {"name": "Home"})
    post(asha, "/family/invite")
    code = re.search(r'<code class="invite">([A-Z0-9]+)</code>', asha.get("/family").text).group(1)
    sign_up(ravi, name="Ravi", email="ravi@example.com")
    return post(ravi, "/family/join", {"code": code.lower()})  # codes are not case sensitive


# ---------------------------------------------------------------- create and join

def test_create_and_join_a_family(client, other_client, session):
    response = make_family(client, other_client)
    assert response.status_code == 303
    assert len(session.exec(select(FamilyMember)).all()) == 2
    page = other_client.get("/family").text
    assert "Home" in page and "Asha" in page and "Ravi" in page


def test_expired_code_does_not_work(client, other_client, session):
    sign_up(client)
    post(client, "/family/create", {"name": "Home"})
    post(client, "/family/invite")
    invite = session.exec(select(FamilyInvite)).one()
    invite.expires_at = now_ist() - timedelta(minutes=1)
    session.add(invite)
    session.commit()

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    response = post(other_client, "/family/join", {"code": invite.code})
    assert response.status_code == 400
    assert "expired" in response.text
    assert len(session.exec(select(FamilyMember)).all()) == 1


def test_wrong_code_and_too_many_tries(client):
    sign_up(client)
    for _ in range(10):
        assert "wrong or has expired" in post(client, "/family/join", {"code": "NOPE1234"}).text
    assert "Too many tries" in post(client, "/family/join", {"code": "NOPE1234"}).text


def test_cannot_join_a_second_family(client, other_client, session):
    make_family(client, other_client)
    response = post(other_client, "/family/create", {"name": "Another"})
    assert "already in a family" in response.text


def test_leave_family(client, other_client, session):
    make_family(client, other_client)
    post(other_client, "/family/leave")
    assert len(session.exec(select(FamilyMember)).all()) == 1
    assert "Join a family" in other_client.get("/family").text


# ---------------------------------------------------------------- family spends

def test_only_spends_marked_family_appear(client, other_client, session):
    make_family(client, other_client)
    add_spend(client, session, payee="FamilyGrocer", kind="family")
    add_spend(client, session, payee="PersonalGift", kind="personal")

    page = other_client.get("/family").text
    assert "FamilyGrocer" in page
    assert "PersonalGift" not in page


# ---------------------------------------------------------------- bills

def add_bill(client, name="Electricity", amount="100", due=None, shares=None):
    data = {"name": name, "amount": amount, "due_date": (due or today_ist() + timedelta(days=2)).isoformat()}
    data.update(shares or {})
    return post(client, "/family/bills", data)


def test_bill_split_equally_by_default(client, other_client, session):
    make_family(client, other_client)
    assert add_bill(client, amount="100.01").status_code == 303
    shares = session.exec(select(BillShare)).all()
    assert sorted(s.share_paise for s in shares) == [5000, 5001]
    assert sum(s.share_paise for s in shares) == 10001


def test_bill_with_custom_shares(client, other_client, session):
    make_family(client, other_client)
    asha, ravi = user_by_email(session), user_by_email(session, "ravi@example.com")
    add_bill(client, name="Rent", amount="15000",
             shares={f"share_{asha.id}": "10000", f"share_{ravi.id}": "5000"})
    by_user = {s.user_id: s.share_paise for s in session.exec(select(BillShare)).all()}
    assert by_user == {asha.id: 10000 * R, ravi.id: 5000 * R}


def test_custom_shares_must_add_up_exactly(client, other_client, session):
    make_family(client, other_client)
    asha, ravi = user_by_email(session), user_by_email(session, "ravi@example.com")
    response = add_bill(client, amount="100",
                        shares={f"share_{asha.id}": "60", f"share_{ravi.id}": "39.99"})
    assert response.status_code == 400
    assert "Shares add up to ₹99.99, but the bill is ₹100" in response.text
    assert session.exec(select(Bill)).first() is None


def test_each_person_marks_only_their_own_share(client, other_client, session):
    make_family(client, other_client)
    add_bill(client)
    bill = session.exec(select(Bill)).one()
    ravi = user_by_email(session, "ravi@example.com")

    post(other_client, f"/family/bills/{bill.id}/paid")
    session.expire_all()
    paid = {s.user_id: s.paid for s in session.exec(select(BillShare)).all()}
    assert paid[ravi.id] is True
    assert paid[user_by_email(session).id] is False
    assert "Paid" in client.get("/family").text


def test_only_bill_creator_can_delete(client, other_client, session):
    make_family(client, other_client)
    add_bill(client)
    bill = session.exec(select(Bill)).one()
    assert post(other_client, f"/family/bills/{bill.id}/delete").status_code == 403
    assert post(client, f"/family/bills/{bill.id}/delete").status_code == 303
    assert session.exec(select(Bill)).first() is None
    assert session.exec(select(BillShare)).first() is None


def test_outsider_cannot_touch_family_bills(client, other_client, session):
    make_family(client, other_client)
    add_bill(client)
    bill = session.exec(select(Bill)).one()
    # Ravi leaves; now he is an outsider.
    post(other_client, "/family/leave")
    assert "Electricity" not in other_client.get("/family").text
    assert post(other_client, f"/family/bills/{bill.id}/paid").status_code == 404
    assert post(other_client, f"/family/bills/{bill.id}/delete").status_code == 404


# ---------------------------------------------------------------- the required privacy test

def all_get_pages(ids: dict[str, int]) -> list[str]:
    """Every GET address in the app, with Asha's record ids filled in."""
    # The OpenAPI schema lists every route FastAPI knows about, so new pages are covered automatically.
    urls = []
    for path, methods in app.openapi()["paths"].items():
        if "get" in methods:
            for name, value in ids.items():
                path = path.replace("{" + name + "}", str(value))
            urls.append(path)
    return urls


def test_family_member_never_sees_another_members_personal_spends(client, other_client, session):
    make_family(client, other_client)

    # Asha's personal spends: one added by hand, one from SMS (waiting for a category).
    add_spend(client, session, payee="SecretPharmacy", amount="777", kind="personal")
    send(client, make_token(client), SHREE)
    add_goal(client, name="SecretGoal")
    hand = session.exec(select(Spend).where(Spend.payee == "SecretPharmacy")).one()
    from_sms = session.exec(select(Spend).where(Spend.payee == "SHREE STORES")).one()

    secrets_ = ["SecretPharmacy", "SHREE STORES", "₹777", "₹1,110.50", "SecretGoal"]
    for spend in (hand, from_sms):
        pages = all_get_pages({"spend_id": spend.id, "goal_id": 1})
        assert "/family" in pages and "/" in pages and "/spends" in pages   # the walk really covers them
        for url in pages:
            response = other_client.get(url)
            for secret in secrets_:
                assert secret not in response.text, f"{secret} leaked on {url}"

        # Writing is refused too.
        token = csrf_from(other_client.get("/spends/new").text)
        for url in (f"/spends/{spend.id}/edit", f"/spends/{spend.id}/delete", f"/needs-category/{spend.id}"):
            assert other_client.post(url, data={"csrf_token": token, "choice": "Fare"}).status_code == 404

    # Old months, and the API with Ravi's own token, show nothing of Asha's either.
    last_month = (today_ist().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    assert "SecretPharmacy" not in other_client.get(f"/spends?month={last_month}").text
    api = send(other_client, make_token(other_client), "Rs 5 debited to TEA STALL")
    assert "Secret" not in api.text

    # And Asha's spends are untouched.
    session.expire_all()
    assert session.get(Spend, hand.id).payee == "SecretPharmacy"
    assert session.get(Spend, from_sms.id).category_id is None
