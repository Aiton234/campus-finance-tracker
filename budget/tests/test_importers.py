import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from budget.importers import (
    Categorizer,
    ParsedRow,
    merchant_key,
    parse_receipt_qr,
    parse_statement_text,
    pdf_to_text,
)
from budget.models import Category, MerchantRule, Transaction

SAMPLE_PDF = Path(__file__).parent / "fixtures" / "kaspi_sample.pdf"  # synthetic statement, no real data

TEXT = """АО «Kaspi Bank» ВЫПИСКА по Kaspi Gold
Доступно на 18.12.26   45 210,50 ₸
Дата Сумма Операция Детали
01.12.26 + 120 000,00 ₸ Пополнение С Kaspi Депозита
02.12.26 - 2 500,00 ₸ Покупка MAGNUM CASH&CARRY
03.12.2026  −  1\u00a0200,5 ₸   Покупка   YANDEX.GO
04.12.26 - 10 000,00 ₸ Переводы Айгерим А.
31.02.26 - 100,00 ₸ Покупка Bad date
05.12.26 - 0,00 ₸ Покупка Zero
"""


def test_parse_statement_text():
    rows = parse_statement_text(TEXT)
    assert [(r.date.day, r.kind, r.amount) for r in rows] == [
        (1, "income", Decimal("120000.00")),
        (2, "expense", Decimal("2500.00")),
        (3, "expense", Decimal("1200.50")),
        (4, "expense", Decimal("10000.00")),
    ]
    assert rows[1].operation == "Покупка" and rows[1].details == "MAGNUM CASH&CARRY"
    assert rows[2].date == dt.date(2026, 12, 3)


def test_parse_statement_ignores_unknown_text():
    assert parse_statement_text("hello\n12.12.26 nothing here\n") == []


def test_pdf_sample_is_parsed():
    rows = parse_statement_text(pdf_to_text(SAMPLE_PDF.read_bytes()))
    assert len(rows) == 8 and sum(r.amount for r in rows if r.kind == "expense") == Decimal("25930.00")


def test_pdf_to_text_rejects_garbage():
    with pytest.raises(ValueError):
        pdf_to_text(b"this is not a pdf")


def test_merchant_key_normalises():
    assert merchant_key("Покупка MAGNUM CASH&CARRY 123, Астана") == "magnum cash&carry астана"


def _row(details, operation="Покупка", kind="expense"):
    return ParsedRow(dt.date(2026, 12, 1), kind, Decimal("1"), operation, details)


def test_categorizer_keywords_and_operations(user):
    c = Categorizer(user)
    assert c.suggest(_row("MAGNUM CASH&CARRY")).name == "Food"
    assert c.suggest(_row("YANDEX.GO")).name == "Transport"
    assert c.suggest(_row("Аптека Europharma")).name == "Health"
    assert c.suggest(_row("Айгерим А.", operation="Переводы")).name == "Other"
    assert c.suggest(_row("ИП Ромашка")) is None
    assert c.suggest(_row("Student shop")) is None  # "dent" must not match "student"
    assert c.suggest(_row("С депозита", operation="Пополнение", kind="income")) is None


def test_categorizer_works_with_russian_category_names(db):
    from django.contrib.auth.models import User

    u = User.objects.create_user("ru")
    Category.objects.create(user=u, name="Еда")
    assert Categorizer(u).suggest(_row("Magnum")).name == "Еда"


def test_user_rule_wins_over_keywords(user):
    MerchantRule.objects.create(user=user, keyword="magnum", category=Category.objects.get(user=user, name="Other"))
    assert Categorizer(user).suggest(_row("MAGNUM CASH&CARRY")).name == "Other"


@pytest.mark.parametrize(
    ("text", "amount", "date"),
    [
        ("http://consumer.oofd.kz?i=2365298839&f=010101012345&s=3750.00&t=20261219T142530", "3750.00", dt.date(2026, 12, 19)),
        ("https://consumer.kofd.kz/?i=1&f=2&s=990,5&t=20261201T0930", "990.50", dt.date(2026, 12, 1)),
        ("t=20261205T1200&s=150.00&fn=1&i=2&fp=3&n=1", "150.00", dt.date(2026, 12, 5)),  # Russian FNS format
    ],
)
def test_parse_receipt_qr(text, amount, date):
    r = parse_receipt_qr(text)
    assert (r.amount, r.date) == (Decimal(amount), date)


