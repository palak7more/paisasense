from datetime import date

import pytest

from app.services.sms_parser import IgnoredSms, ParsedSms, categorise, find_date, parse_sms

# ---------------------------------------------------------------- the required table
# (message, amount in paise, payee, category name or None for "Needs a category")

SAVED = [
    ("Rs 250 debited via UPI to SWIGGY on 15-12-26", 25000, "SWIGGY", "Food"),
    ("Sent Rs.60.00 From HDFC Bank A/C x0000 To RAJU AUTO On 15/12/26 Ref 000", 6000, "RAJU AUTO", "Fare"),
    ("ICICI Bank Acct XX000 debited for Rs 1,110.50 on 15-Dec-26; SHREE STORES credited. UPI:000",
     111050, "SHREE STORES", None),
    ("Dear UPI user A/C X0000 debited by 120.0 on date 15Dec26 trf to DMART Refno 000", 12000, "DMART", "Grocery"),
    ("INR 499 spent on your card XX00 at MYNTRA on 15-12-26", 49900, "MYNTRA", "Shopping"),
]

IGNORED = [
    "123456 is your OTP for Rs 500 to be paid to AMAZON",
    "Rs 5000 credited to your A/C X0000 on 15-12-26",
    "Your UPI payment of Rs 80 sent to RAMESH failed",
    "Rs 2000 will be debited on 20-12-26 for your EMI",
]


@pytest.mark.parametrize("text, paise, payee, category", SAVED)
def test_required_messages_are_read(text, paise, payee, category):
    result = parse_sms(text)
    assert isinstance(result, ParsedSms)
    assert result.amount_paise == paise
    assert result.payee == payee
    assert result.spent_on == date(2026, 12, 15)
    assert categorise(result.payee, remembered={}) == category


@pytest.mark.parametrize("text", IGNORED)
def test_required_messages_are_ignored(text):
    assert isinstance(parse_sms(text), IgnoredSms)


# ---------------------------------------------------------------- more cases

@pytest.mark.parametrize("text", [
    "Refund of Rs 300 processed to your A/C",
    "Your payment of Rs 150 to ZOMATO was declined",
    "PAYTM has requested Rs 99 from you. Pay now",
    "Rs 1200 received from MOHAN in your A/C",
])
def test_other_messages_are_ignored(text):
    assert isinstance(parse_sms(text), IgnoredSms)


def test_remembered_choice_beats_shop_rules():
    assert categorise("SWIGGY", remembered={"swiggy": "Other"}) == "Other"
    assert categorise("Shree  Stores", remembered={"shree stores": "Grocery"}) == "Grocery"


def test_shop_rule_matches_whole_words_only():
    assert categorise("AUTOMOBILE WORKS", remembered={}) is None   # "auto" is not a whole word here
    assert categorise("Raju Auto", remembered={}) == "Fare"


def test_missing_payee_and_date():
    result = parse_sms("Rs 99 debited from your A/C")
    assert isinstance(result, ParsedSms)
    assert result.payee == "Unknown payee"
    assert result.spent_on is None


def test_bad_dates_are_skipped():
    assert find_date("on 31-02-26") is None
    assert find_date("on 05/01/2027") == date(2027, 1, 5)
    assert find_date("on 15 Dec 2026") == date(2026, 12, 15)
