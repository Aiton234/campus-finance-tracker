from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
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


class RecurringPayment(models.Model):
    """A payment or income that repeats every month, e.g. dormitory, internet, stipend."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recurring")
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=7, choices=Kind.choices, default=Kind.EXPENSE)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MONEY_MIN])
    currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.KZT)
    day = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(31)])
    start = models.DateField()  # first day of the first month

    class Meta:
        ordering = ["day", "name"]

    def __str__(self):
        return self.name


class RecurringDone(models.Model):
    """This month's payment is made. Deleting its transaction also removes the mark, so the payment is due again.
    `transaction` is empty when the user said the operation was already in the list."""

    payment = models.ForeignKey(RecurringPayment, on_delete=models.CASCADE, related_name="done")
    month = models.DateField()
    transaction = models.OneToOneField(Transaction, null=True, blank=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["payment", "month"], name="uniq_recurring_per_month")]


class Preferences(models.Model):
    """Settings of one user. A missing row means the defaults."""

    class Theme(models.TextChoices):
        SYSTEM = "system", _("As in the system")
        LIGHT = "light", _("Light")
        DARK = "dark", _("Dark")

    FIRST_WARNING = [(n, f"{n}%") for n in (50, 60, 70, 75, 80)]
    SECOND_WARNING = [(n, f"{n}%") for n in (85, 90, 95)]
    PAGE_SIZE = [(n, str(n)) for n in (25, 50, 100)]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="preferences")
    theme = models.CharField(max_length=6, choices=Theme.choices, default=Theme.SYSTEM)
    display_currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.KZT)
    entry_currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.KZT)
    page_size = models.PositiveSmallIntegerField(choices=PAGE_SIZE, default=50)
    first_warning = models.PositiveSmallIntegerField(choices=FIRST_WARNING, default=75)
    second_warning = models.PositiveSmallIntegerField(choices=SECOND_WARNING, default=90)
    carry_limits = models.BooleanField(default=True)
    plan_ahead = models.BooleanField(default=True)
    show_comparison = models.BooleanField(default=True)
    limits_carried = models.DateField(null=True, editable=False)  # the month for which limits were already copied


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