@pytest.mark.parametrize("bad", ["", "hello", "https://example.com", "?s=abc&t=2026", "?s=-5&t=20261201T1000", "x" * 3000])
def test_parse_receipt_qr_rejects(bad):
    with pytest.raises(ValueError):
        parse_receipt_qr(bad)


def test_receipt_refund_flag():
    assert parse_receipt_qr("?s=10&t=20261201T1000&n=2").is_refund


# --- views ---------------------------------------------------------------------


def upload(client, content, name="statement.pdf"):
    return client.post(reverse("import_statement"), {"file": SimpleUploadedFile(name, content)})


def test_import_requires_login(client, db):
    assert client.get(reverse("import_statement")).status_code == 302


def test_import_pdf_review_and_confirm(client_in, user):
    r = upload(client_in, SAMPLE_PDF.read_bytes())
    assert r.status_code == 302 and r["Location"] == reverse("import_review")
    html = client_in.get(reverse("import_review")).content.decode()
    assert "MAGNUM" in html and "Ромашка" in html
    food = Category.objects.get(user=user, name="Food")
    preview = client_in.session["statement_import"]
    data = {f"use_{i}": "on" for i in range(8)}
    data |= {f"cat_{i}": row["suggested"] for i, row in enumerate(preview) if row["suggested"]}  # like the browser
    data["cat_7"] = food.pk  # the user fixes the unknown shop
    data.pop("use_6")  # and skips the cash withdrawal
    r = client_in.post(reverse("import_review"), data)
    assert r.status_code == 302
    assert Transaction.objects.filter(user=user).count() == 7
    assert Transaction.objects.get(note="Покупка ИП Ромашка").category == food
    assert Transaction.objects.get(note="Покупка MAGNUM CASH&CARRY").category == food
    assert MerchantRule.objects.get(user=user).keyword == "ип ромашка"  # the correction is remembered


def test_second_import_marks_duplicates_and_uses_rules(client_in, user):
    test_import_pdf_review_and_confirm(client_in, user)
    upload(client_in, SAMPLE_PDF.read_bytes())
    preview = client_in.session["statement_import"]
    assert sum(r["duplicate"] for r in preview) == 7
    food = Category.objects.get(user=user, name="Food")
    assert preview[7]["suggested"] == food.pk


def test_import_text_file_and_bad_files(client_in, user):
    assert upload(client_in, TEXT.replace("₸", "тг").replace("−", "-").encode("cp1251"), "statement.txt").status_code == 302
    r = upload(client_in, b"%PDF-1.4 broken", "x.pdf")
    assert r.status_code == 200 and "errorlist" in r.content.decode()
    r = upload(client_in, b"no operations", "x.txt")
    assert r.status_code == 200 and "errorlist" in r.content.decode()
    r = upload(client_in, b"data", "x.exe")
    assert r.status_code == 200 and "errorlist" in r.content.decode()


def test_import_rejects_too_large(client_in, user, settings):
    from budget.forms import StatementUploadForm

    r = upload(client_in, b"0" * (StatementUploadForm.MAX_SIZE + 1), "big.pdf")
    assert r.status_code == 200 and "errorlist" in r.content.decode()


def test_import_cannot_use_foreign_category(client_in, user, other):
    upload(client_in, TEXT.encode(), "s.txt")
    foreign = Category.objects.get(user=other, name="Food")
    client_in.post(reverse("import_review"), {"use_1": "on", "cat_1": foreign.pk})
    assert Transaction.objects.get(user=user).category is None


def test_import_review_without_upload_redirects(client_in):
    assert client_in.get(reverse("import_review")).status_code == 302


def test_import_cancel_clears_session(client_in, user):
    upload(client_in, TEXT.encode(), "s.txt")
    client_in.post(reverse("import_cancel"))
    assert "statement_import" not in client_in.session


def test_scan_page_and_prefill(client_in, user):
    assert client_in.get(reverse("scan_receipt")).status_code == 200
    r = client_in.post(reverse("scan_receipt"), {"qr": "http://consumer.oofd.kz?i=1&f=2&s=3750.00&t=20261201T1425"})
    assert r.status_code == 302 and "amount=3750.00" in r["Location"]
    html = client_in.get(r["Location"]).content.decode()
    assert 'value="3750.00"' in html


def test_scan_rejects_non_receipt(client_in):
    r = client_in.post(reverse("scan_receipt"), {"qr": "https://example.com"})
    assert r.status_code == 200 and "alert danger" in r.content.decode()
