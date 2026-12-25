"""Measure how fast the server builds the dashboard (charter success criterion: p95 < 500 ms with 5,000 rows).

    python manage.py benchmark_dashboard
    python manage.py benchmark_dashboard --rows 10000 --requests 200 --log docs/performance-log.csv

The command creates a temporary user whose transactions are all in the current month (the worst case
for the dashboard), requests the page many times and rolls everything back, so your data is not touched.
The requests go through the whole Django application (middleware, session, database, templates) but not
through a network. Exit code 1 means that the target was missed.
"""

import csv
import datetime as dt
import math
import platform
import statistics
import time
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.test import Client
from django.urls import reverse

from budget.models import Category, CategoryLimit, Kind, MonthlyLimit, Transaction
from budget.services import create_default_categories

WARM_UP = 3  # the first requests also load templates; they are not counted


def percentile(values: list[float], percent: int) -> float:
    """Nearest-rank percentile: a value that was really measured, not an interpolation."""
    ordered = sorted(values)
    return ordered[max(math.ceil(len(ordered) * percent / 100), 1) - 1]


class Command(BaseCommand):
    help = "Measure the dashboard response time on a temporary user with many transactions."

    def add_arguments(self, parser):
        parser.add_argument("--rows", type=int, default=5000)
        parser.add_argument("--requests", type=int, default=100)
        parser.add_argument("--target-ms", type=float, default=500)
        parser.add_argument("--log", type=Path, help="write every measured time to this CSV file")

    def handle(self, *args, rows, requests, target_ms, log, **options):
        if rows < 1 or requests < 1:
            raise CommandError("--rows and --requests must be positive.")
        with transaction.atomic():
            times = self._measure(rows, requests)
            transaction.set_rollback(True)
        p95 = percentile(times, 95)
        if log:
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["request", "ms"])
                writer.writerows((i, f"{ms:.2f}") for i, ms in enumerate(times, 1))
        self.stdout.write(
            f"Date:      {dt.date.today()}\n"
            f"System:    {platform.system()} {platform.release()}, Python {platform.python_version()}, "
            f"{connection.vendor}, DEBUG={settings.DEBUG}\n"
            f"Data:      {rows} transactions in one month, {requests} requests\n"
            f"Median:    {statistics.median(times):.1f} ms\n"
            f"p95:       {p95:.1f} ms\n"
            f"Slowest:   {max(times):.1f} ms"
        )
        if p95 >= target_ms:
            raise CommandError(f"Target missed: p95 is {p95:.1f} ms, the target is under {target_ms:g} ms.")
        self.stdout.write(self.style.SUCCESS(f"Target met: under {target_ms:g} ms."))

    def _measure(self, rows: int, requests: int) -> list[float]:
        user = User.objects.create_user(f"benchmark-{time.time_ns()}")
        create_default_categories(user)
        categories = list(Category.objects.filter(user=user))
        today = dt.date.today()
        month = today.replace(day=1)
        Transaction.objects.bulk_create(
            [
                Transaction(
                    user=user,
                    kind=Kind.INCOME if i % 20 == 0 else Kind.EXPENSE,
                    category=None if i % 20 == 0 else categories[i % len(categories)],
                    amount=Decimal(100 + i % 900),
                    amount_kzt=Decimal(100 + i % 900),
                    usd_rate=Decimal("500"),
                    date=month.replace(day=i % today.day + 1),
                    note=f"Benchmark {i}",
                )
                for i in range(rows)
            ],
            batch_size=1000,
        )
        MonthlyLimit.objects.create(user=user, month=month, amount_kzt=Decimal("1000000"))
        CategoryLimit.objects.bulk_create(
            [CategoryLimit(category=c, month=month, amount_kzt=Decimal("100000")) for c in categories]
        )

        client = Client(HTTP_HOST="localhost")
        client.force_login(user)
        url = reverse("dashboard")
        times = []
        for i in range(WARM_UP + requests):
            start = time.perf_counter()
            response = client.get(url, secure=True)
            elapsed = (time.perf_counter() - start) * 1000
            if response.status_code != 200:
                raise CommandError(f"The dashboard answered with status {response.status_code}.")
            if i >= WARM_UP:
                times.append(elapsed)
        return times
