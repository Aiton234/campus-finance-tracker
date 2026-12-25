import datetime as dt
import re
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import CommandError, call_command
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from budget import throttle
from budget.management.commands.benchmark_dashboard import percentile
from budget.models import Attempt, Category, CategoryLimit, MerchantRule, MonthlyLimit, Transaction
from budget.services import daily_allowance

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "another-long-secret-7"
TODAY = dt.date.today()


def add_money_data(user):
    food = Category.objects.get(user=user, name="Food")
    month = TODAY.replace(day=1)
    Transaction.objects.create(user=user, category=food, amount=100, usd_rate=500, amount_kzt=100, date=TODAY, note="lunch")
    MonthlyLimit.objects.create(user=user, month=month, amount_kzt=1000)
    CategoryLimit.objects.create(category=food, month=month, amount_kzt=500)
    MerchantRule.objects.create(user=user, keyword="magnum", category=food)


def money_rows(user):
    return [
        Transaction.objects.filter(user=user).count(),
        MonthlyLimit.objects.filter(user=user).count(),
        CategoryLimit.objects.filter(category__user=user).count(),
        MerchantRule.objects.filter(user=user).count(),
    ]


# --- how much can be spent per day ---------------------------------------------


@pytest.mark.parametrize(
    ("remaining", "today", "expected"),
    [
        ("16500", dt.date(2026, 12, 25), {"days": 7, "amount": Decimal("2357")}),  # 2357.14, today is counted
        ("1999.99", dt.date(2026, 12, 30), {"days": 2, "amount": Decimal("999")}),  # rounded down
        ("500", dt.date(2026, 12, 31), {"days": 1, "amount": Decimal("500")}),
        ("0", dt.date(2026, 12, 25), None),
        ("-10", dt.date(2026, 12, 25), None),
        (None, dt.date(2026, 12, 25), None),  # no limit
        ("500", dt.date(2027, 1, 5), None),  # looking at a past month
        ("500", dt.date(2026, 11, 5), None),  # looking at a future month
    ],
)
def test_daily_allowance(remaining, today, expected):
    remaining = None if remaining is None else Decimal(remaining)
    assert daily_allowance(remaining, dt.date(2026, 12, 1), today) == expected


def test_dashboard_shows_daily_allowance_only_with_limit(client_in, user):
    assert "hero-daily" not in client_in.get(reverse("dashboard")).content.decode()
    MonthlyLimit.objects.create(user=user, month=TODAY.replace(day=1), amount_kzt=100_000)
    assert "hero-daily" in client_in.get(reverse("dashboard")).content.decode()


# --- protection against password guessing ----------------------------------------


def try_login(client, name="alice", password="wrong", **extra):
    return client.post(reverse("login"), {"username": name, "password": password}, **extra)


def logged_in(client):
    return "_auth_user_id" in client.session


def test_login_blocked_after_five_failures_even_with_right_password(client, user):
    for _ in range(4):
        assert "Too many attempts" not in try_login(client).content.decode()
    try_login(client)
    r = try_login(client, password=PASSWORD)
    assert "Too many attempts. Try again in 15 minutes." in r.content.decode()
    assert not logged_in(client)


def test_login_allowed_again_after_the_window(client, user):
    for _ in range(5):
        try_login(client)
    Attempt.objects.update(created=timezone.now() - throttle.WINDOW)
    try_login(client, password=PASSWORD)
    assert logged_in(client)


def test_attempts_during_a_block_do_not_extend_it(client, user):
    for _ in range(9):
        try_login(client)
    assert Attempt.objects.count() == 5


def test_success_resets_the_counter(client, user):
    for _ in range(4):
        try_login(client)
    try_login(client, password=PASSWORD)
    assert Attempt.objects.count() == 0


def test_block_does_not_lock_out_the_owner_elsewhere(client, user):
    for _ in range(5):
        try_login(client, REMOTE_ADDR="203.0.113.9")
    try_login(client, name="ALICE", password=PASSWORD, REMOTE_ADDR="203.0.113.9")
    assert not logged_in(client)  # the case of the name does not help the attacker
    try_login(client, password=PASSWORD, REMOTE_ADDR="198.51.100.7")
    assert logged_in(client)


def test_many_names_from_one_address_are_blocked(client, user):
    for i in range(throttle.MAX_PER_ADDRESS):
        Attempt.objects.create(scope="login", name_key=str(i), address="127.0.0.1")
    try_login(client, password=PASSWORD)
    assert not logged_in(client)


def test_admin_login_is_protected_too(client, db):
    User.objects.create_superuser("root", password=PASSWORD)
    for _ in range(5):
        client.post("/admin/login/", {"username": "root", "password": "wrong"})
    client.post("/admin/login/", {"username": "root", "password": PASSWORD})
    assert not logged_in(client)


def test_username_is_not_stored_as_text(client, db):
    try_login(client, name="my-password-by-mistake")
    assert "mistake" not in str(Attempt.objects.values().get())


def test_forwarded_address_is_trusted_only_behind_a_proxy(settings):
    request = RequestFactory().get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="1.1.1.1, 2.2.2.2")
    assert throttle.client_address(request) == "10.0.0.1"
    settings.TRUST_PROXY = True
    assert throttle.client_address(request) == "2.2.2.2"  # the entry our proxy added, not the forged one


# --- password change and reset ------------------------------------------------------


def test_account_pages_need_login(client, db):
    for name in ("account", "password_change"):
        assert client.get(reverse(name)).status_code == 302
    for name in ("delete_data", "delete_account", "change_email"):
        assert "/login/" in client.post(reverse(name))["Location"]


