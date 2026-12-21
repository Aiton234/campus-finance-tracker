import datetime as dt
from decimal import Decimal

import pytest

from budget.models import Category, CategoryLimit, Kind, MonthlyLimit, Transaction
from budget.services import from_kzt, limit_status, month_summary, next_month, parse_nbrk_usd_rate, prev_month, to_kzt

TODAY = dt.date.today()
MONTH = TODAY.replace(day=1)


def add(user, amount, kind=Kind.EXPENSE, cat="Food", day=None):
    return Transaction.objects.create(
        user=user,
        kind=kind,
        amount=Decimal(amount),
        currency="KZT",
        usd_rate=Decimal("500"),
        amount_kzt=Decimal(amount),
        date=day or TODAY,
        category=Category.objects.get(user=user, name=cat) if kind == Kind.EXPENSE else None,
    )


def test_conversion_usd_to_kzt_rounds_half_up():
    assert to_kzt(Decimal("10.00"), "USD", Decimal("469.3333")) == Decimal("4693.33")


def test_conversion_roundtrip_kzt():
    assert from_kzt(Decimal("5000"), "USD", Decimal("500")) == Decimal("10.00")
    assert from_kzt(Decimal("5000"), "KZT", Decimal("500")) == Decimal("5000.00")


def test_month_helpers_cross_year():
    assert next_month(dt.date(2026, 12, 15)) == dt.date(2027, 1, 1)
    assert prev_month(dt.date(2027, 1, 31)) == dt.date(2026, 12, 1)


def test_summary_totals_and_categories(user):
    add(user, "1000", cat="Food")
    add(user, "500", cat="Transport")
    add(user, "300", cat="Food")
    add(user, "10000", kind=Kind.INCOME)
    s = month_summary(user, MONTH)
    assert (s["income"], s["expense"], s["balance"]) == (10000, 1800, 8200)
    assert s["by_category"][0] == ("Food", Decimal("1300.00"))
    assert s["status"] is None  # no limit set


@pytest.mark.parametrize(
    ("spent", "status", "level"),
    [
        ("7499", "ok", 0),
        ("7500", "warn75", 75),
        ("8999", "warn75", 75),
        ("9000", "warn90", 90),
        ("9999", "warn90", 90),
        ("10000", "reached", 100),
        ("10001", "exceeded", 100),
    ],
)
def test_limit_status_thresholds_75_90_100(user, spent, status, level):
    """Charter F6: warnings exactly at 75%, 90% and 100% of the limit (boundary values)."""
    MonthlyLimit.objects.create(user=user, month=MONTH, amount_kzt=Decimal("10000"))
    add(user, spent)
    s = month_summary(user, MONTH)
    assert (s["status"], s["level"]) == (status, level)


def test_limit_status_uses_exact_not_rounded_percent():
    # 7499.99 / 10000 = 74.9999% -> rounds to 75.0 for display but must NOT warn yet
    r = limit_status(Decimal("7499.99"), Decimal("10000"))
    assert r["percent"] == Decimal("75.0") and r["status"] == "ok"


def test_limit_status_without_limit():
    assert limit_status(Decimal("500"), None)["status"] is None


def test_category_limits_in_summary(user):
    food = Category.objects.get(user=user, name="Food")
    CategoryLimit.objects.create(category=food, month=MONTH, amount_kzt=Decimal("1000"))
    add(user, "950", cat="Food")
    add(user, "5000", cat="Transport")  # no limit for Transport -> not listed
    budgets = month_summary(user, MONTH)["category_budgets"]
    assert len(budgets) == 1
    assert (budgets[0]["name"], budgets[0]["spent"], budgets[0]["status"]) == ("Food", Decimal("950.00"), "warn90")


def test_category_limit_of_other_month_ignored(user):
    food = Category.objects.get(user=user, name="Food")
    CategoryLimit.objects.create(category=food, month=prev_month(MONTH), amount_kzt=Decimal("1000"))
    assert month_summary(user, MONTH)["category_budgets"] == []


def test_calculations_on_60_transactions(user):
    """Charter success criterion: 100% correct totals on a set of 50+ transactions."""
    expected_income = expected_expense = Decimal("0")
    for i in range(60):
        amount = Decimal(f"{i * 37 % 1000 + 1}.{i % 100:02d}")
        if i % 4 == 0:
            add(user, amount, kind=Kind.INCOME)
            expected_income += amount
        else:
            add(user, amount, cat=["Food", "Transport", "Health"][i % 3])
            expected_expense += amount
    s = month_summary(user, MONTH)
    assert s["income"] == expected_income and s["expense"] == expected_expense
    assert s["balance"] == expected_income - expected_expense
    assert sum(total for _n, total in s["by_category"]) == expected_expense
    assert s["count"] == 60


def test_summary_ignores_other_months_and_users(user, other):
    add(user, "100", day=MONTH - dt.timedelta(days=1))
    add(other, "999")
    assert month_summary(user, MONTH)["expense"] == 0


SAMPLE = b"""<?xml version="1.0" encoding="utf-8"?>
<rss><channel>
<item><title>EUR</title><description>540.10</description></item>
<item><title>USD</title><description>469.33</description></item>
</channel></rss>"""


def test_parse_rate_feed():
    assert parse_nbrk_usd_rate(SAMPLE) == Decimal("469.33")


def test_parse_rate_feed_missing_usd():
    with pytest.raises(ValueError):
        parse_nbrk_usd_rate(b"<rss><channel></channel></rss>")


def test_parse_rate_feed_rejects_entity_bombs():
    evil = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss>&b;</rss>'
    with pytest.raises(Exception):  # noqa: B017,PT011  defusedxml raises EntitiesForbidden
        parse_nbrk_usd_rate(evil)


def test_fetch_and_store_rate_with_mocked_network(db, monkeypatch):
    import io as _io

    from budget import services

    monkeypatch.setattr(services.urllib.request, "urlopen", lambda url, timeout: _io.BytesIO(SAMPLE))
    obj = services.fetch_and_store_usd_rate(dt.date(2026, 12, 13))
    assert obj.usd_kzt == Decimal("469.33")
    services.fetch_and_store_usd_rate(dt.date(2026, 12, 13))  # same day updates, no duplicate
    assert services.ExchangeRate.objects.count() == 1


def test_update_rates_command_reports_errors(db, monkeypatch):
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from budget import services

    def boom(*a, **k):
        raise OSError("offline")

    monkeypatch.setattr(services.urllib.request, "urlopen", boom)
    with pytest.raises(CommandError):
        call_command("update_rates")


def test_seed_demo_command(db):
    from django.core.management import call_command

    call_command("seed_demo", password="demo-password-123", stdout=__import__("io").StringIO())
    from django.contrib.auth.models import User

    demo = User.objects.get(username="demo")
    s = month_summary(demo, MONTH)
    assert s["count"] == 13 and s["limit"] == Decimal("100000") and len(s["category_budgets"]) == 3
