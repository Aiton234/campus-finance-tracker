import datetime as dt
import re
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from budget.models import (
    Category,
    CategoryLimit,
    MonthlyLimit,
    Preferences,
    RecurringDone,
    RecurringPayment,
    Transaction,
)
from budget.planning import (
    carry_over_limits,
    compare_months,
    due_date,
    first_month,
    month_payments,
    planned_expenses,
    record_payment,
)
from budget.services import get_preferences, limit_status

TODAY = dt.date.today()
MONTH = TODAY.replace(day=1)
DEC = dt.date(2026, 12, 1)
RATE = Decimal("500")


def cat(user, name="Food"):
    return Category.objects.get(user=user, name=name)


def pay(user, amount="5000", day=28, start=DEC, name="Internet", **extra):
    extra = {"kind": "expense", "category": cat(user)} | extra
    return RecurringPayment.objects.create(user=user, name=name, amount=Decimal(amount), day=day, start=start, **extra)


def spend(user, amount, date, category="Food"):
    return Transaction.objects.create(
        user=user, category=cat(user, category), amount=amount, amount_kzt=amount, usd_rate=RATE, date=date
    )


# --- dates and sums of regular payments ----------------------------------------------


@pytest.mark.parametrize(
    ("day", "month", "expected"),
    [(5, DEC, 5), (31, DEC, 31), (31, dt.date(2026, 11, 1), 30), (30, dt.date(2027, 2, 1), 28), (30, dt.date(2028, 2, 1), 29)],
)
def test_due_date_in_short_months(day, month, expected):
    assert due_date(day, month) == month.replace(day=expected)


@pytest.mark.parametrize(
    ("day", "today", "expected"),
    [
        (28, dt.date(2026, 12, 25), DEC),
        (25, dt.date(2026, 12, 25), DEC),
        (2, dt.date(2026, 12, 25), dt.date(2027, 1, 1)),  # already passed: not "late" on the day it is added
        (31, dt.date(2026, 11, 30), dt.date(2026, 11, 1)),
    ],
)
def test_first_month_of_a_new_payment(day, today, expected):
    assert first_month(day, today) == expected


def test_planned_expenses_count_only_unpaid_expenses(user):
    today = dt.date(2026, 12, 25)
    pay(user, "5000")
    pay(user, "2000", day=20, name="Late")
    pay(user, "10", currency="USD", name="Subscription")
    pay(user, "90000", kind="income", category=None, name="Stipend")
    pay(user, "7000", start=dt.date(2027, 1, 1), name="Next year")
    done = pay(user, "45000", day=2, name="Dorm")
    RecurringDone.objects.create(payment=done, month=DEC)
    rows = month_payments(user, today, RATE)
    assert planned_expenses(rows) == Decimal("12000.00")  # 5000 + 2000 + 10 $ * 500
    assert [r["payment"].name for r in rows][0] == "Late" and rows[0]["late"] == 5
    assert rows[-1]["payment"] == done
    # next month everything is due again
    assert planned_expenses(month_payments(user, dt.date(2027, 1, 1), RATE)) == Decimal("64000.00")


def test_payment_is_recorded_once_and_comes_back_when_transaction_is_deleted(user):
    p = pay(user, "10", currency="USD")
    today = dt.date(2026, 12, 25)
    assert record_payment(p, today, RATE, create=True) and not record_payment(p, today, RATE, create=True)
    t = Transaction.objects.get(user=user)
    assert (t.amount_kzt, t.date, t.note, t.category) == (Decimal("5000.00"), today, "Internet", cat(user))
    t.delete()
    assert not RecurringDone.objects.exists()


def test_daily_amount_sets_payments_aside(client_in, user):
    MonthlyLimit.objects.create(user=user, month=MONTH, amount_kzt=Decimal("1000000"))
    pay(user, "300000", day=31, start=MONTH)
    ctx = client_in.get(reverse("dashboard")).context
    assert ctx["planned"] == Decimal("300000.00")
    assert ctx["daily"]["amount"] == Decimal("700000") // ctx["daily"]["days"]
    Preferences.objects.filter(user=user).update(plan_ahead=False)
    ctx = client_in.get(reverse("dashboard")).context
    assert ctx["daily"]["amount"] == Decimal("1000000") // ctx["daily"]["days"]


def test_warning_when_payments_are_larger_than_the_rest(client_in, user):
    MonthlyLimit.objects.create(user=user, month=MONTH, amount_kzt=Decimal("1000"))
    pay(user, "1500", day=31, start=MONTH)
    r = client_in.get(reverse("dashboard"))
    assert r.context["shortage"] == Decimal("500.00") and "hero-short" in r.content.decode()


