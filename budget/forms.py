import datetime as dt

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _

from .models import Category, CategoryLimit, Kind, MonthlyLimit, Transaction
from .services import current_usd_rate, first_of_month, to_kzt


class TransactionForm(forms.ModelForm):
    class Meta:
        model = Transaction
        fields = ["kind", "amount", "currency", "category", "date", "note"]
        labels = {
            "kind": _("Type"),
            "amount": _("Amount"),
            "currency": _("Currency"),
            "category": _("Category"),
            "date": _("Date"),
            "note": _("Note"),
        }
        widgets = {
            "kind": forms.RadioSelect,
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01", "placeholder": "0", "inputmode": "decimal"}),
            "note": forms.TextInput(attrs={"placeholder": _("e.g. lunch at the canteen")}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["category"].queryset = Category.objects.filter(user=user)
        self.fields["category"].required = False
        self.fields["category"].empty_label = _("Choose…")
        self.fields["kind"].choices = [(Kind.EXPENSE, Kind.EXPENSE.label), (Kind.INCOME, Kind.INCOME.label)]
        self.initial.setdefault("date", dt.date.today())

    def clean_date(self):
        value = self.cleaned_data["date"]
        if value > dt.date.today() + dt.timedelta(days=1):
            raise forms.ValidationError(_("The date cannot be in the future."))
        return value

    def clean(self):
        data = super().clean()
        if data.get("kind") == Kind.EXPENSE and not data.get("category"):
            self.add_error("category", _("Choose a category for an expense."))
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.user = self.user
        if not obj.usd_rate:  # new record: snapshot today's rate; an edit keeps the rate from entry time
            obj.usd_rate = current_usd_rate()
        obj.amount_kzt = to_kzt(obj.amount, obj.currency, obj.usd_rate)
        if obj.kind == Kind.INCOME:
            obj.category = None
        if commit:
            obj.save()
        return obj


class LimitForm(forms.Form):
    amount = forms.DecimalField(
        min_value=1,
        max_digits=14,
        decimal_places=2,
        label=_("Monthly limit (₸)"),
        widget=forms.NumberInput(attrs={"placeholder": _("Limit in ₸"), "inputmode": "decimal"}),
    )

    def save(self, user, month: dt.date):
        MonthlyLimit.objects.update_or_create(
            user=user, month=first_of_month(month), defaults={"amount_kzt": self.cleaned_data["amount"]}
        )


class CategoryLimitForm(forms.Form):
    category = forms.ModelChoiceField(queryset=Category.objects.none(), label=_("Category"))
    amount = forms.DecimalField(
        min_value=1,
        max_digits=14,
        decimal_places=2,
        label=_("Limit (₸)"),
        widget=forms.NumberInput(attrs={"placeholder": _("Limit in ₸"), "inputmode": "decimal"}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(user=user)
        self.fields["category"].empty_label = _("Category…")

    def save(self, month: dt.date):
        CategoryLimit.objects.update_or_create(
            category=self.cleaned_data["category"],
            month=first_of_month(month),
            defaults={"amount_kzt": self.cleaned_data["amount"]},
        )


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name"]
        labels = {"name": _("Name")}
        widgets = {"name": forms.TextInput(attrs={"placeholder": _("e.g. Coffee"), "autocomplete": "off"})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if not name:
            raise forms.ValidationError(_("Enter a name."))
        taken = Category.objects.filter(user=self.user, name__iexact=name).exclude(pk=self.instance.pk)
        if taken.exists():
            raise forms.ValidationError(_("You already have this category."))
        return name

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.user = self.user
        if commit:
            obj.save()
        return obj


class RegisterForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username"]


class StatementUploadForm(forms.Form):
    MAX_SIZE = 5 * 1024 * 1024
    file = forms.FileField(
        label=_("Statement file"),
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,.txt,.csv,application/pdf"}),
    )

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size > self.MAX_SIZE:
            raise forms.ValidationError(_("The file is too large (max 5 MB)."))
        if not f.name.lower().endswith((".pdf", ".txt", ".csv")):
            raise forms.ValidationError(_("Upload a PDF statement (or a .txt/.csv file)."))
        return f
