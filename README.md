# PaisaSense

[![Tests](https://github.com/palak7more/paisasense/actions/workflows/tests.yml/badge.svg)](https://github.com/palak7more/paisasense/actions/workflows/tests.yml)

A money app for one person and their family in India. It records spends, shows where the money goes, warns before you overspend, and helps a family manage bills and savings goals.

Built with Python, FastAPI, SQLModel, SQLite, Jinja2 pages, plain CSS and a little plain JavaScript.

## Screenshots

Made with the made-up demo data (`python -m app.demo`).

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/home.png" width="250" alt="Personal dashboard: this month's spending, a limit-crossed alert and nudges"><br><b>Home</b></td>
    <td align="center"><img src="docs/screenshots/add.png" width="250" alt="Add spend: amount, category tiles, Personal or Family"><br><b>Add spend</b></td>
    <td align="center"><img src="docs/screenshots/goals.png" width="250" alt="Savings goals with progress and the amount to save each day"><br><b>Goals</b></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/family.png" width="250" alt="Family dashboard: total family spending, members and shared bills"><br><b>Family</b></td>
    <td align="center"><img src="docs/screenshots/login.png" width="250" alt="Log in page"><br><b>Log in</b></td>
    <td></td>
  </tr>
</table>

On a laptop the dashboard uses two columns:

<img src="docs/screenshots/dashboard-laptop.png" alt="Dashboard on a laptop: spending chart, category donut, limits and recent spends">

## Run it

You need Python 3.11 or newer.

```
python -m venv venv
venv\Scripts\activate            (on Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env           (on Mac/Linux: cp .env.example .env)
```

Open `.env` and set `SECRET_KEY` to a long random value:

```
python -c "import secrets; print(secrets.token_hex(32))"
```

Then start the app and open http://127.0.0.1:8000

```
uvicorn app.main:app --reload
```

### Demo data

```
python -m app.demo
```

This adds two made-up people in one family, with spends, limits, goals and bills. Log in as `asha@demo.example` or `ravi@demo.example`, password `demo-pass-123`. All names, shops and amounts are invented.

### Tests

```
python -m pytest
```

GitHub runs the same tests automatically on every push and pull request, on Python 3.11 and 3.14, and once more on a real PostgreSQL database (`.github/workflows/tests.yml`).

To run them on your own PostgreSQL, set `TEST_DATABASE_URL` to an empty test database first. The tests delete everything in it.

### Changing the database (migrations)

Tables are created and changed only by Alembic migrations in `migrations/versions/`. The app applies any new ones when it starts, so you never delete the database to change it.

After changing a table in `app/models.py`:

```
alembic revision --autogenerate -m "add phone number to user"
```

Read the new file in `migrations/versions/` to check it, then restart the app (or run `alembic upgrade head`). `alembic downgrade -1` undoes the last migration. A test fails if a model changes without a migration.

## Put it online (demo)

The app can run on **Vercel** or **Render** (`render.yaml`). Both need a PostgreSQL database, because the app's server has no lasting disk for a SQLite file. Nothing goes online until you connect the repository yourself.

### Vercel

Vercel finds `app` in `app/main.py` by itself and runs it as a serverless function, so no Vercel config file is needed. When it runs there (`VERCEL=1`), the app prepares the database as it loads.

1. Sign in to [Vercel](https://vercel.com) with GitHub.
2. **Add New > Project**, import this repository, but do not deploy yet.
3. Add a database: **Storage > Create Database > Neon (Postgres)**, free plan, and connect it to the project. This sets `DATABASE_URL` for you.
4. In **Settings > Environment Variables** add:
   - `SECRET_KEY`: a long random value, e.g. from `python -c "import secrets; print(secrets.token_urlsafe(32))"`
   - `DEMO_MODE`: `true` (adds the made-up demo users)
5. **Deploy**. Tables are made by the migrations when the app first starts.
   Settings added later only apply after **Deployments > ⋯ > Redeploy**.

On Vercel, the login limits are kept per running copy of the app, so they are weaker than on one server.

### Render

1. Sign in to [Render](https://render.com) with GitHub.
2. Choose **New > Blueprint**, pick this repository and click **Apply**. Render makes the database and `SECRET_KEY` for you.

The free plan sleeps after about 15 minutes with no visits, so the next visit takes up to a minute.

### For both

With `DEMO_MODE=true` the login page shows the demo login: `asha@demo.example` / `demo-pass-123`.

- Free databases have no backups and may be deleted after a while.
- Anyone with the link can sign in as the demo user. **Never enter real spends or bank messages in the demo.**

Before using it for real: set `DEMO_MODE` to `false`, use a paid database with backups, and remove the demo users.

## What it does

| Screen | What you can do |
|---|---|
| Home | **Safe-to-Spend** for today (see the maths below), balance, income and spending this month, bills coming up in 7 days, goals, a bar per category against its limit, warnings and up to 3 nudges. After you record a payment it shows "₹X paid to Y" with your new Safe-to-Spend |
| Talk to PaisaSense | Ask about your balance, safe daily spend, categories, bills, goals, income, family spending, last month or a month-end estimate, in English, Hindi or Marathi, by typing or by voice. Say "Spent 250 on Swiggy" or "Swiggy pe 250 kharch kiye" to get a spend to check and save. Replies can be read aloud |
| Money: Spends, Income, Daily | Spends with account, status (completed or failed), Personal or Family, and an equal split with family members. Duplicate check before saving. Refunds. Income from salary, stipend, pocket money, freelance and more. A day-by-day view |
| Accounts | Bank, cash and wallet balances: opening balance + income − spends ± transfers between your own accounts (transfers are not spending) |
| Bills & subscriptions | Rent, EMI, electricity, mobile, OTT and income dates, with reminders, "Paid" (records the spend and moves to the next due date) and "Skip". Upload a bill photo or PDF: the details are read, you check them, then save |
| Calendar | Bills, income dates and goal deadlines for a month |
| Insights | Month-end estimate, income vs spending for 6 months, this month vs last, financial health score, payments that look like subscriptions, who you pay most |
| Budgets, Goals | A monthly limit for each category. Savings goals with deposits and withdrawals, and an emergency fund preset |
| Family | Roles (admin, member, contributor, viewer). Shared bills, family goals, who paid and who owes, settle up, monthly family report you can print |
| Documents | A private vault for bills, receipts, insurance, warranty and tax papers, with search |
| Import | Upload a bank statement CSV, check the rows, save. Repeats and transfers are unticked |
| Notifications | Payment confirmations, bill reminders, budget and safety alerts. Each can be turned off in Settings. Shown in the browser while the app is open |
| Money safety | Check a message for scam warning signs, your safety alerts, large, new and failed payments, and UPI safety tips |
| Settings | Monthly budget, savings to set aside, month start day, large-payment amount, language, AI on or off, notification choices |
| SMS | Make or delete your personal token for the SMS reader |

## How the code is organised

```
app/
  main.py          starts the app, session cookie, error pages
  config.py        reads settings from .env
  database.py      database connection (DATABASE_URL), runs migrations
  models.py        database tables
  auth.py          sign up, log in, log out, password hashing
  csrf.py          CSRF protection for forms
  clock.py         "today" in Asia/Kolkata time
  rate_limit.py    limits repeated requests
  templating.py    page rendering, the ₹ formatting filter
  demo.py          made-up demo data
  forms.py         shared form checks (dates, amounts, text, own account)
  uploads.py       reads an uploaded file safely (size limit, real file type)
  routes/          one file per area: dashboard, spends, money (income, accounts, transfers), bills,
                   documents, importer, insights, assistant, safety, settings, categories, budgets,
                   goals, sms, family
  services/        the maths and rules, as plain functions:
    money.py         typed amounts to paise, paise to "₹1,50,000"
    months.py        month boundaries
    summary.py       dashboard totals, highest category and payee
    budget.py        overspend warnings
    goals.py         daily amount for savings goals
    split.py         splitting bills so shares add up exactly
    sms_parser.py    reading bank SMS, choosing a category
    nudges.py        the rule-based nudges on Home
    safe_to_spend.py Safe-to-Spend for today
    schedule.py      next due dates for monthly, quarterly, yearly bills
    ledger.py        balances, income, what is due, family shares, settings
    alerts.py        notifications (never twice for the same thing)
    insights.py      forecast, comparisons, health score, subscriptions, recipients
    assistant.py     Talk to PaisaSense: facts, built-in answers, "Spent 250 on Swiggy"
    ai.py            Claude (optional): grounded answers and reading bill photos
    bill_reader.py   bill details from PDF text
    statement.py     bank statement CSV
    safety.py        scam warning signs in a message
  templates/       Jinja2 pages
  static/          CSS and JavaScript
migrations/        Alembic database migrations
tests/             pytest tests, one file per area
```

Routes deal with the web: reading forms, checking who you are, saving to the database. All calculations are in `services/` as plain functions, so they are tested without a server.

## The maths

### Safe-to-Spend (`services/safe_to_spend.py`)

- plan = your monthly budget, or the income recorded this period if there is no budget
- usable = plan − savings to set aside − bills and family shares still due this period
- per day = (usable − spent before today) / days left including today, rounded down to the rupee
- left today = per day − spent today

Example (tested): ₹7,000 usable with 20 days left gives ₹350 a day. Spends that failed never count. If the plan is already used up it says so instead of showing a number.

### Month-end estimate (`services/insights.py`)

estimate = spent so far + your usual daily spending (last 60 days, bills left out) × days left + bills still due. With less than 14 days of history it is marked rough. It is always labelled "Estimate" and never stored as a spend.

### Overspend warning (`services/budget.py`)

- daily pace = spent so far / days passed, counting today
- money left = limit − spent
- safe daily amount = money left / days left after today
- expected month total = daily pace × days in the month

It warns when the expected total is above the limit, and warns more strongly once the limit is crossed. There is no pace warning in the first 3 days of the month unless the limit is crossed. On the last day there are no days left, so the safe daily amount is not worked out (no division by zero).

Example (tested): limit ₹5,000, spent ₹3,000, day 10 of 30. Money left ₹2,000, 20 days left, safe daily amount ₹100, expected total ₹9,000, and the money runs out on day 17.
> Slow down. ₹2,000 left for 20 days, so keep it under ₹100 a day.

### Goals (`services/goals.py`)

needed per day = (target − saved) / days until the target date, rounded **up** to the next rupee. It is worked out again from today every time, so missed days raise the daily amount. A goal that is reached, due today, or past its date is handled separately.

Example (tested): ₹30,000 from 15 Dec 2026 to 1 Jul 2027 is 198 days, so ₹152 a day.

### Family shares (`services/split.py`)

An equal split gives the leftover paise one each to the first people, so ₹100 between 3 people is ₹33.34 + ₹33.33 + ₹33.33 = exactly ₹100. Custom shares must add up exactly to the bill or the bill is not saved.

### SMS reader (`services/sms_parser.py`, `routes/sms.py`)

`POST /api/sms` with `{"text": "..."}` and the header `Authorization: Bearer <your token>`.

1. Ignores OTPs, payment requests and future debits. Refunds and money received are saved as income; failed payments are saved as failed and never counted.
2. Finds the amount, payee and date.
3. Picks a category: your past choice for that payee, then built-in shop rules, then "Needs a category".
4. The same message twice is saved once. Messages over 600 characters are refused, and each address may send at most 20 requests a minute.

Answers: `{"status": "saved", ...}`, `"refund_saved"`, `"income_saved"`, `"failed_saved"`, `{"status": "ignored", "reason": "otp"}` or `{"status": "duplicate"}`.

PaisaSense cannot read your SMS or UPI apps by itself. This works only with an SMS-forwarding app you install on Android.

### Talk to PaisaSense (`services/assistant.py`, `services/ai.py`)

Every answer starts from a snapshot of your own figures, all worked out by `services/`. With no AI key, built-in rules spot what you asked (English, Hinglish, Hindi or Marathi) and fill a sentence with those figures. If the server has `ANTHROPIC_API_KEY` **and** you turn on AI in Settings (off by default), Claude writes the reply, but it is given only the already-formatted figures and told never to calculate or invent anything. If Claude fails, the built-in answer is used. Your email and password are never sent. "Spent 250 on Swiggy" never saves by itself: you get a card to check and tap Save. Voice uses your browser's speech recognition (Chrome, Edge, Android) and reading aloud uses its speech voice.

### Nudges (`services/nudges.py`)

At most 3 nudges, most urgent first: a category over its limit, a family bill due within 3 days with your share, a category on pace to go over, a goal that is behind with the new daily amount, and good news such as spending less on food than by this day last month. It is all plain rules and needs no AI key.

## Rules that must never be broken, and how each is kept

| Rule | How it is kept | Tested in |
|---|---|---|
| Money is whole paise, never floats. Shown as ₹ with Indian commas | Every money column is `int`. `parse_rupees` reads typed amounts with whole-number maths only. `format_inr` gives "₹1,50,000" and every template uses the `inr` filter | `test_money.py`, `test_rules.py` (checks every `_paise` column is `int`, and that `services/` has no `/`, `float()` or float numbers) |
| Every spend is Personal by default. Only its owner can see it | `Spend.is_family` defaults to `False`. The form starts on Personal and only the exact value "family" changes it. SMS spends are always Personal | `test_rules.py`, `test_spends.py` |
| A spend shows on the family dashboard only when its owner marks it Family | `family_spends_in_month` selects only `is_family == True` spends of members | `test_family.py` |
| The server checks ownership or family membership on every request | Every lookup goes through a check: `own_spend`, `own_goal`, `own_category`, `require_family`, `family_bill`. Someone else's record answers 404, so its existence is not revealed | `test_family.py` walks **every** GET page as another family member and checks no personal spend appears. Edits, deletes and categorising are refused too |
| Passwords hashed with a well-known library. Secure, HTTP-only session cookies. CSRF on forms | Argon2 (`argon2-cffi`). Sessions are kept on the server (`UserSession` table, storing only a hash of the session id), so logging out really ends the session, even for a copied cookie. The cookie is signed, HttpOnly, Secure and SameSite=Lax, and a fresh session starts at login. Every form carries a CSRF token checked on the server | `test_auth.py`; `test_rules.py` posts to **every** form address without a token and expects 403 |
| Never store a full SMS | Only amount, payee, date and source are saved. Repeats are spotted with a keyed one-way hash (HMAC) that cannot be turned back into text. The text is never logged | `test_sms_api.py` looks through every saved column for the message |
| Normal code does all the maths. AI never calculates | Every amount comes from `services/`. Claude is optional, off for each user until they turn it on, and only gets figures already formatted, with instructions to quote them and not calculate. Values Claude reads from a bill are checked again and shown for the user to confirm | `test_assistant.py`, `test_bills_docs.py` |
| Uploads are private and safe | The file type is read from the file's first bytes (PDF, JPEG, PNG, WebP only), with a size limit. Files are served only to their owner, with `nosniff`, no caching and a strict Content-Security-Policy | `test_bills_docs.py` |
| Predictions are never mixed with records | Forecasts are worked out when the page opens and labelled "Estimate"; nothing predicted is saved | `test_family_plus.py` |
| Asia/Kolkata time zone | All "today" and "now" values come from `clock.py`, which uses Asia/Kolkata | — |

Also: logging in is limited to 5 tries a minute per email and 20 a minute per IP address; personal API tokens are random and stored only as a SHA-256 hash; the app refuses to start without a real `SECRET_KEY`; browser errors show a friendly page with no internal details, while the API answers in JSON.

## Not built (on purpose)

Android app, location suggestions, real payments, linking bank accounts (this needs an RBI Account Aggregator licence), OCR for photos without AI (photos are read only by Claude when AI is on; otherwise you type the details), push notifications when the app is closed (needs a push service with VAPID keys), and guaranteed fraud detection (the safety checker looks for common warning signs only). (Putting it online is only for a demo, above.)

## Good to know

- Rate limits are kept in memory, so they reset when the server restarts and would not be shared across several servers.
