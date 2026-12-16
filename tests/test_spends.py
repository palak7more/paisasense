from datetime import timedelta

from sqlmodel import select

from app.clock import today_ist
from app.models import Category, Spend, User
from app.routes.categories import STARTING_CATEGORIES
from tests.conftest import csrf_from, sign_up


# ---------------------------------------------------------------- helpers

def user_by_email(session, email="asha@example.com"):
    return session.exec(select(User).where(User.email == email)).one()


def category_id(session, name, email="asha@example.com"):
    user = user_by_email(session, email)
    return session.exec(
        select(Category).where(Category.user_id == user.id, Category.name == name)
    ).one().id


def add_spend(client, session, amount="250", payee="Swiggy", category="Food", kind="personal",
              spent_on=None, note="", email="asha@example.com"):
    token = csrf_from(client.get("/spends/new").text)  # also creates the starting categories
    return client.post("/spends/new", data={
        "amount": amount, "payee": payee, "category_id": category_id(session, category, email),
        "spent_on": (spent_on or today_ist()).isoformat(), "note": note, "kind": kind,
        "csrf_token": token,
    }, follow_redirects=False)


def only_spend(session):
    return session.exec(select(Spend)).one()


# ---------------------------------------------------------------- categories

def test_new_user_gets_the_starting_categories(client, session):
    sign_up(client)
    page = client.get("/categories")
    for name in STARTING_CATEGORIES:
        assert name in page.text
    user = user_by_email(session)
    assert len(session.exec(select(Category).where(Category.user_id == user.id)).all()) == len(STARTING_CATEGORIES)


def test_add_own_category(client):
    sign_up(client)
    token = csrf_from(client.get("/categories").text)
    client.post("/categories", data={"name": "Education", "csrf_token": token})
    assert "Education" in client.get("/categories").text
    assert "Education" in client.get("/spends/new").text


def test_duplicate_category_is_rejected(client):
    sign_up(client)
    token = csrf_from(client.get("/categories").text)
    response = client.post("/categories", data={"name": "food", "csrf_token": token})
    assert response.status_code == 400
    assert "already have a category" in response.text


# ---------------------------------------------------------------- add / list / edit / delete

def test_add_spend_saves_whole_paise_and_is_personal_by_default(client, session):
    sign_up(client)
    response = add_spend(client, session, amount="1,110.50", payee="Shree Stores", category="Grocery")
    assert response.status_code == 303

    spend = only_spend(session)
    assert spend.amount_paise == 111050
    assert isinstance(spend.amount_paise, int)
    assert spend.payee == "Shree Stores"
    assert spend.is_family is False
    assert spend.spent_on == today_ist()


def test_spend_can_be_marked_family(client, session):
    sign_up(client)
    add_spend(client, session, kind="family")
    assert only_spend(session).is_family is True


def test_missing_kind_means_personal(client, session):
    sign_up(client)
    token = csrf_from(client.get("/spends/new").text)
    client.post("/spends/new", data={
        "amount": "100", "payee": "X", "category_id": category_id(session, "Food"),
        "spent_on": today_ist().isoformat(), "csrf_token": token,
    })
    assert only_spend(session).is_family is False


def test_add_spend_shows_errors(client, session):
    sign_up(client)
    token = csrf_from(client.get("/spends/new").text)
    tomorrow = today_ist() + timedelta(days=1)
    response = client.post("/spends/new", data={
        "amount": "abc", "payee": " ", "category_id": "", "spent_on": tomorrow.isoformat(),
        "note": "", "kind": "personal", "csrf_token": token,
    })
    assert response.status_code == 400
    assert "Amount must be a number" in response.text
    assert "Please enter who you paid." in response.text
    assert "Please choose a category." in response.text
    assert "cannot be in the future" in response.text
    assert session.exec(select(Spend)).first() is None


def test_spend_appears_in_list_and_dashboard(client, session):
    sign_up(client)
    add_spend(client, session, amount="150000", payee="Landlord", category="Bills")
    add_spend(client, session, amount="250", payee="Swiggy", category="Food")

    spends_page = client.get("/spends").text
    assert "Landlord" in spends_page and "Swiggy" in spends_page
    assert "₹1,50,250" in spends_page  # month total with Indian commas

    home = client.get("/").text
    assert "₹1,50,250" in home
    assert "Bills" in home and "Landlord" in home  # highest category and payee


