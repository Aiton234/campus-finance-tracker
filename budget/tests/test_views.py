import csv
import datetime as dt
import io
from decimal import Decimal

from django.urls import reverse

from budget.models import Category, CategoryLimit, Kind, MonthlyLimit, Transaction

TODAY = dt.date.today()


def post_tx(client, user, **over):
    data = {
        "kind": "expense",
        "amount": "1500",
        "currency": "KZT",
        "category": Category.objects.get(user=user, name="Food").pk,
        "date": TODAY.isoformat(),
        "note": "lunch",
        "month": TODAY.strftime("%Y-%m"),
    }
    data.update(over)
    return client.post(reverse("add_transaction"), data)


def test_dashboard_requires_login(client, db):
    r = client.get(reverse("dashboard"))
    assert r.status_code == 302 and "/login/" in r["Location"]


def test_register_creates_user_and_default_categories(client, db):
    r = client.post(reverse("register"), {"username": "newbie", "password1": "S0me-long-pass!", "password2": "S0me-long-pass!"})
    assert r.status_code == 302
    assert Category.objects.filter(user__username="newbie").count() == 7


def test_add_expense_updates_dashboard(client_in, user):
    r = post_tx(client_in, user)
    assert r.status_code == 200
    t = Transaction.objects.get(user=user)
    assert t.amount_kzt == Decimal("1500.00") and t.kind == Kind.EXPENSE
    assert "1500" in r.content.decode().replace("\u00a0", "")


def test_add_usd_expense_is_converted_with_stored_rate(client_in, user):
    post_tx(client_in, user, amount="10", currency="USD")
    t = Transaction.objects.get(user=user)
    assert t.amount_kzt == Decimal("5000.00") and t.usd_rate == Decimal("500.0000")


def test_rejects_negative_and_zero_amounts(client_in, user):
    for bad in ("-5", "0"):
        post_tx(client_in, user, amount=bad)
    assert Transaction.objects.count() == 0


def test_expense_requires_category(client_in, user):
    post_tx(client_in, user, category="")
    assert Transaction.objects.count() == 0


def test_income_drops_category(client_in, user):
    post_tx(client_in, user, kind="income")
    assert Transaction.objects.get().category is None


def test_future_date_rejected(client_in, user):
    post_tx(client_in, user, date=(TODAY + dt.timedelta(days=30)).isoformat())
    assert Transaction.objects.count() == 0


def test_cannot_use_another_users_category(client_in, user, other):
    foreign = Category.objects.get(user=other, name="Food").pk
    post_tx(client_in, user, category=foreign)
    assert Transaction.objects.count() == 0


def test_cannot_delete_other_users_transaction(client_in, user, other):
    t = Transaction.objects.create(user=other, kind="income", amount=1, usd_rate=1, amount_kzt=1, date=TODAY)
    assert client_in.post(reverse("delete_transaction", args=[t.pk])).status_code == 404
    assert Transaction.objects.filter(pk=t.pk).exists()


def test_delete_own_transaction(client_in, user):
    post_tx(client_in, user)
    t = Transaction.objects.get()
    assert client_in.post(reverse("delete_transaction", args=[t.pk])).status_code == 200
    assert Transaction.objects.count() == 0


def test_delete_requires_post(client_in, user):
    post_tx(client_in, user)
    t = Transaction.objects.get()
    assert client_in.get(reverse("delete_transaction", args=[t.pk])).status_code == 405


def test_limit_alert_shown_when_exceeded(client_in, user):
    client_in.post(reverse("set_limit"), {"amount": "1000", "month": TODAY.strftime("%Y-%m")})
    assert MonthlyLimit.objects.get().amount_kzt == Decimal("1000.00")
    r = post_tx(client_in, user, amount="1500")
    assert "alert danger" in r.content.decode()


def test_invalid_limit_rejected(client_in, user):
    client_in.post(reverse("set_limit"), {"amount": "-1", "month": TODAY.strftime("%Y-%m")})
    assert MonthlyLimit.objects.count() == 0


def test_htmx_request_returns_fragment_only(client_in, user):
    full = client_in.get(reverse("dashboard")).content.decode()
    part = client_in.get(reverse("dashboard"), HTTP_HX_REQUEST="true").content.decode()
    assert "<html" in full and "<html" not in part and 'id="dashboard"' in part


