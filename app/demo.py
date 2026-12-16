"""Fills the database with made-up demo data, so the app has something to show.

Run it with:  python -m app.demo

It creates two made-up people in one family:
  asha@demo.example / demo-pass-123
  ravi@demo.example / demo-pass-123

All names, shops and amounts are invented. It never touches other accounts.
If the demo people already exist, it does nothing.
"""

import random
from datetime import timedelta

from sqlmodel import Session, select

from app.auth import hash_password
from app.clock import today_ist
from app.database import engine, run_migrations
from app.models import (
    Account, Bill, BillShare, Budget, Commitment, Family, FamilyMember, Goal, Income, PayeeChoice, Spend, User,
    UserSettings,
)
from app.routes.categories import user_categories
from app.services.months import month_start, next_month_start, previous_month_start
from app.services.split import equal_split

PASSWORD = "demo-pass-123"
R = 100  # paise in a rupee

# (payee, category, lowest ₹, highest ₹, Family?)
SHOPS = [
    ("Swiggy", "Food", 150, 450, False),
    ("Annapurna Tiffin", "Food", 60, 120, False),
    ("Sharma Kirana", "Grocery", 200, 900, True),
    ("FreshMart", "Grocery", 400, 1500, True),
    ("Raju Auto", "Fare", 40, 120, False),
    ("City Metro", "Fare", 30, 60, False),
    ("StyleKart", "Shopping", 500, 2000, False),
    ("Jio Recharge", "Recharge", 299, 299, False),
    ("Care Pharmacy", "Health", 80, 600, True),
]


def make_user(session: Session, name: str, email: str) -> User:
    user = User(name=name, email=email, password_hash=hash_password(PASSWORD))
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def add_spends(session: Session, user: User, rng: random.Random, start, end, count: int) -> None:
    categories = {c.name: c.id for c in user_categories(session, user)}
    days = (end - start).days + 1
    for _ in range(count):
        payee, category, low, high, family = rng.choice(SHOPS)
        session.add(Spend(
            user_id=user.id, payee=payee, category_id=categories[category],
            amount_paise=rng.randint(low, high) * R,
            spent_on=start + timedelta(days=rng.randrange(days)),
            is_family=family and rng.random() < 0.7,
        ))


def main() -> None:
    run_migrations()
    rng = random.Random(42)  # same "random" data every time
    today = today_ist()

    with Session(engine) as session:
        if session.exec(select(User).where(User.email == "asha@demo.example")).first():
            print("Demo data is already there. Log in as asha@demo.example /", PASSWORD)
            return

        asha = make_user(session, "Asha", "asha@demo.example")
        ravi = make_user(session, "Ravi", "ravi@demo.example")

        # Spends: last month and this month so far.
        last = previous_month_start(today)
        for user in (asha, ravi):
            add_spends(session, user, rng, last, month_start(today) - timedelta(days=1), 35)
            add_spends(session, user, rng, month_start(today), today, max(3, today.day * 2))

        # Two spends "from SMS" that still need a category.
        for payee, rupees in [("Shree Stores", 1110), ("Ganesh Traders", 340)]:
            session.add(Spend(user_id=asha.id, payee=payee, amount_paise=rupees * R,
                              spent_on=today, source="sms"))

        # Monthly limits for Asha.
        cats = {c.name: c.id for c in user_categories(session, asha)}
        for name, rupees in [("Food", 5000), ("Grocery", 6000), ("Fare", 1500), ("Shopping", 2000)]:
            session.add(Budget(user_id=asha.id, category_id=cats[name], limit_paise=rupees * R))
        session.add(PayeeChoice(user_id=asha.id, payee_key="raju auto", category_id=cats["Fare"]))

        # Goals.
        session.add(Goal(user_id=asha.id, name="New phone", target_paise=30000 * R, saved_paise=4000 * R,
                         start_date=today - timedelta(days=60), target_date=today + timedelta(days=120)))
        session.add(Goal(user_id=asha.id, name="Trip home", target_paise=8000 * R, saved_paise=8000 * R,
                         start_date=today - timedelta(days=90), target_date=today + timedelta(days=10)))

        # A family with bills.
        family = Family(name="Our Home", created_by=asha.id)
        session.add(family)
        session.flush()
        for user, role in ((asha, "admin"), (ravi, "member")):
            session.add(FamilyMember(family_id=family.id, user_id=user.id, role=role))
        # (bill, amount in paise, due in days, (Asha paid?, Ravi paid?))
        for name, paise, due_in, paid in [("Electricity", 184550, 2, (False, True)),
                                          ("Rent", 18000 * R, 12, (False, False)),
                                          ("Home loan EMI", 9500 * R, -3, (True, True))]:
            bill = Bill(family_id=family.id, name=name, amount_paise=paise,
                        due_date=today + timedelta(days=due_in), created_by=asha.id)
            session.add(bill)
            session.flush()
            for user, share, is_paid in zip((asha, ravi), equal_split(bill.amount_paise, 2), paid):
                session.add(BillShare(bill_id=bill.id, user_id=user.id, share_paise=share, paid=is_paid,
                                      paid_on=today if is_paid else None))
        # Money in, a plan for Safe-to-Spend, an account, and bills & subscriptions (Asha).
        for user, rupees in ((asha, 42000), (ravi, 38000)):
            for day in (last, month_start(today)):
                session.add(Income(user_id=user.id, amount_paise=rupees * R, source="salary",
                                   payer="Acme Pvt Ltd", received_on=day))
        session.add(Account(user_id=asha.id, name="HDFC Savings", kind="bank", opening_balance_paise=12000 * R))
        session.add(UserSettings(user_id=asha.id, monthly_budget_paise=36000 * R, savings_target_paise=5000 * R))
        for name, kind, direction, rupees, freq, due_in in [
                ("Netflix", "ott", "out", 649, "monthly", 4), ("Jio recharge", "mobile", "out", 899, "quarterly", 9),
                ("Gym", "gym", "out", 1500, "monthly", 20), ("Salary", "salary", "in", 42000, "monthly", (next_month_start(today) - today).days)]:
            session.add(Commitment(user_id=asha.id, name=name, kind=kind, direction=direction,
                                   amount_paise=rupees * R, frequency=freq, next_due=today + timedelta(days=due_in)))
        session.commit()

    print("Demo data added. Log in as asha@demo.example or ravi@demo.example, password:", PASSWORD)


if __name__ == "__main__":
    main()
