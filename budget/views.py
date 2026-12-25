import csv
import datetime as dt
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    CategoryForm,
    CategoryLimitForm,
    LimitForm,
    PreferencesForm,
    RecurringForm,
    RegisterForm,
    StatementUploadForm,
    TransactionForm,
)
from .importers import Categorizer, merchant_key, parse_receipt_qr, parse_statement_text, pdf_to_text
from .models import (
    Category,
    CategoryLimit,
    Currency,
    Kind,
    MerchantRule,
    Preferences,
    RecurringDone,
    RecurringPayment,
    Transaction,
)
from .planning import carry_over_limits, compare_months, due_date, month_payments, planned_expenses, record_payment
from .services import (
    create_default_categories,
    current_usd_rate,
    daily_allowance,
    first_of_month,
    from_kzt,
    get_preferences,
    month_summary,
    next_month,
    prev_month,
    to_kzt,
)


def register(request):
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        create_default_categories(user)
        login(request, user)
        return redirect("dashboard")
    return render(request, "registration/register.html", {"form": form})


def _parse_month(value: str | None) -> dt.date:
    try:
        return first_of_month(dt.datetime.strptime(value or "", "%Y-%m").date())
    except ValueError:
        return first_of_month(dt.date.today())


def _display_currency(request, prefs) -> str:
    chosen = request.GET.get("cur")
    if chosen in Currency.values:
        request.session["currency"] = chosen
    return request.session.get("currency", prefs.display_currency)


def _context(request, month, form=None, limit_form=None, cat_limit_form=None, editing=None):
    today = dt.date.today()
    prefs = get_preferences(request.user)
    currency = _display_currency(request, prefs)
    rate = current_usd_rate()
    summary = month_summary(request.user, month, (prefs.first_warning, prefs.second_warning))
    is_current = month == first_of_month(today)
    payments = month_payments(request.user, today, rate) if is_current else []
    planned = planned_expenses(payments) if prefs.plan_ahead else 0
    remaining = summary["remaining"]
    show_all = request.GET.get("all") == "1"
    qs = Transaction.objects.filter(user=request.user, date__gte=month, date__lt=next_month(month)).select_related(
        "category"
    )
    transactions = list(qs if show_all else qs[: prefs.page_size])
    chart = {
        "labels": [name for name, _total in summary["by_category"]],
        "values": [float(from_kzt(total, currency, rate)) for _name, total in summary["by_category"]],
        "colors": [(cid or 0) % 8 for cid in summary["by_category_ids"]],
        "currency": currency,
    }
    expense = summary["expense"] or 1
    chart_rows = [
        {"id": cid or 0, "name": name, "total": total, "pct": total / expense * 100}
        for cid, (name, total) in zip(summary["by_category_ids"], summary["by_category"], strict=True)
    ]
    return {
        "month": month,
        "chart_rows": chart_rows,
        "month_key": month.strftime("%Y-%m"),
        "prev_key": prev_month(month).strftime("%Y-%m"),
        "next_key": next_month(month).strftime("%Y-%m"),
        "is_current_month": is_current,
        "summary": summary,
        "daily": daily_allowance(remaining - planned, month, today) if remaining is not None else None,
        "planned": planned,
        "shortage": planned - remaining if remaining and 0 < remaining < planned else None,
        "payments": payments,
        "comparison": compare_months(request.user, month, today) if prefs.show_comparison else None,
        "transactions": transactions,
        "hidden_count": 0 if show_all else max(summary["count"] - prefs.page_size, 0),
        "chart": chart,
        "form": form or TransactionForm(user=request.user, initial={"currency": prefs.entry_currency}),
        "editing": editing,
        "limit_form": limit_form or LimitForm(),
        "cat_limit_form": cat_limit_form or CategoryLimitForm(user=request.user),
        "display_currency": currency,
        "usd_rate": rate,
    }


def _render_dashboard(request, month, **kwargs):
    ctx = _context(request, month, **kwargs)
    template = "budget/_dashboard.html" if request.headers.get("HX-Request") else "budget/dashboard.html"
    return render(request, template, ctx)