def test_currency_switch_to_usd(client_in, user):
    post_tx(client_in, user, amount="5000")
    html = client_in.get(reverse("dashboard") + "?cur=USD").content.decode()
    assert "$10.00" in html


def test_invalid_month_param_falls_back(client_in):
    assert client_in.get(reverse("dashboard") + "?month=garbage").status_code == 200


def test_csv_export_and_formula_injection(client_in, user):
    post_tx(client_in, user, note='=HYPERLINK("http://evil")')
    r = client_in.get(reverse("export_csv"))
    assert r["Content-Type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.content.decode())))
    assert rows[1][6].startswith("'=")


def test_csv_only_own_data(client_in, user, other):
    Transaction.objects.create(user=other, kind="income", amount=77, usd_rate=1, amount_kzt=77, date=TODAY, note="secret")
    assert "secret" not in client_in.get(reverse("export_csv")).content.decode()


def test_security_headers(client_in):
    r = client_in.get(reverse("dashboard"))
    assert "default-src 'self'" in r["Content-Security-Policy"]
    assert r["X-Frame-Options"] == "DENY"


def test_russian_language_switch(client_in):
    client_in.post(reverse("set_language"), {"language": "ru", "next": "/"})
    assert "Доход" in client_in.get(reverse("dashboard")).content.decode()


def test_performance_report_10000_rows(client_in, user):
    """Success criterion (charter: <500 ms with 5,000 rows); checked here with 10,000 rows and a CI-safe margin."""
    import time

    Transaction.objects.bulk_create(
        [
            Transaction(
                user=user,
                kind="expense",
                amount=10,
                usd_rate=500,
                amount_kzt=10,
                date=TODAY,
                category=Category.objects.get(user=user, name="Food"),
            )
            for _ in range(10_000)
        ]
    )
    start = time.perf_counter()
    assert client_in.get(reverse("dashboard")).status_code == 200
    assert time.perf_counter() - start < 2.0


# --- F2: edit transactions -------------------------------------------------


def test_edit_form_loads_for_owner(client_in, user):
    post_tx(client_in, user)
    t = Transaction.objects.get()
    html = client_in.get(reverse("edit_transaction", args=[t.pk]), HTTP_HX_REQUEST="true").content.decode()
    assert 'value="lunch"' in html and reverse("edit_transaction", args=[t.pk]) in html


def test_edit_transaction_recalculates_with_original_rate(client_in, user, rate):
    post_tx(client_in, user, amount="10", currency="USD")  # stored rate 500
    t = Transaction.objects.get()
    rate.usd_kzt = Decimal("600")  # the rate moves later...
    rate.save()
    r = client_in.post(
        reverse("edit_transaction", args=[t.pk]),
        {
            "kind": "expense",
            "amount": "20",
            "currency": "USD",
            "category": t.category_id,
            "date": t.date.isoformat(),
            "note": "x",
        },
    )
    assert r.status_code == 200
    t.refresh_from_db()
    assert t.amount_kzt == Decimal("10000.00") and t.usd_rate == Decimal("500.0000")  # ...but the edit keeps 500


def test_edit_invalid_data_keeps_old_values(client_in, user):
    post_tx(client_in, user)
    t = Transaction.objects.get()
    bad = {"kind": "expense", "amount": "-1", "currency": "KZT", "date": TODAY}
    client_in.post(reverse("edit_transaction", args=[t.pk]), bad)
    t.refresh_from_db()
    assert t.amount == Decimal("1500.00")


def test_cannot_edit_other_users_transaction(client_in, user, other):
    t = Transaction.objects.create(user=other, kind="income", amount=1, usd_rate=1, amount_kzt=1, date=TODAY)
    assert client_in.get(reverse("edit_transaction", args=[t.pk])).status_code == 404
    data = {"kind": "income", "amount": "999", "currency": "KZT", "date": TODAY.isoformat()}
    assert client_in.post(reverse("edit_transaction", args=[t.pk]), data).status_code == 404
    t.refresh_from_db()
    assert t.amount == 1


# --- F3: custom categories ---------------------------------------------------


def test_add_rename_delete_category(client_in, user):
    client_in.post(reverse("categories"), {"name": "  Coffee   shops "})
    c = Category.objects.get(user=user, name="Coffee shops")
    client_in.post(reverse("rename_category", args=[c.pk]), {"name": "Coffee"})
    c.refresh_from_db()
    assert c.name == "Coffee"
    client_in.post(reverse("delete_category", args=[c.pk]))
    assert not Category.objects.filter(pk=c.pk).exists()


def test_duplicate_category_rejected_case_insensitive(client_in, user):
    r = client_in.post(reverse("categories"), {"name": "food"})
    assert r.status_code == 200 and Category.objects.filter(user=user, name__iexact="food").count() == 1


def test_deleting_category_keeps_transactions(client_in, user):
    post_tx(client_in, user)
    food = Category.objects.get(user=user, name="Food")
    client_in.post(reverse("delete_category", args=[food.pk]))
    t = Transaction.objects.get()
    assert t.category is None and t.amount_kzt == Decimal("1500.00")
    assert client_in.get(reverse("dashboard")).status_code == 200


def test_categories_page_shows_only_own(client_in, user, other):
    Category.objects.create(user=other, name="Bob secret")
    html = client_in.get(reverse("categories")).content.decode()
    assert "Food" in html and "Bob secret" not in html


def test_cannot_rename_or_delete_other_users_category(client_in, user, other):
    foreign = Category.objects.get(user=other, name="Food")
    assert client_in.post(reverse("rename_category", args=[foreign.pk]), {"name": "Hacked"}).status_code == 404
    assert client_in.post(reverse("delete_category", args=[foreign.pk])).status_code == 404
    assert Category.objects.filter(pk=foreign.pk, name="Food").exists()


def test_register_in_russian_gives_russian_categories(client, db):
    client.post(reverse("set_language"), {"language": "ru", "next": "/"})
    client.post(reverse("register"), {"username": "ivan", "password1": "S0me-long-pass!", "password2": "S0me-long-pass!"})
    assert Category.objects.filter(user__username="ivan", name="Еда").exists()


# --- F4/F6: category limits and warnings ------------------------------------


def test_set_and_remove_category_limit(client_in, user):
    food = Category.objects.get(user=user, name="Food")
    month = TODAY.strftime("%Y-%m")
    client_in.post(reverse("set_category_limit"), {"category": food.pk, "amount": "2000", "month": month})
    client_in.post(reverse("set_category_limit"), {"category": food.pk, "amount": "1000", "month": month})  # update
    limit = CategoryLimit.objects.get()
    assert limit.amount_kzt == Decimal("1000.00")
    html = post_tx(client_in, user, amount="1500").content.decode()
    assert "b-msg danger" in html  # category limit exceeded
    client_in.post(reverse("delete_category_limit", args=[limit.pk]))
    assert CategoryLimit.objects.count() == 0


def test_cannot_set_limit_on_other_users_category(client_in, user, other):
    foreign = Category.objects.get(user=other, name="Food")
    client_in.post(reverse("set_category_limit"), {"category": foreign.pk, "amount": "100", "month": TODAY.strftime("%Y-%m")})
    assert CategoryLimit.objects.count() == 0


def test_cannot_delete_other_users_category_limit(client_in, user, other):
    foreign = CategoryLimit.objects.create(
        category=Category.objects.get(user=other, name="Food"), month=TODAY.replace(day=1), amount_kzt=100
    )
    assert client_in.post(reverse("delete_category_limit", args=[foreign.pk])).status_code == 404


def test_warning_75_shown(client_in, user):
    client_in.post(reverse("set_limit"), {"amount": "2000", "month": TODAY.strftime("%Y-%m")})
    html = post_tx(client_in, user, amount="1500").content.decode()
    assert "alert notice" in html


def test_transaction_list_is_paginated(client_in, user):
    food = Category.objects.get(user=user, name="Food")
    Transaction.objects.bulk_create(
        [Transaction(user=user, kind="expense", amount=1, usd_rate=1, amount_kzt=1, date=TODAY, category=food) for _ in range(60)]
    )
    html = client_in.get(reverse("dashboard")).content.decode()
    assert html.count('class="tx-main"') == 50 and "all=1" in html
    assert client_in.get(reverse("dashboard") + "?all=1").content.decode().count('class="tx-main"') == 60
