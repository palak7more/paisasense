"""Talk to PaisaSense: grounded answers, Hindi/Marathi, spend commands, Claude opt-in, privacy."""

import re
from html import unescape

import pytest
from sqlmodel import select

from app.models import ChatMessage, Spend
from app.services import ai, ledger
from app.services.assistant import detect_language, find_intent, parse_spend_command
from tests.conftest import csrf_from, sign_up
from tests.test_money_in import add_income, post, set_plan
from tests.test_spends import add_spend, user_by_email


def ask(client, question):
    response = post(client, "/assistant", {"question": question}, "/assistant")
    assert response.status_code == 303
    page = client.get(response.headers["location"].split("#")[0])
    replies = re.findall(r'<div class="bubble assistant"[^>]*>(.*?)</div>', page.text, re.S)
    return unescape(replies[-1]), page


# ---------------------------------------------------------------- understanding

@pytest.mark.parametrize("text, amount, payee, category", [
    ("Spent 250 on Swiggy", 250_00, "Swiggy", "Food"),
    ("paid ₹1,200.50 to Raju Auto", 1_200_50, "Raju Auto", "Fare"),
    ("Swiggy pe 200 kharch kiye", 200_00, "Swiggy", "Food"),
    ("Raju ko 60 diye", 60_00, "Raju", None),
    ("स्विगी पर २५० खर्च किए", 250_00, "स्विगी", None),
    ("lunch 120 spent", 120_00, "Lunch", "Food"),
])
def test_spend_commands(text, amount, payee, category):
    command = parse_spend_command(text)
    assert (command.amount_paise, command.payee, command.category) == (amount, payee, category)


def test_no_amount_no_command():
    assert parse_spend_command("Spent some money on Swiggy") is None
    assert parse_spend_command("Spent 0 on nothing") is None


@pytest.mark.parametrize("text, intent", [
    ("What is my balance?", "balance"), ("How much can I spend today?", "safe"),
    ("Which bills are due?", "bills"), ("Where am I overspending?", "overspend"),
    ("Compare with last month", "compare"), ("How much did I spend on food?", "spent"),
    ("Mera balance kitna hai", "balance"), ("आज मैं कितना खर्च कर सकता हूँ?", "safe"),
    ("माझी शिल्लक किती आहे?", "balance"), ("Predict my month end spending", "forecast"),
    ("How is my family spending?", "family"), ("Spent 250 on Swiggy", "spend_command"),
])
def test_intents(text, intent):
    assert find_intent(text) == intent


def test_language_detection():
    assert detect_language("What is my balance", "en") == "en"
    assert detect_language("What is my balance", "hi") == "hi"
    assert detect_language("मेरा बैलेंस कितना है", "en") == "hi"
    assert detect_language("माझी शिल्लक किती आहे", "en") == "mr"


# ---------------------------------------------------------------- answers from real records

def test_answers_use_real_figures(client, session):
    sign_up(client)
    add_income(client, amount="30000")
    add_spend(client, session, amount="1250", payee="Swiggy", category="Food")
    reply, _ = ask(client, "What is my balance?")
    assert "₹28,750" in reply and "₹30,000" in reply and "₹1,250" in reply
    reply, _ = ask(client, "How much did I spend on food?")
    assert "₹1,250" in reply and "Food" in reply


def test_safe_to_spend_answer_matches_the_dashboard(client, session):
    sign_up(client)
    set_plan(client, budget="20000")
    sts = ledger.current_safe_to_spend(session, user_by_email(session), __import__("app.clock").clock.today_ist())
    reply, _ = ask(client, "How much can I spend today?")
    from app.services.money import format_inr
    assert format_inr(sts.daily_paise) in reply


def test_no_plan_and_no_data_are_said_plainly(client):
    sign_up(client)
    assert "can't work out" in ask(client, "How much can I spend today?")[0]
    assert "No bills" in ask(client, "Which bills are due?")[0]
    assert "not in a family" in ask(client, "How is my family doing?")[0]


def test_hindi_and_marathi_replies(client, session):
    sign_up(client)
    add_income(client, amount="10000")
    assert "आपका उपलब्ध बैलेंस ₹10,000" in ask(client, "मेरा बैलेंस कितना है?")[0]
    assert "तुमची उपलब्ध शिल्लक ₹10,000" in ask(client, "माझी शिल्लक किती आहे?")[0]


def test_spend_command_shows_a_confirm_card_and_saves_nothing(client, session):
    sign_up(client)
    reply, page = ask(client, "Spent 250 on Swiggy")
    assert "₹250" in reply and "Swiggy" in reply
    assert "Add this spend?" in page.text
    assert session.exec(select(Spend)).first() is None
    # Tapping Save posts the normal spend form.
    token = csrf_from(page.text)
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page.text.split("confirm-card")[1].split("</section>")[0]))
    fields["csrf_token"] = token
    assert client.post("/spends/new", data=fields, follow_redirects=False).status_code == 303
    spend = session.exec(select(Spend)).one()
    assert spend.amount_paise == 250_00 and spend.payee == "Swiggy"


def test_chat_is_private_and_can_be_cleared(client, other_client, session):
    sign_up(client)
    ask(client, "What is my secret balance?")
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert "secret balance" not in other_client.get("/assistant").text
    post(client, "/assistant/clear", {}, "/assistant")
    assert session.exec(select(ChatMessage)).all() == []


def test_too_many_questions_are_slowed_down(client):
    sign_up(client)
    for _ in range(20):
        ask(client, "balance")
    assert "asking very quickly" in ask(client, "balance")[0]


# ---------------------------------------------------------------- Claude only when switched on

def test_claude_is_used_only_after_opt_in_and_gets_only_facts(client, session, monkeypatch):
    calls = []

    def fake_answer(question, facts, history, language):
        calls.append((question, facts, history))
        return "From Claude: your balance is " + facts["available_balance"]
    monkeypatch.setattr(ai, "answer", fake_answer)
    monkeypatch.setattr(ai, "AI_AVAILABLE", True)
    sign_up(client)
    add_income(client, amount="5000")
    assert "From Claude" not in ask(client, "What is my balance?")[0]
    assert calls == []

    settings = ledger.get_settings(session, user_by_email(session))
    settings.ai_enabled = True
    session.add(settings)
    session.commit()
    reply, _ = ask(client, "What is my balance?")
    assert reply == "From Claude: your balance is ₹5,000"
    _, facts, history = calls[0]
    text = repr(facts)
    assert "asha@example.com" not in text and "password" not in text.lower()
    assert history and history[0][0] == "user"


def test_built_in_answer_when_claude_fails(client, session, monkeypatch):
    monkeypatch.setattr(ai, "answer", lambda *a: None)
    monkeypatch.setattr(ai, "AI_AVAILABLE", True)
    sign_up(client)
    settings = ledger.get_settings(session, user_by_email(session))
    settings.ai_enabled = True
    session.add(settings)
    session.commit()
    assert "show a balance yet" in ask(client, "What is my balance?")[0]   # built-in rules answered


def test_no_balance_from_spends_alone(client, session):
    sign_up(client)
    add_spend(client, session, amount="500")
    assert "can't show a balance yet" in ask(client, "What is my balance?")[0]
    assert "to see your balance" in client.get("/").text
