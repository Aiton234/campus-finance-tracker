"""Create a demo account with one month of realistic data, for the MTR / ETR demonstration.

    python manage.py seed_demo                 # random password, printed once
    python manage.py seed_demo --password ...  # choose the password yourself

Running it again replaces the demo user's data.
"""

import datetime as dt
import secrets
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from budget.models import Category, CategoryLimit, MonthlyLimit, Transaction
from budget.services import create_default_categories, current_usd_rate, to_kzt

EXPENSES = [
    (2, "Housing", "45000", "Dorm"),
    (3, "Food", "3200", "Groceries"),
    (4, "Transport", "1800", "Bus card"),
    (6, "Food", "2400", "Canteen"),
    (8, "Education", "6500", "Textbook"),
    (9, "Entertainment", "4000", "Cinema"),
    (11, "Food", "5100", "Groceries"),
    (12, "Health", "2900", "Pharmacy"),
    (14, "Entertainment", "7500", "Concert"),
    (15, "Food", "1900", "Coffee with friends"),
    (16, "Other", "3000", "Gift"),
]


class Command(BaseCommand):
    help = "Create (or reset) the 'demo' user with sample transactions and limits for this month."

    def add_arguments(self, parser):
        parser.add_argument("--username", default="demo")
        parser.add_argument("--password", default=None)

    def handle(self, *args, username, password, **options):
        password = password or secrets.token_urlsafe(12)
        User.objects.filter(username=username).delete()
        user = User.objects.create_user(username, password=password)
        create_default_categories(user)
        cats = {c.name: c for c in Category.objects.filter(user=user)}
        today = dt.date.today()
        month = today.replace(day=1)
        rate = current_usd_rate()

        def add(kind, amount, day, note, category=None, currency="KZT"):
            Transaction.objects.create(
                user=user,
                kind=kind,
                amount=Decimal(amount),
                currency=currency,
                usd_rate=rate,
                amount_kzt=to_kzt(Decimal(amount), currency, rate),
                date=month.replace(day=min(day, today.day)),
                category=cats.get(category),
                note=note,
            )

        add("income", "120000", 1, "Stipend")
        add("income", "50", 5, "Freelance", currency="USD")
        for day, category, amount, note in EXPENSES:
            add("expense", amount, day, note, category)
        MonthlyLimit.objects.create(user=user, month=month, amount_kzt=Decimal("100000"))
        for name, amount in [("Food", "15000"), ("Entertainment", "10000"), ("Transport", "5000")]:
            CategoryLimit.objects.create(category=cats[name], month=month, amount_kzt=Decimal(amount))
        self.stdout.write(self.style.SUCCESS(f"Demo user '{username}' created. Password: {password}"))