# --- pages of regular payments ----------------------------------------------------------


def form_data(user, **over):
    data = {"kind": "expense", "name": "Internet", "amount": "4500", "currency": "KZT", "day": "31"}
    return data | {"category": cat(user).pk} | over


def test_add_edit_delete_payment(client_in, user):
    client_in.post(reverse("recurring"), form_data(user))
    p = RecurringPayment.objects.get(user=user)
    assert p.start == MONTH
    client_in.post(reverse("edit_recurring", args=[p.pk]), form_data(user, amount="5000"))
    p.refresh_from_db()
    assert p.amount == 5000
    assert "Internet" in client_in.get(reverse("recurring")).content.decode()
    client_in.post(reverse("delete_recurring", args=[p.pk]))
    assert not RecurringPayment.objects.exists()


@pytest.mark.parametrize("bad", [{"day": "0"}, {"day": "32"}, {"amount": "-5"}, {"category": ""}, {"name": ""}])
def test_wrong_payment_is_rejected(client_in, user, bad):
    assert client_in.post(reverse("recurring"), form_data(user, **bad)).status_code == 200
    assert not RecurringPayment.objects.exists()


def test_pay_mark_and_undo(client_in, user):
    p = pay(user, day=31, start=MONTH)
    url = reverse("pay_recurring", args=[p.pk])
    client_in.post(url, {"mode": "mark"})
    assert RecurringDone.objects.count() == 1 and Transaction.objects.count() == 0
    client_in.post(url, {"mode": "undo"})
    assert RecurringDone.objects.count() == 0
    client_in.post(url, {"mode": "add"})
    client_in.post(url, {"mode": "add"})  # double click
    client_in.post(url, {"mode": "undo"})  # does not touch a payment that has a transaction
    assert Transaction.objects.count() == 1 and RecurringDone.objects.count() == 1


def test_payments_of_other_users_are_closed(client_in, user, other):
    p = pay(other, start=MONTH)
    for name in ("edit_recurring", "delete_recurring", "pay_recurring"):
        assert client_in.post(reverse(name, args=[p.pk]), {"mode": "add"}).status_code == 404
    client_in.post(reverse("recurring"), form_data(user, category=cat(other).pk))
    assert RecurringPayment.objects.count() == 1 and Transaction.objects.count() == 0
    assert "Internet" not in client_in.get(reverse("recurring")).content.decode()


# --- limits of a new month ------------------------------------------------------------------


def test_limits_are_copied_once_from_the_latest_month(user):
    for month, amount in ((dt.date(2026, 10, 1), 1), (dt.date(2026, 11, 1), 100000)):
        MonthlyLimit.objects.create(user=user, month=month, amount_kzt=amount)
        CategoryLimit.objects.create(category=cat(user), month=month, amount_kzt=amount)
    today = dt.date(2026, 12, 3)
    assert carry_over_limits(user, get_preferences(user), today)
    assert MonthlyLimit.objects.get(user=user, month=DEC).amount_kzt == 100000
    CategoryLimit.objects.get(month=DEC).delete()  # the user removes it...
    assert not carry_over_limits(user, get_preferences(user), today)
    assert not CategoryLimit.objects.filter(month=DEC).exists()  # ...and it stays removed


def test_limits_are_not_copied_over_new_ones_or_when_switched_off(user, other):
    for u in (user, other):
        MonthlyLimit.objects.create(user=u, month=dt.date(2026, 11, 1), amount_kzt=100)
    MonthlyLimit.objects.create(user=user, month=DEC, amount_kzt=7)
    Preferences.objects.create(user=other, carry_limits=False)
    for u in (user, other):
        assert not carry_over_limits(u, get_preferences(u), DEC)
    assert list(MonthlyLimit.objects.filter(month=DEC).values_list("amount_kzt", flat=True)) == [7]


# --- comparison of months ----------------------------------------------------------------------


def test_unfinished_month_is_compared_with_the_same_days(user):
    spend(user, 1000, dt.date(2026, 11, 5))
    spend(user, 9000, dt.date(2026, 11, 29))  # after the 25th: not in the comparison, but in the bar
    spend(user, 1500, dt.date(2026, 12, 5))
    spend(user, 300, dt.date(2026, 12, 6), "Transport")
    c = compare_months(user, DEC, dt.date(2026, 12, 25))
    assert (c["total_now"], c["total_before"], c["percent"], c["until"]) == (1800, 1000, 80, dt.date(2026, 11, 25))
    assert [(h["total"], h["bar"], h["current"]) for h in c["history"]] == [(10000, 100, False), (1800, 18, True)]
    assert [(x["name"], x["diff"], x["more"]) for x in c["changes"]] == [("Food", 500, True), ("Transport", 300, True)]