def test_edit_spend(client, session):
    sign_up(client)
    add_spend(client, session)
    spend_id = only_spend(session).id

    page = client.get(f"/spends/{spend_id}/edit")
    assert 'value="250"' in page.text
    response = client.post(f"/spends/{spend_id}/edit", data={
        "amount": "300.75", "payee": "Zomato", "category_id": category_id(session, "Food"),
        "spent_on": today_ist().isoformat(), "note": "dinner", "kind": "family",
        "csrf_token": csrf_from(page.text),
    }, follow_redirects=False)
    assert response.status_code == 303

    session.expire_all()
    spend = only_spend(session)
    assert (spend.amount_paise, spend.payee, spend.note, spend.is_family) == (30075, "Zomato", "dinner", True)


def test_delete_spend(client, session):
    sign_up(client)
    add_spend(client, session)
    spend_id = only_spend(session).id
    token = csrf_from(client.get(f"/spends/{spend_id}/edit").text)
    response = client.post(f"/spends/{spend_id}/delete", data={"csrf_token": token}, follow_redirects=False)
    assert response.status_code == 303
    assert session.exec(select(Spend)).first() is None


def test_list_shows_only_the_chosen_month(client, session):
    sign_up(client)
    last_month = today_ist().replace(day=1) - timedelta(days=1)
    add_spend(client, session, payee="OldShop", spent_on=last_month)
    add_spend(client, session, payee="NewShop")

    this_month = client.get("/spends").text
    assert "NewShop" in this_month and "OldShop" not in this_month
    older = client.get(f"/spends?month={last_month:%Y-%m}").text
    assert "OldShop" in older and "NewShop" not in older


def test_spend_pages_need_login(client):
    for url in ["/spends", "/spends/new", "/spends/1/edit", "/categories"]:
        response = client.get(url, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_spend_forms_need_csrf_token(client, session):
    sign_up(client)
    client.get("/spends/new")
    response = client.post("/spends/new", data={
        "amount": "100", "payee": "X", "category_id": category_id(session, "Food"),
        "spent_on": today_ist().isoformat(), "kind": "personal",
    })
    assert response.status_code == 403


# ---------------------------------------------------------------- privacy between users

def test_other_user_cannot_see_edit_or_delete_my_spend(client, other_client, session):
    sign_up(client)
    add_spend(client, session, payee="SecretShop", kind="family")  # even a family-marked one
    spend_id = only_spend(session).id

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    token = csrf_from(other_client.get("/spends/new").text)

    assert "SecretShop" not in other_client.get("/").text
    assert "SecretShop" not in other_client.get("/spends").text
    assert other_client.get(f"/spends/{spend_id}/edit").status_code == 404

    edit = other_client.post(f"/spends/{spend_id}/edit", data={
        "amount": "1", "payee": "Hacked", "category_id": category_id(session, "Food", "ravi@example.com"),
        "spent_on": today_ist().isoformat(), "note": "", "kind": "personal", "csrf_token": token,
    })
    assert edit.status_code == 404

    delete = other_client.post(f"/spends/{spend_id}/delete", data={"csrf_token": token})
    assert delete.status_code == 404

    session.expire_all()
    spend = only_spend(session)
    assert spend.payee == "SecretShop" and spend.amount_paise == 25000


def test_cannot_use_another_users_category(client, other_client, session):
    sign_up(client)
    client.get("/spends/new")
    ashas_food = category_id(session, "Food")

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    token = csrf_from(other_client.get("/spends/new").text)
    response = other_client.post("/spends/new", data={
        "amount": "100", "payee": "X", "category_id": ashas_food,
        "spent_on": today_ist().isoformat(), "note": "", "kind": "personal", "csrf_token": token,
    })
    assert response.status_code == 400
    assert "Please choose a category." in response.text


def test_categories_are_per_user(client, other_client):
    sign_up(client)
    token = csrf_from(client.get("/categories").text)
    client.post("/categories", data={"name": "Asha Only", "csrf_token": token})

    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert "Asha Only" not in other_client.get("/categories").text
    assert "Asha Only" not in other_client.get("/spends/new").text
