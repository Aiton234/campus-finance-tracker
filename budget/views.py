import csv
import datetime as dt

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from .forms import CategoryForm, CategoryLimitForm, LimitForm, RegisterForm, TransactionForm
from .models import Category, CategoryLimit, Currency, Transaction
from .services import (
    create_default_categories,
    current_usd_rate,
    first_of_month,
    from_kzt,
    month_summary,
    next_month,
    prev_month,
)

PAGE_SIZE = 50  # transactions shown before "Show all"; keeps the dashboard fast with thousands of rows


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


def _display_currency(request) -> str:
    chosen = request.GET.get("cur")
    if chosen in Currency.values:
        request.session["currency"] = chosen
    return request.session.get("currency", Currency.KZT)


def _context(request, month, form=None, limit_form=None, cat_limit_form=None, editing=None):
    currency = _display_currency(request)
    rate = current_usd_rate()
    summary = month_summary(request.user, month)
    show_all = request.GET.get("all") == "1"
    qs = Transaction.objects.filter(user=request.user, date__gte=month, date__lt=next_month(month)).select_related(
        "category"
    )
    transactions = list(qs if show_all else qs[:PAGE_SIZE])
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
        "is_current_month": month == first_of_month(dt.date.today()),
        "summary": summary,
        "transactions": transactions,
        "hidden_count": 0 if show_all else max(summary["count"] - PAGE_SIZE, 0),
        "chart": chart,
        "form": form or TransactionForm(user=request.user),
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


@login_required
def dashboard(request):
    return _render_dashboard(request, _parse_month(request.GET.get("month")))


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


def _csv_safe(value: str) -> str:
    """Stop spreadsheet formula injection: cells starting with = + - @ are prefixed."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@login_required
@require_http_methods(["GET"])
def export_csv(request):
    month = _parse_month(request.GET.get("month"))
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="studybudget-{month:%Y-%m}.csv"'
    writer = csv.writer(response)
    writer.writerow(["date", "type", "category", "amount", "currency", "amount_kzt", "note"])
    rows = Transaction.objects.filter(user=request.user, date__gte=month, date__lt=next_month(month)).select_related("category")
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
