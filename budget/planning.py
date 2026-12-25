"""Regular payments, carrying limits over to a new month, and comparing months."""

import calendar
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import TruncMonth

from .models import CategoryLimit, Kind, MonthlyLimit, Preferences, RecurringDone, RecurringPayment, Transaction
from .services import first_of_month, prev_month, to_kzt

ZERO = Decimal("0")


# --- Regular payments ------------------------------------------------------------


def due_date(day: int, month: dt.date) -> dt.date:
    """Day 31 means the last day in shorter months."""
    return month.replace(day=min(day, calendar.monthrange(month.year, month.month)[1]))


def first_month(day: int, today: dt.date) -> dt.date:
    """A new payment starts this month, or the next one if its day has already passed."""
    month = first_of_month(today)
    return month if due_date(day, month) >= today else first_of_month(month + dt.timedelta(days=32))


def month_payments(user, today: dt.date, usd_rate: Decimal) -> list[dict]:
    """Regular payments of the current month: what is still ahead first, then what is done."""
    month = first_of_month(today)
    done = {d.payment_id: d for d in RecurringDone.objects.filter(payment__user=user, month=month)}
    rows = []
    for p in RecurringPayment.objects.filter(user=user, start__lte=month).select_related("category"):
        due = due_date(p.day, month)
        rows.append(
            {
                "payment": p,
                "due": due,
                "days": (due - today).days,
                "late": max((today - due).days, 0),
                "amount_kzt": to_kzt(p.amount, p.currency, usd_rate),
                "done": done.get(p.pk),
            }
        )
    rows.sort(key=lambda r: (r["done"] is not None, r["due"], r["payment"].name))
    return rows


def planned_expenses(payments: list[dict]) -> Decimal:
    """Money that must still be paid this month (late payments included)."""
    return sum((r["amount_kzt"] for r in payments if not r["done"] and r["payment"].kind == Kind.EXPENSE), ZERO)


def record_payment(payment: RecurringPayment, today: dt.date, usd_rate: Decimal, *, create: bool) -> bool:
    """Mark this month's payment as done. With `create` a transaction is added as well; without it
    the user says that the operation is already in the list (for example, imported from the bank).
    Returns False if it was done before, so a double click cannot add the expense twice."""
    with transaction.atomic():
        mark, is_new = RecurringDone.objects.get_or_create(payment=payment, month=first_of_month(today))
        if is_new and create:
            mark.transaction = Transaction.objects.create(
                user=payment.user,
                kind=payment.kind,
                category=payment.category if payment.kind == Kind.EXPENSE else None,
                amount=payment.amount,
                currency=payment.currency,
                usd_rate=usd_rate,
                amount_kzt=to_kzt(payment.amount, payment.currency, usd_rate),
                date=today,
                note=payment.name,
            )
            mark.save(update_fields=["transaction"])
    return is_new


# --- Limits of a new month ---------------------------------------------------------


def carry_over_limits(user, prefs: Preferences, today: dt.date) -> bool:
    """Copy the limits of the latest earlier month when a new month starts. It happens once a month,
    so limits that the user removes afterwards do not come back. Returns True if something was copied."""
    month = first_of_month(today)
    if not prefs.carry_limits or prefs.limits_carried == month:
        return False
    with transaction.atomic():
        prefs, _created = Preferences.objects.get_or_create(user=user)
        prefs.limits_carried = month
        prefs.save(update_fields=["limits_carried"])
        totals = MonthlyLimit.objects.filter(user=user)
        by_category = CategoryLimit.objects.filter(category__user=user)
        if totals.filter(month=month).exists() or by_category.filter(month=month).exists():
            return False
        earlier = [q.filter(month__lt=month).order_by("-month").first() for q in (totals, by_category)]
        source = max((limit.month for limit in earlier if limit), default=None)
        if source is None:
            return False
        for limit in totals.filter(month=source):
            MonthlyLimit.objects.get_or_create(user=user, month=month, defaults={"amount_kzt": limit.amount_kzt})
        for limit in by_category.filter(month=source):
            CategoryLimit.objects.get_or_create(
                category_id=limit.category_id, month=month, defaults={"amount_kzt": limit.amount_kzt}
            )
    return True


# --- Comparing months ----------------------------------------------------------------


def _change(now: Decimal, before: Decimal) -> int | None:
    """Change in percent, or None when there is nothing to compare with."""
    return int(((now - before) / before * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if before else None


def compare_months(user, month: dt.date, today: dt.date, count: int = 6) -> dict | None:
    """Expenses of the last `count` months and the difference from the previous month.

    An unfinished month is compared with the same days of the previous one: 25 days against
    a whole month would always look like saving. None for a future month or without earlier expenses."""
    if month > today:
        return None
    months = [first_of_month(month)]
    for _ in range(count - 1):
        months.insert(0, prev_month(months[0]))
    before = months[-2]
    last_day = calendar.monthrange(month.year, month.month)[1]
    partial = first_of_month(today) == months[-1] and today.day < last_day
    day = today.day if partial else 31

    expenses = Transaction.objects.filter(user=user, kind=Kind.EXPENSE)
    totals = dict(
        expenses.filter(date__gte=months[0], date__lte=due_date(31, months[-1]))
        .annotate(m=TruncMonth("date"))
        .values_list("m")
        .annotate(total=Sum("amount_kzt"))
        .order_by()
    )
    if not any(totals.get(m) for m in months[:-1]):
        return None
    top = max(totals.values())
    # leading months from before the user started are not shown
    first = next(i for i, m in enumerate(months) if totals.get(m))
    history = [
        {"month": m, "total": totals.get(m, ZERO), "bar": int(totals.get(m, ZERO) / top * 100), "current": m == months[-1]}
        for m in months[first:]
    ]

    def by_category(start):
        rows = expenses.filter(date__gte=start, date__lte=due_date(day, start)).values_list("category_id", "category__name")
        return {cid: (name, total) for cid, name, total in rows.annotate(total=Sum("amount_kzt")).order_by()}

    now, then = by_category(months[-1]), by_category(before)
    changes = []
    for cid in now.keys() | then.keys():
        name = (now.get(cid) or then.get(cid))[0]
        a, b = now.get(cid, (name, ZERO))[1], then.get(cid, (name, ZERO))[1]
        if a != b:
            changes.append({"id": cid or 0, "name": name or "—", "now": a, "before": b, "diff": abs(a - b), "more": a > b})
    changes.sort(key=lambda c: (-c["diff"], c["name"]))
    total_now, total_then = (sum((t for _n, t in d.values()), ZERO) for d in (now, then))
    percent = _change(total_now, total_then)
    return {
        "history": history,
        "before": before,
        "until": due_date(day, before) if partial else None,
        "total_now": total_now,
        "total_before": total_then,
        "percent": percent,
        "percent_abs": abs(percent) if percent is not None else None,
        "changes": changes[:4],
    }
