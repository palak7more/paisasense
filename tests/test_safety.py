"""Money safety page: message checker, alerts and unusual payments, privacy."""

import pytest

from app.services.safety import check_message
from tests.conftest import sign_up
from tests.test_money_in import post, set_plan
from tests.test_spends import add_spend


@pytest.mark.parametrize("text, title", [
    ("Dear customer share the OTP to receive your refund", "Asks for an OTP, PIN, CVV or password"),
    ("Scan this QR to receive Rs 5000 cashback", "Scan a QR code to receive money"),
    ("Your KYC has expired, account will be blocked today. Update at http://bit.ly/x", "KYC, PAN or Aadhaar 'update' with a threat"),
    ("Congratulations you won a lucky draw of 25 lakh", "You 'won' a prize or lottery"),
    ("Install AnyDesk so I can help with your refund", "Asks you to install a screen-sharing app"),
    ("Your electricity will be disconnected tonight call 98xxxx", "Electricity will be cut 'tonight'"),
    ("I sent 2000 to you by mistake please return the money", "'Money sent to you by mistake'"),
])
def test_warning_signs(text, title):
    assert title in [s.title for s in check_message(text)]


def test_ordinary_message_has_no_signs():
    assert check_message("Rs 250 debited from A/c XX12 to SWIGGY on 15-12-26") == []


def test_page_checks_without_saving(client, session):
    sign_up(client)
    page = post(client, "/safety/check", {"message": "Share OTP to get your refund now, urgent"}, "/safety")
    assert page.status_code == 200
    assert "warning signs found" in page.text and "not a guarantee" in page.text
    clean = post(client, "/safety/check", {"message": "See you at 6"}, "/safety")
    assert "No common warning signs found" in clean.text and "does not mean it is safe" in clean.text


def test_page_lists_large_new_and_failed_payments(client, session):
    sign_up(client)
    set_plan(client, large="1000")
    add_spend(client, session, amount="1500", payee="Unknown Traders")
    page = client.get("/safety").text
    assert page.count("Unknown Traders") >= 2          # large, and a first payment to someone new
    assert "Large payment" in page                     # the safety alert is listed


def test_safety_page_is_private(client, other_client, session):
    sign_up(client)
    add_spend(client, session, amount="900", payee="SecretShop")
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert "SecretShop" not in other_client.get("/safety").text
    assert client.get("/safety").status_code == 200