def test_finished_month_is_compared_as_a_whole(user):
    spend(user, 1000, dt.date(2026, 10, 31))
    spend(user, 500, dt.date(2026, 11, 30))
    c = compare_months(user, dt.date(2026, 11, 1), dt.date(2026, 12, 25))
    assert c["until"] is None and c["percent"] == -50


def test_nothing_to_compare(user, other):
    spend(user, 1000, dt.date(2026, 12, 5))
    spend(other, 1000, dt.date(2026, 11, 5))
    assert compare_months(user, DEC, dt.date(2026, 12, 25)) is None
    assert compare_months(user, dt.date(2027, 3, 1), dt.date(2026, 12, 25)) is None


# --- settings --------------------------------------------------------------------------------------


SETTINGS = {
    "theme": "dark",
    "display_currency": "USD",
    "entry_currency": "USD",
    "page_size": "25",
    "first_warning": "50",
    "second_warning": "95",
}  # the three switches are off when they are missing


def test_settings_are_applied(client_in, user):
    food = cat(user)
    Transaction.objects.bulk_create(
        [Transaction(user=user, category=food, amount=10, amount_kzt=10, usd_rate=500, date=TODAY) for _ in range(30)]
    )
    MonthlyLimit.objects.create(user=user, month=MONTH, amount_kzt=500)
    assert client_in.post(reverse("preferences"), SETTINGS).status_code == 302
    r = client_in.get(reverse("dashboard"))
    html = r.content.decode()
    assert re.search(r'dark\.css">', html) and 'content="dark"' in html
    assert r.context["display_currency"] == "USD" and r.context["form"].initial["currency"] == "USD"
    assert html.count('class="tx-main"') == 25 and r.context["hidden_count"] == 5
    assert r.context["summary"]["status"] == "warn1" and r.context["summary"]["level"] == 50  # 300 of 500
    assert r.context["comparison"] is None


def test_theme_files(client_in, user):
    assert 'media="(prefers-color-scheme: dark)"' in client_in.get(reverse("dashboard")).content.decode()
    Preferences.objects.update_or_create(user=user, defaults={"theme": "light"})
    assert "dark.css" not in client_in.get(reverse("dashboard")).content.decode()


def test_wrong_settings_are_rejected(client_in, user):
    for bad in ({"first_warning": "99"}, {"page_size": "100000"}, {"theme": "pink"}):
        assert client_in.post(reverse("preferences"), SETTINGS | bad).status_code == 200
    assert not Preferences.objects.exists()


def test_reset_restores_defaults_for_this_user_only(client_in, user, other):
    for u in (user, other):
        Preferences.objects.create(user=u, theme="dark", first_warning=50, limits_carried=MONTH)
    client_in.post(reverse("reset_preferences"))
    mine = Preferences.objects.get(user=user)
    assert (mine.theme, mine.first_warning, mine.limits_carried) == ("system", 75, MONTH)
    assert Preferences.objects.get(user=other).theme == "dark"


@pytest.mark.parametrize(("spent", "status"), [("59.99", "ok"), ("60", "warn1"), ("85", "warn2"), ("100", "reached")])
def test_custom_warning_levels(spent, status):
    assert limit_status(Decimal(spent), Decimal("100"), (60, 85))["status"] == status


def test_every_warning_level_has_a_position_in_css(settings):
    css = (settings.BASE_DIR / "static/css/app.css").read_text(encoding="utf-8")
    for level, _label in Preferences.FIRST_WARNING + Preferences.SECOND_WARNING:
        assert f".at{level} {{ left: {level}%; }}" in css


def test_new_pages_need_login(client, db):
    for name in ("recurring", "preferences"):
        assert "/login/" in client.get(reverse(name))["Location"]


def test_delete_data_removes_regular_payments(client_in, user):
    pay(user, start=MONTH)
    client_in.post(reverse("delete_data"), {"password": "correct-horse-battery"})
    assert not RecurringPayment.objects.exists() and User.objects.filter(pk=user.pk).exists()


def test_russian_interface_is_complete(settings):
    import subprocess
    import sys

    script = settings.BASE_DIR / "scripts" / "missing_translations.py"
    r = subprocess.run([sys.executable, str(script)], capture_output=True, encoding="utf-8")  # noqa: S603
    assert r.returncode == 0, r.stdout
