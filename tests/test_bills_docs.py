"""Bills & subscriptions, bill upload and reading, document vault, calendar, statement import."""

from datetime import date, timedelta

from sqlmodel import select

from app.clock import today_ist
from app.models import Commitment, Document, Income, Spend
from app.services import bill_reader, ledger
from app.services.bill_reader import parse_bill_text, sniff_type
from app.services.statement import parse_statement
from tests.conftest import csrf_from, sign_up
from tests.test_money_in import post, set_plan
from tests.test_spends import user_by_email


def make_pdf(text_lines: list[str]) -> bytes:
    """A tiny real PDF with a text layer, like a bill downloaded from a provider's website."""
    content = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(
        f"({line.replace('(', '').replace(')', '')}) Tj T*" for line in text_lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def bill_form(name="Netflix", amount="649", kind="ott", frequency="monthly", due=None, **extra):
    return {"name": name, "provider": "", "kind": kind, "direction": "out", "amount": amount,
            "frequency": frequency, "next_due": (due or today_ist() + timedelta(days=10)).isoformat(),
            "issue_date": "", "category_id": "", "remind_days_before": "3", "account_id": "", "document_id": "",
            **extra}


# ---------------------------------------------------------------- bills

def test_add_pay_and_advance_a_monthly_bill(client, session):
    sign_up(client)
    due = date(2026, 1, 31) if today_ist() > date(2026, 1, 31) else today_ist()
    assert post(client, "/bills/new", bill_form(due=due), "/bills/new").status_code == 303
    c = session.exec(select(Commitment)).one()
    response = post(client, f"/bills/{c.id}/pay", {}, "/bills")
    assert response.status_code == 303
    session.refresh(c)
    spend = session.exec(select(Spend)).one()
    assert spend.commitment_id == c.id and spend.amount_paise == 649_00 and spend.payee == "Netflix"
    assert spend.category_id is not None   # OTT goes into Entertainment by default
    assert c.last_paid_on == today_ist()
    assert c.next_due == (date(2026, 2, 28) if due == date(2026, 1, 31) else None) or c.next_due > due


def test_one_time_bill_closes_and_cannot_be_paid_twice(client, session):
    sign_up(client)
    post(client, "/bills/new", bill_form(name="Repair", amount="1200", kind="other", frequency="once"), "/bills/new")
    c = session.exec(select(Commitment)).one()
    post(client, f"/bills/{c.id}/pay", {}, "/bills")
    post(client, f"/bills/{c.id}/pay", {}, "/bills")
    session.refresh(c)
    assert c.active is False
    assert len(session.exec(select(Spend)).all()) == 1


def test_income_date_records_income(client, session):
    sign_up(client)
    form = bill_form(name="Stipend", amount="15000", kind="stipend", direction="in")
    post(client, "/bills/new", form, "/bills/new?direction=in")
    c = session.exec(select(Commitment)).one()
    assert c.direction == "in"
    post(client, f"/bills/{c.id}/pay", {}, "/bills")
    income = session.exec(select(Income)).one()
    assert income.source == "stipend" and income.amount_paise == 15_000_00


def test_unpaid_bills_are_kept_out_of_safe_to_spend(client, session):
    sign_up(client)
    set_plan(client, budget="30000")
    user = user_by_email(session)
    before = ledger.current_safe_to_spend(session, user, today_ist())
    post(client, "/bills/new", bill_form(name="Rent", amount="12000", kind="rent", due=today_ist()), "/bills/new")
    after = ledger.current_safe_to_spend(session, user, today_ist())
    assert after.commitments_paise == before.commitments_paise + 12_000_00
    assert after.remaining_paise == before.remaining_paise - 12_000_00


def test_skip_and_delete_keep_payments(client, session):
    sign_up(client)
    post(client, "/bills/new", bill_form(due=date(2026, 12, 5) if today_ist() >= date(2026, 12, 5) else today_ist()), "/bills/new")
    c = session.exec(select(Commitment)).one()
    first_due = c.next_due
    post(client, f"/bills/{c.id}/pay", {}, "/bills")
    post(client, f"/bills/{c.id}/skip", {}, f"/bills/{c.id}/edit")
    session.refresh(c)
    assert c.next_due > first_due
    post(client, f"/bills/{c.id}/delete", {}, f"/bills/{c.id}/edit")
    assert session.exec(select(Commitment)).first() is None
    assert session.exec(select(Spend)).one().commitment_id is None


def test_other_user_cannot_see_or_pay_my_bill(client, other_client, session):
    sign_up(client)
    post(client, "/bills/new", bill_form(name="SecretEMI", kind="emi"), "/bills/new")
    c = session.exec(select(Commitment)).one()
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert "SecretEMI" not in other_client.get("/bills").text
    assert other_client.get(f"/bills/{c.id}/edit").status_code == 404
    assert post(other_client, f"/bills/{c.id}/pay", {}, "/bills").status_code == 404


def test_bill_reminder_notification_once(client, session):
    sign_up(client)
    post(client, "/bills/new", bill_form(name="Electricity", kind="electricity", due=today_ist() + timedelta(days=2)), "/bills/new")
    client.get("/")
    client.get("/")
    titles = [i["title"] for i in client.get("/api/me/notifications").json()["items"]]
    assert titles.count("Electricity is due in 2 days") == 1


# ---------------------------------------------------------------- reading bills

def test_bill_text_rules():
    fields = parse_bill_text("ACT Fibernet\nInvoice Date: 01/12/2026\nAmount Payable: ₹1,179.00\nPay by 15-12-2026")
    assert (fields.provider, fields.kind, fields.amount_paise) == ("ACT Fibernet", "internet", 1_179_00)
    assert fields.issue_date == date(2026, 12, 1) and fields.due_date == date(2026, 12, 15)
    card = parse_bill_text("Credit Card Statement\nStatement Date 03 Dec 2026\nTotal Amount Due Rs 12,450.75\nPayment Due Date 23 Dec 2026")
    assert card.kind == "credit_card" and card.amount_paise == 12_450_75 and card.due_date == date(2026, 12, 23)
    assert parse_bill_text("").found == []


def test_file_type_is_read_from_the_bytes_not_the_name():
    assert sniff_type(b"%PDF-1.7 ...") == "application/pdf"
    assert sniff_type(b"\xff\xd8\xff\xe0....") == "image/jpeg"
    assert sniff_type(PNG) == "image/png"
    assert sniff_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert sniff_type(b"MZ\x90\x00 windows program") is None
    assert sniff_type(b"<html><script>") is None


def test_upload_pdf_bill_is_read_then_checked_then_saved(client, session):
    sign_up(client)
    pdf = make_pdf(["MSEDCL Maharashtra State Electricity", "Bill Date: 05-12-2026",
                    "Total Amount Payable Rs. 1,845.50", "Due Date : 28-12-2026"])
    token = csrf_from(client.get("/bills/upload").text)
    page = client.post("/bills/upload", data={"csrf_token": token},
                       files={"file": ("bill.pdf", pdf, "application/pdf")})
    assert page.status_code == 200
    assert "Check your bill" in page.text and "Please check every field" in page.text
    assert 'value="1845.50"' in page.text and 'value="2026-12-28"' in page.text and "MSEDCL" in page.text
    doc = session.exec(select(Document)).one()
    assert doc.category == "bill" and doc.content_type == "application/pdf"
    assert session.exec(select(Commitment)).first() is None   # nothing saved before the user checks

    form = bill_form(name="Electricity bill", amount="1845.50", kind="electricity", frequency="once",
                     due=date(2026, 12, 28), provider="MSEDCL", document_id=str(doc.id))
    post(client, "/bills/new", form, "/bills/new")
    c = session.exec(select(Commitment)).one()
    assert c.document_id == doc.id and c.amount_paise == 1_845_50


def test_photo_without_ai_falls_back_to_manual(client, session):
    sign_up(client)
    token = csrf_from(client.get("/bills/upload").text)
    page = client.post("/bills/upload", data={"csrf_token": token}, files={"file": ("bill.png", PNG, "image/png")})
    assert page.status_code == 200 and "could not read this file automatically" in page.text


def test_photo_read_by_claude_only_when_user_turned_ai_on(client, session, monkeypatch):
    from app.services import ai
    calls = []

    def fake_read(data, content_type):
        calls.append(content_type)
        return ai.BillExtraction(provider="Jio", bill_name="Mobile bill", amount_rupees="399",
                                 issue_date="", due_date="2026-12-30", kind="mobile", already_paid=False)
    monkeypatch.setattr(ai, "read_bill", fake_read)
    monkeypatch.setattr(ai, "AI_AVAILABLE", True)
    sign_up(client)
    token = csrf_from(client.get("/bills/upload").text)
    client.post("/bills/upload", data={"csrf_token": token}, files={"file": ("a.png", PNG, "image/png")})
    assert calls == []                       # AI is off by default: nothing sent

    settings = ledger.get_settings(session, user_by_email(session))
    settings.ai_enabled = True
    session.add(settings)
    session.commit()
    token = csrf_from(client.get("/bills/upload").text)
    page = client.post("/bills/upload", data={"csrf_token": token}, files={"file": ("a.png", PNG, "image/png")})
    assert calls == ["image/png"]
    assert "Read by Claude AI" in page.text and 'value="399"' in page.text


def test_claude_values_are_checked_again():
    from app.services import ai
    fields = bill_reader.from_ai(ai.BillExtraction(provider="X", bill_name="", amount_rupees="12,34.5.6",
                                                   issue_date="not a date", due_date="2026-02-30", kind="other",
                                                   already_paid=False))
    assert fields.amount_paise is None and fields.due_date is None and fields.name == "Bill"


def test_upload_rejects_programs_and_big_files(client, monkeypatch):
    sign_up(client)
    token = csrf_from(client.get("/bills/upload").text)
    bad = client.post("/bills/upload", data={"csrf_token": token},
                      files={"file": ("bill.pdf", b"MZ\x90\x00 evil", "application/pdf")})
    assert bad.status_code == 400 and "can be uploaded" in bad.text
    import app.uploads
    monkeypatch.setattr(app.uploads, "MAX_UPLOAD_BYTES", 100)
    big = client.post("/bills/upload", data={"csrf_token": token},
                      files={"file": ("bill.pdf", b"%PDF-" + b"x" * 200, "application/pdf")})
    assert big.status_code == 400 and "too big" in big.text


# ---------------------------------------------------------------- document vault

def upload_doc(client, title="Health policy", category="insurance", data=None, name="policy.pdf"):
    token = csrf_from(client.get("/documents").text)
    return client.post("/documents", data={"csrf_token": token, "title": title, "category": category, "note": "Star"},
                       files={"file": (name, data or make_pdf(["Policy"]), "application/pdf")}, follow_redirects=False)


def test_vault_upload_search_preview_and_delete(client, session):
    sign_up(client)
    assert upload_doc(client).status_code == 303
    upload_doc(client, title="Rent receipt", category="receipt")
    assert "Health policy" in client.get("/documents?q=health").text
    assert "Rent receipt" not in client.get("/documents?q=health").text
    assert "Rent receipt" in client.get("/documents?category=receipt").text
    doc = session.exec(select(Document).where(Document.title == "Health policy")).one()
    file = client.get(f"/documents/{doc.id}/file")
    assert file.status_code == 200 and file.content.startswith(b"%PDF")
    assert file.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in file.headers["cache-control"]
    post(client, f"/documents/{doc.id}/delete", {}, f"/documents/{doc.id}")
    assert session.get(Document, doc.id) is None


def test_documents_are_private(client, other_client, session):
    sign_up(client)
    upload_doc(client, title="SecretPolicy")
    doc = session.exec(select(Document)).one()
    sign_up(other_client, name="Ravi", email="ravi@example.com")
    assert "SecretPolicy" not in other_client.get("/documents").text
    assert other_client.get(f"/documents/{doc.id}").status_code == 404
    assert other_client.get(f"/documents/{doc.id}/file").status_code == 404
    client2 = other_client
    token = csrf_from(client2.get("/documents").text)
    assert client2.post(f"/documents/{doc.id}/delete", data={"csrf_token": token}).status_code == 404
    # Logged out: no file.
    post(client, "/logout", {}, "/")
    assert client.get(f"/documents/{doc.id}/file", follow_redirects=False).status_code == 303


def test_upload_name_is_cleaned(client, session):
    sign_up(client)
    upload_doc(client, title="", name="../../etc/<script>bill.pdf")
    doc = session.exec(select(Document)).one()
    assert "/" not in doc.original_name and "<" not in doc.original_name


# ---------------------------------------------------------------- calendar

def test_calendar_shows_bills_income_and_goals(client, session):
    sign_up(client)
    due = today_ist().replace(day=min(today_ist().day + 1, 28)) if today_ist().day < 28 else today_ist()
    post(client, "/bills/new", bill_form(name="Gym", kind="gym", due=due), "/bills/new")
    post(client, "/bills/new", bill_form(name="Salary", kind="salary", direction="in", due=due), "/bills/new?direction=in")
    page = client.get("/calendar").text
    assert "Gym" in page and "Salary" in page and "Money in" in page


# ---------------------------------------------------------------- statement import

STATEMENT = """Account statement for 1234
Txn Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance
{d1},UPI/DR/1234/SWIGGY/YESB/swiggy@ybl/Pay,450.00,,10000
{d2},NEFT CR ACME PVT LTD SALARY,,45000.00,10450
{d2},UPI/CR/99/REFUND MYNTRA/ICIC/x@y,,299.00,
{d3},Transfer to own account SELF,5000.00,,
"""


def statement_text():
    t = today_ist()
    fmt = lambda d: d.strftime("%d/%m/%y")
    return STATEMENT.format(d1=fmt(t), d2=fmt(t - timedelta(days=1)), d3=fmt(t - timedelta(days=2)))


def test_statement_parser():
    rows, error = parse_statement(statement_text())
    assert error is None
    assert [(r.payee, r.kind) for r in rows] == [("SWIGGY", "spend"), ("ACME PVT LTD SALARY", "income"),
                                                  ("REFUND MYNTRA", "refund"), ("own account SELF", "transfer")]
    assert parse_statement("just,some\nrandom,text")[1] is not None


def test_import_preview_then_save_skips_transfers_and_repeats(client, session):
    sign_up(client)
    from tests.test_spends import add_spend
    add_spend(client, session, amount="450", payee="Swiggy")    # already recorded by hand
    token = csrf_from(client.get("/import").text)
    page = client.post("/import", data={"csrf_token": token},
                       files={"file": ("statement.csv", statement_text().encode(), "text/csv")})
    assert page.status_code == 200 and "Looks already recorded" in page.text
    assert session.exec(select(Income)).first() is None          # nothing saved yet

    # Submit the preview as the browser would: the ticked boxes only.
    import re
    token = csrf_from(page.text)
    data = {"csrf_token": token, "count": re.search(r'name="count" value="(\d+)"', page.text).group(1)}
    for name, value in re.findall(r'<input type="hidden" name="((?:day|amount)_\d+)" value="([^"]*)"', page.text):
        data[name] = value
    for name, value in re.findall(r'name="(payee_\d+)" value="([^"]*)"', page.text):
        data[name] = value
    for i in re.findall(r'name="include_(\d+)" checked', page.text):
        data[f"include_{i}"] = "on"
    for name, value in re.findall(r'<select name="(kind_\d+)"[^>]*>(?:(?!</select>).)*?<option value="(\w+)" selected', page.text, re.S):
        data[name] = value
    done = client.post("/import/confirm", data=data)
    assert "Saved 2 transactions" in done.text
    assert len(session.exec(select(Spend)).all()) == 1           # the Swiggy repeat was not saved again
    incomes = {i.source: i.amount_paise for i in session.exec(select(Income)).all()}
    assert incomes == {"other": 45_000_00, "refund": 299_00}