def _prefill_form(request):
    """Pre-fill the add form from a scanned receipt (?amount=...&date=...&note=...). Values are only
    used as initial data, so they are validated again when the user presses Save."""
    keys = ("amount", "date", "note", "kind")
    initial = {k: request.GET[k][:200] for k in keys if request.GET.get(k)}
    return TransactionForm(user=request.user, initial=initial) if initial else None


@login_required
def dashboard(request):
    if carry_over_limits(request.user, get_preferences(request.user), dt.date.today()):
        messages.success(request, _("New month: the limits of the previous one were copied."))
    return _render_dashboard(request, _parse_month(request.GET.get("month")), form=_prefill_form(request))


@login_required
@require_POST
def add_transaction(request):
    month = _parse_month(request.POST.get("month"))
    form = TransactionForm(request.POST, user=request.user)
    if form.is_valid():
        obj = form.save()
        month = first_of_month(obj.date)
        form = None
        messages.success(request, _("Transaction saved."))
    return _render_dashboard(request, month, form=form)


@login_required
@require_http_methods(["GET", "POST"])
def edit_transaction(request, pk):
    obj = get_object_or_404(Transaction, pk=pk, user=request.user)  # owner check
    month = first_of_month(obj.date)
    if request.method == "GET":
        form = TransactionForm(instance=obj, user=request.user)
        return _render_dashboard(request, month, form=form, editing=obj)
    form = TransactionForm(request.POST, instance=obj, user=request.user)
    if form.is_valid():
        obj = form.save()
        messages.success(request, _("Changes saved."))
        return _render_dashboard(request, first_of_month(obj.date))
    return _render_dashboard(request, month, form=form, editing=obj)


@login_required
@require_POST
def delete_transaction(request, pk):
    obj = get_object_or_404(Transaction, pk=pk, user=request.user)  # owner check
    month = first_of_month(obj.date)
    obj.delete()
    return _render_dashboard(request, month)


@login_required
@require_POST
def set_limit(request):
    month = _parse_month(request.POST.get("month"))
    form = LimitForm(request.POST)
    if form.is_valid():
        form.save(request.user, month)
        form = None
    return _render_dashboard(request, month, limit_form=form)


@login_required
@require_POST
def set_category_limit(request):
    month = _parse_month(request.POST.get("month"))
    form = CategoryLimitForm(request.POST, user=request.user)  # only own categories are valid choices
    if form.is_valid():
        form.save(month)
        form = None
    return _render_dashboard(request, month, cat_limit_form=form)


@login_required
@require_POST
def delete_category_limit(request, pk):
    obj = get_object_or_404(CategoryLimit, pk=pk, category__user=request.user)
    month = obj.month
    obj.delete()
    return _render_dashboard(request, month)


@login_required
@require_http_methods(["GET", "POST"])
def categories(request):
    form = CategoryForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Category added."))
        return redirect("categories")
    rows = Category.objects.filter(user=request.user).annotate(uses=Count("transaction"))
    return render(request, "budget/categories.html", {"form": form, "categories": rows})


@login_required
@require_POST
def rename_category(request, pk):
    obj = get_object_or_404(Category, pk=pk, user=request.user)
    form = CategoryForm(request.POST, instance=obj, user=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, _("Category renamed."))
    else:
        messages.error(request, "; ".join(form.errors.get("name", [])))
    return redirect("categories")


@login_required
@require_POST
def delete_category(request, pk):
    obj = get_object_or_404(Category, pk=pk, user=request.user)
    obj.delete()  # transactions keep their amounts and become "uncategorised"
    messages.success(request, _("Category deleted."))
    return redirect("categories")


# --- Regular payments ------------------------------------------------------------


def _recurring_page(request, form, editing=None):
    today = dt.date.today()
    payments = list(RecurringPayment.objects.filter(user=request.user).select_related("category"))
    month = first_of_month(today)
    done = set(RecurringDone.objects.filter(payment__user=request.user, month=month).values_list("payment_id", flat=True))
    for p in payments:  # the next date that still needs attention
        p.next_due = due_date(p.day, max(p.start, next_month(month) if p.pk in done else month))
    return render(request, "budget/recurring.html", {"form": form, "payments": payments, "editing": editing})