def test_change_password(client_in, user):
    data = {"old_password": PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}
    assert "errorlist" in client_in.post(reverse("password_change"), data | {"old_password": "no"}).content.decode()
    assert client_in.post(reverse("password_change"), data).status_code == 302
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD) and logged_in(client_in)


def test_register_with_and_without_email(client, db):
    data = {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD}
    client.post(reverse("register"), data | {"username": "anna", "email": "anna@example.com"})
    client.logout()
    client.post(reverse("register"), data | {"username": "boris"})
    assert dict(User.objects.values_list("username", "email")) == {"anna": "anna@example.com", "boris": ""}


def test_change_email_needs_password(client_in, user):
    client_in.post(reverse("change_email"), {"email": "evil@example.com", "password": "wrong"})
    user.refresh_from_db()
    assert user.email == ""
    client_in.post(reverse("change_email"), {"email": "alice@example.com", "password": PASSWORD})
    user.refresh_from_db()
    assert user.email == "alice@example.com"


def test_reset_password_by_letter(client, user):
    user.email = "alice@example.com"
    user.save()
    for _ in range(5):
        try_login(client)  # the owner forgot the password and is blocked
    r = client.post(reverse("password_reset"), {"email": "Alice@example.com"})
    assert r["Location"] == reverse("password_reset_done")
    letter = mail.outbox[0]
    assert letter.to == ["alice@example.com"] and letter.subject == "StudyBudget: set a new password"
    link = re.search(r"http://testserver(/password-reset/\S+)", letter.body)[1]
    form_url = client.get(link)["Location"]
    client.post(form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
    try_login(client, password=NEW_PASSWORD)  # a new password also lifts the block
    assert logged_in(client)
    client.logout()
    assert "The link does not work" in client.get(link).content.decode()  # one use only


def test_reset_does_not_reveal_unknown_addresses(client, db):
    r = client.post(reverse("password_reset"), {"email": "nobody@example.com"})
    assert r["Location"] == reverse("password_reset_done") and mail.outbox == []


def test_reset_letters_are_limited(client, user):
    user.email = "alice@example.com"
    user.save()
    for _ in range(7):
        r = client.post(reverse("password_reset"), {"email": user.email})
    assert "Too many attempts" in r.content.decode() and len(mail.outbox) == 5


# --- deleting data and the account ---------------------------------------------------


def test_delete_data_keeps_account_categories_and_other_users(client_in, user, other):
    add_money_data(user)
    add_money_data(other)
    session = client_in.session
    session["statement_import"] = [{"note": "secret"}]
    session.save()
    client_in.post(reverse("delete_data"), {"password": "wrong"})
    assert money_rows(user) == [1, 1, 1, 1]
    client_in.post(reverse("delete_data"), {"password": PASSWORD})
    assert money_rows(user) == [0, 0, 0, 0] and money_rows(other) == [1, 1, 1, 1]
    assert Category.objects.filter(user=user).count() == 7 and logged_in(client_in)
    assert "statement_import" not in client_in.session


def test_delete_account(client_in, user, other):
    add_money_data(user)
    add_money_data(other)
    client_in.post(reverse("delete_account"), {"password": "wrong"})
    assert User.objects.filter(pk=user.pk).exists()
    r = client_in.post(reverse("delete_account"), {"password": PASSWORD}, follow=True)
    assert "Your account has been deleted." in r.content.decode() and not logged_in(client_in)
    assert not User.objects.filter(pk=user.pk).exists() and Category.objects.filter(user_id=user.pk).count() == 0
    assert money_rows(other) == [1, 1, 1, 1]


def test_delete_needs_post(client_in):
    assert client_in.get(reverse("delete_data")).status_code == 405
    assert client_in.get(reverse("delete_account")).status_code == 405


def test_export_everything(client_in, user, other):
    add_money_data(other)
    for day in (dt.date(2025, 1, 5), dt.date(2026, 3, 5)):
        Transaction.objects.create(user=user, amount=1, usd_rate=1, amount_kzt=1, date=day)
    r = client_in.get(reverse("export_csv") + "?month=all")
    text = r.content.decode("utf-8-sig")
    assert "2025-01-05" in text and "2026-03-05" in text and "lunch" not in text
    assert r.content.startswith(b"\xef\xbb\xbf")  # Excel needs the mark to read Cyrillic


# --- speed measurement -----------------------------------------------------------------


def test_percentile_nearest_rank():
    assert percentile([float(i) for i in range(100, 0, -1)], 95) == 95
    assert percentile([7.0], 95) == 7


def test_benchmark_command_leaves_no_data(db, tmp_path, capsys):
    log = tmp_path / "log.csv"
    call_command("benchmark_dashboard", rows=60, requests=3, target_ms=60_000, log=log)
    assert "Target met" in capsys.readouterr().out
    assert len(log.read_text().splitlines()) == 4
    assert User.objects.count() == 0 and Transaction.objects.count() == 0


def test_benchmark_command_fails_when_target_is_missed(db):
    with pytest.raises(CommandError, match="Target missed"):
        call_command("benchmark_dashboard", rows=1, requests=1, target_ms=0)


def test_dev_console_prints_a_readable_link(client, user, settings, capsys):
    settings.MAILERS = {"default": {"BACKEND": "budget.devmail.ReadableConsoleBackend"}}
    user.email = "alice@example.com"
    user.save()
    client.post(reverse("set_language"), {"language": "ru", "next": "/"})
    client.post(reverse("password_reset"), {"email": user.email})
    out = capsys.readouterr().out
    assert "http://testserver/password-reset/" in out and "Здравствуйте, alice!" in out
