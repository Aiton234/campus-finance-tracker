"""Business logic kept out of views so it is easy to unit-test."""

import datetime as dt
import urllib.request
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from defusedxml import ElementTree  # safe against XML bombs / external entities
from django.conf import settings
from django.db.models import Sum
from django.utils.translation import gettext, gettext_noop

from .models import Category, CategoryLimit, Currency, ExchangeRate, Kind, MonthlyLimit, Preferences, Transaction

CENT = Decimal("0.01")
# Default warnings from the charter (F6), same as Spendee: 75%, 90% and 100% of a limit.
# The first two can be changed in the settings.
WARNINGS = (75, 90)
DEFAULT_CATEGORIES = [
    gettext_noop("Food"),
    gettext_noop("Transport"),
    gettext_noop("Housing"),
    gettext_noop("Education"),
    gettext_noop("Entertainment"),
    gettext_noop("Health"),
    gettext_noop("Other"),
]


def quantize(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def to_kzt(amount: Decimal, currency: str, usd_rate: Decimal) -> Decimal:
    if currency == Currency.USD:
        return quantize(Decimal(amount) * Decimal(usd_rate))
    return quantize(Decimal(amount))


def from_kzt(amount_kzt: Decimal, currency: str, usd_rate: Decimal) -> Decimal:
    if currency == Currency.USD:
        return quantize(Decimal(amount_kzt) / Decimal(usd_rate))
    return quantize(Decimal(amount_kzt))


def current_usd_rate() -> Decimal:
    latest = ExchangeRate.objects.first()
    return latest.usd_kzt if latest else Decimal(settings.FALLBACK_USD_KZT)


def first_of_month(day: dt.date) -> dt.date:
    return day.replace(day=1)


def next_month(day: dt.date) -> dt.date:
    return (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1)


def prev_month(day: dt.date) -> dt.date:
    return (day.replace(day=1) - dt.timedelta(days=1)).replace(day=1)


def create_default_categories(user) -> None:
    """Starter categories in the language the user registered in (they can rename them later)."""
    Category.objects.bulk_create(
        [Category(user=user, name=gettext(n)) for n in DEFAULT_CATEGORIES], ignore_conflicts=True
    )


def get_preferences(user) -> Preferences:
    """The user's settings; the defaults are not written to the database until something is saved."""
    return Preferences.objects.filter(user=user).first() or Preferences(user=user)


def limit_status(spent: Decimal, limit: Decimal | None, warnings: tuple[int, int] = WARNINGS) -> dict:
    """Compare spending with a limit.

    `level` is the highest threshold reached (0, 75, 90 or 100 by default). `status` is one of
    "ok", "warn1", "warn2", "reached" (exactly 100%) or "exceeded" (more than 100%).
    The exact percentage is compared, the rounded one is only for display."""
    if not limit:
        return {"limit": None, "percent": None, "level": 0, "status": None, "remaining": None, "over": None}
    exact = Decimal(spent) / Decimal(limit) * 100
    level = max((t for t in (*warnings, 100) if exact >= t), default=0)
    if spent > limit:
        status = "exceeded"
    elif level == 100:
        status = "reached"
    elif level:
        status = "warn2" if level == warnings[1] else "warn1"
    else:
        status = "ok"
    return {
        "limit": limit,
        "percent": exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP),
        "bar": min(int(exact), 100),
        "level": level,
        "status": status,
        "remaining": limit - spent,
        "over": max(spent - limit, Decimal("0")),
    }


def daily_allowance(remaining: Decimal | None, month: dt.date, today: dt.date) -> dict | None:
    """How much can be spent per day until the end of the month, today included.

    None when it makes no sense: no limit, nothing left, or not the current month. Rounded
    down to whole tenge, so that following it does not lead over the limit."""
    if remaining is None or remaining <= 0 or first_of_month(month) != first_of_month(today):
        return None
    days = (next_month(today) - today).days
    return {"days": days, "amount": (remaining / days).quantize(Decimal("1"), rounding=ROUND_DOWN)}


def month_summary(user, month: dt.date, warnings: tuple[int, int] = WARNINGS) -> dict:
    """Totals, limit status and per-category expenses for one month (all in KZT)."""
    month = first_of_month(month)
    rows = Transaction.objects.filter(user=user, date__gte=month, date__lt=next_month(month))
    income = rows.filter(kind=Kind.INCOME).aggregate(s=Sum("amount_kzt"))["s"] or Decimal("0")
    expense = rows.filter(kind=Kind.EXPENSE).aggregate(s=Sum("amount_kzt"))["s"] or Decimal("0")
    spent_by_id = dict(
        rows.filter(kind=Kind.EXPENSE).values_list("category_id").annotate(total=Sum("amount_kzt")).order_by()
    )
    names = dict(Category.objects.filter(user=user).values_list("id", "name"))
    by_category = sorted(
        ((cid, names.get(cid, "—"), total) for cid, total in spent_by_id.items()), key=lambda r: (-r[2], r[1])
    )
    limit_obj = MonthlyLimit.objects.filter(user=user, month=month).first()
    cat_limits = CategoryLimit.objects.filter(category__user=user, month=month).values_list("pk", "category_id", "amount_kzt")
    category_budgets = []
    for limit_id, cid, amount in cat_limits:
        spent = spent_by_id.get(cid, Decimal("0"))
        category_budgets.append(
            {"id": cid, "limit_id": limit_id, "name": names[cid], "spent": spent, **limit_status(spent, amount, warnings)}
        )
    category_budgets.sort(key=lambda b: (-b["percent"], b["name"]))
    return {
        "month": month,
        "income": income,
        "expense": expense,
        "balance": income - expense,
        **limit_status(expense, limit_obj.amount_kzt if limit_obj else None, warnings),
        "by_category": [(name, total) for _cid, name, total in by_category],
        "by_category_ids": [cid for cid, _name, _total in by_category],
        "category_budgets": category_budgets,
        "count": rows.count(),
    }


# --- Exchange rates from the National Bank of Kazakhstan -------------------


def parse_nbrk_usd_rate(xml_bytes: bytes) -> Decimal:
    """Read the USD rate from the NBRK RSS/XML feed. Raises ValueError if absent."""
    root = ElementTree.fromstring(xml_bytes)
    for item in root.iter("item"):
        if (item.findtext("title") or "").strip() == "USD":
            rate = Decimal((item.findtext("description") or "").strip().replace(",", "."))
            if rate <= 0:
                raise ValueError("Non-positive USD rate in feed")
            return rate
    raise ValueError("USD not found in feed")


def fetch_and_store_usd_rate(day: dt.date | None = None) -> ExchangeRate:
    day = day or dt.date.today()
    url = settings.NBRK_RATES_URL.format(date=day.strftime("%d.%m.%Y"))
    if not url.startswith("https://"):
        raise ValueError("Rates URL must use HTTPS")
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310  # nosec B310 - https enforced above
        rate = parse_nbrk_usd_rate(response.read(1_000_000))
    obj, _ = ExchangeRate.objects.update_or_create(date=day, defaults={"usd_kzt": rate})
    return obj