@login_required
@require_http_methods(["GET", "POST"])
def recurring(request):
    form = RecurringForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Payment added."))
        return redirect("recurring")
    return _recurring_page(request, form)


@login_required
@require_http_methods(["GET", "POST"])
def edit_recurring(request, pk):
    obj = get_object_or_404(RecurringPayment, pk=pk, user=request.user)
    form = RecurringForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Changes saved."))
        return redirect("recurring")
    return _recurring_page(request, form, editing=obj)


@login_required
@require_POST
def delete_recurring(request, pk):
    get_object_or_404(RecurringPayment, pk=pk, user=request.user).delete()  # recorded transactions stay
    messages.success(request, _("Payment deleted."))
    return redirect("recurring")


@login_required
@require_POST
def pay_recurring(request, pk):
    """mode=add records the payment as a transaction, mode=mark only marks it, mode=undo removes such a mark."""
    today = dt.date.today()
    month = first_of_month(today)
    payment = get_object_or_404(RecurringPayment, pk=pk, user=request.user, start__lte=month)
    mode = request.POST.get("mode")
    if mode == "undo":  # a mark with a transaction is removed by deleting the transaction
        RecurringDone.objects.filter(payment=payment, month=month, transaction=None).delete()
    elif mode in ("add", "mark") and record_payment(payment, today, current_usd_rate(), create=mode == "add"):
        messages.success(request, _("Transaction saved.") if mode == "add" else _("Marked as paid."))
    return _render_dashboard(request, month)


# --- Settings ----------------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def preferences(request):
    form = PreferencesForm(request.POST or None, instance=get_preferences(request.user))
    if request.method == "POST" and form.is_valid():
        prefs = form.save()
        request.session["currency"] = prefs.display_currency
        messages.success(request, _("Settings saved."))
        return redirect("preferences")
    return render(request, "account/preferences.html", {"form": form})


@login_required
@require_POST
def reset_preferences(request):
    old = Preferences.objects.filter(user=request.user).first()
    if old:  # keep the note that this month's limits were already copied
        Preferences(pk=old.pk, user=request.user, limits_carried=old.limits_carried).save()
    request.session.pop("currency", None)
    messages.success(request, _("Default settings restored."))
    return redirect("preferences")


# --- Bank statement import -----------------------------------------------------

SESSION_KEY = "statement_import"


def _is_duplicate(user, row) -> bool:
    return Transaction.objects.filter(
        user=user, date=row.date, kind=row.kind, amount_kzt=row.amount, currency=Currency.KZT, note=row.description[:200]
    ).exists()


@login_required
@require_http_methods(["GET", "POST"])
def import_statement(request):
    form = StatementUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        data = upload.read()
        try:
            if upload.name.lower().endswith(".pdf"):
                text = pdf_to_text(data)
            else:
                text = data.decode("utf-8-sig", errors="strict") if _is_utf8(data) else data.decode("cp1251")
        except ValueError:
            form.add_error("file", _("Could not read this file. Download the statement from Kaspi as PDF and try again."))
        else:
            rows = parse_statement_text(text)
            if not rows:
                form.add_error("file", _("No operations found in this file. Is it a Kaspi Gold statement?"))
            else:
                categorizer = Categorizer(request.user)
                preview = []
                for row in rows:
                    suggested = categorizer.suggest(row)
                    preview.append(
                        {
                            "date": row.date.isoformat(),
                            "kind": row.kind,
                            "amount": str(row.amount),
                            "description": row.description[:200],
                            "suggested": suggested.pk if suggested else None,
                            "duplicate": _is_duplicate(request.user, row),
                        }
                    )
                request.session[SESSION_KEY] = preview
                return redirect("import_review")
    return render(request, "budget/import.html", {"form": form})


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


