from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

MONEY_MIN = MinValueValidator(Decimal("0.01"))


class Currency(models.TextChoices):
    KZT = "KZT", "₸ KZT"
    USD = "USD", "$ USD"


class Kind(models.TextChoices):
    INCOME = "income", _("Income")
    EXPENSE = "expense", _("Expense")


class Category(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="categories")
    name = models.CharField(max_length=50)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="uniq_category_per_user")]
        ordering = ["name"]

    def __str__(self):
        return self.name


class Transaction(models.Model):
    """One income or expense. `amount_kzt` is a snapshot computed at entry time,
    so past reports do not change when the exchange rate moves."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="transactions")
    kind = models.CharField(max_length=7, choices=Kind.choices, default=Kind.EXPENSE)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MONEY_MIN])
    currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.KZT)
    usd_rate = models.DecimalField(max_digits=10, decimal_places=4)
    amount_kzt = models.DecimalField(max_digits=14, decimal_places=2)
    date = models.DateField()
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["user", "date"])]

    def __str__(self):
        return f"{self.kind} {self.amount} {self.currency} on {self.date}"


class MonthlyLimit(models.Model):
    """Spending limit for one month, always stored in KZT. `month` is the first day."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="limits")
    month = models.DateField()
    amount_kzt = models.DecimalField(max_digits=14, decimal_places=2, validators=[MONEY_MIN])

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "month"], name="uniq_limit_per_month")]


class CategoryLimit(models.Model):
    """Spending limit for one category in one month, stored in KZT. `month` is the first day."""

    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="limits")
    month = models.DateField()
    amount_kzt = models.DecimalField(max_digits=14, decimal_places=2, validators=[MONEY_MIN])

    class Meta:
        constraints = [models.UniqueConstraint(fields=["category", "month"], name="uniq_category_limit_per_month")]


class MerchantRule(models.Model):
    """Remembers which category the user chose for a merchant during a statement import,
    so the next import categorises it automatically."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="merchant_rules")
    keyword = models.CharField(max_length=60)
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="rules")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "keyword"], name="uniq_rule_per_user")]

    def __str__(self):
        return f"{self.keyword} -> {self.category}"


class Attempt(models.Model):
    """A failed login or a password reset request, counted by throttle.py. Rows live 15 minutes."""

    LOGIN = "login"
    RESET = "reset"

    scope = models.CharField(max_length=5, choices=[(LOGIN, "login"), (RESET, "reset")])
    name_key = models.CharField(max_length=64)  # keyed hash of the username or e-mail, never the text itself
    address = models.CharField(max_length=45, blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["scope", "address", "name_key"])]


class ExchangeRate(models.Model):
    date = models.DateField(unique=True)
    usd_kzt = models.DecimalField(max_digits=10, decimal_places=4)
    source = models.CharField(max_length=50, default="NBRK")

    class Meta:
        ordering = ["-date"]