@login_required
@require_http_methods(["GET", "POST"])
def import_review(request):
    preview = request.session.get(SESSION_KEY)
    if not preview:
        return redirect("import_statement")
    categories = {c.pk: c for c in Category.objects.filter(user=request.user)}
    if request.method == "POST":
        rate = current_usd_rate()
        created, months = 0, []
        for i, row in enumerate(preview):
            if request.POST.get(f"use_{i}") != "on":
                continue
            category = None
            if row["kind"] == Kind.EXPENSE:
                try:
                    category = categories.get(int(request.POST.get(f"cat_{i}", "")))
                except ValueError:
                    category = None
                key = merchant_key(row["description"])
                if category and key and category.pk != row["suggested"]:  # learn from the user's correction
                    MerchantRule.objects.update_or_create(user=request.user, keyword=key, defaults={"category": category})
            amount = Transaction._meta.get_field("amount").to_python(row["amount"])
            Transaction.objects.create(
                user=request.user,
                kind=row["kind"],
                amount=amount,
                currency=Currency.KZT,
                usd_rate=rate,
                amount_kzt=to_kzt(amount, Currency.KZT, rate),
                date=dt.date.fromisoformat(row["date"]),
                category=category,
                note=row["description"],
            )
            created += 1
            months.append(row["date"][:7])
        del request.session[SESSION_KEY]
        messages.success(request, _("Imported %(n)s operations.") % {"n": created})
        month = max(months) if months else ""
        return redirect(f"{reverse('dashboard')}?month={month}" if month else "dashboard")
    rows = [
        {**row, "i": i, "category": categories.get(row["suggested"]), "amount_dec": row["amount"]}
        for i, row in enumerate(preview)
    ]
    stats = {
        "total": len(rows),
        "auto": sum(1 for r in rows if r["category"]),
        "duplicates": sum(1 for r in rows if r["duplicate"]),
    }
    return render(
        request,
        "budget/import_review.html",
        {"rows": rows, "categories": categories.values(), "stats": stats, "display_currency": "KZT"},
    )


@login_required
@require_POST
def import_cancel(request):
    request.session.pop(SESSION_KEY, None)
    return redirect("dashboard")


# --- Receipt QR scan -------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def scan_receipt(request):
    error = None
    if request.method == "POST":
        try:
            receipt = parse_receipt_qr(request.POST.get("qr", ""))
        except ValueError:
            error = _("This QR code is not a fiscal receipt. Scan the QR code printed at the bottom of a store receipt.")
        else:
            note = _("Receipt") + (f" ({receipt.source})" if receipt.source else "")
            params = urlencode(
                {
                    "month": receipt.date.strftime("%Y-%m"),
                    "amount": str(receipt.amount),
                    "date": receipt.date.isoformat(),
                    "note": note,
                    "kind": Kind.INCOME if receipt.is_refund else Kind.EXPENSE,
                }
            )
            messages.success(request, _("Receipt read. Choose a category and press Save."))
            return redirect(f"{reverse('dashboard')}?{params}#txform")
    return render(request, "budget/scan.html", {"error": error})


def _csv_safe(value: str) -> str:
    """Stop spreadsheet formula injection: cells starting with = + - @ are prefixed."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@login_required
@require_http_methods(["GET"])
def export_csv(request):
    """One month, or everything with ?month=all."""
    rows = Transaction.objects.filter(user=request.user).select_related("category")
    if request.GET.get("month") == "all":
        name = "all"
    else:
        month = _parse_month(request.GET.get("month"))
        name = f"{month:%Y-%m}"
        rows = rows.filter(date__gte=month, date__lt=next_month(month))
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="studybudget-{name}.csv"'
    response.write("\ufeff")  # without this mark Excel shows Cyrillic text as garbage
    writer = csv.writer(response)
    writer.writerow(["date", "type", "category", "amount", "currency", "amount_kzt", "note"])
    for t in rows:
        writer.writerow(
            [
                t.date,
                t.kind,
                _csv_safe(t.category.name if t.category else ""),
                t.amount,
                t.currency,
                t.amount_kzt,
                _csv_safe(t.note),
            ]
        )
    return response
