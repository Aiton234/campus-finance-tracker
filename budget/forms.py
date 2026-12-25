import datetime as dt

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from . import throttle
from .models import Attempt, Category, CategoryLimit, Kind, MonthlyLimit, Preferences, RecurringPayment, Transaction
from .planning import first_month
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


class RecurringForm(forms.ModelForm):
    class Meta:
        model = RecurringPayment
        fields = ["kind", "name", "amount", "currency", "category", "day"]
        labels = {
            "kind": _("Type"),
            "name": _("Name"),
            "amount": _("Amount"),
            "currency": _("Currency"),
            "category": _("Category"),
            "day": _("Day of the month"),
        }
        help_texts = {"day": _("From 1 to 31. In shorter months it is the last day.")}
        widgets = {
            "kind": forms.RadioSelect,
            "name": forms.TextInput(attrs={"placeholder": _("e.g. Dormitory"), "autocomplete": "off"}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "0.01", "placeholder": "0", "inputmode": "decimal"}),
            "day": forms.NumberInput(attrs={"min": 1, "max": 31, "placeholder": "1", "inputmode": "numeric"}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["category"].queryset = Category.objects.filter(user=user)
        self.fields["category"].empty_label = _("Choose…")
        self.fields["kind"].choices = [(Kind.EXPENSE, Kind.EXPENSE.label), (Kind.INCOME, Kind.INCOME.label)]

    def clean(self):
        data = super().clean()
        if data.get("kind") == Kind.EXPENSE and not data.get("category"):
            self.add_error("category", _("Choose a category for an expense."))
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.user = self.user
        if obj.kind == Kind.INCOME:
            obj.category = None
        if obj.pk is None:
            obj.start = first_month(obj.day, dt.date.today())
        if commit:
            obj.save()
        return obj


class PreferencesForm(forms.ModelForm):
    class Meta:
        model = Preferences
        fields = [
            "theme",
            "display_currency",
            "entry_currency",
            "page_size",
            "first_warning",
            "second_warning",
            "carry_limits",
            "plan_ahead",
            "show_comparison",
        ]
        labels = {
            "theme": _("Theme"),
            "display_currency": _("Show amounts in"),
            "entry_currency": _("Currency of new transactions"),
            "page_size": _("Transactions on the page"),
            "first_warning": _("First warning"),
            "second_warning": _("Second warning"),
            "carry_limits": _("Repeat limits every month"),
            "plan_ahead": _("Set aside money for regular payments"),
            "show_comparison": _("Compare with previous months"),
        }
        help_texts = {
            "page_size": _("The rest opens with the “Show more” button."),
            "first_warning": _("Yellow, when this part of a limit is spent."),
            "second_warning": _("Orange. The red warning at 100% is always on."),
            "carry_limits": _("When a new month starts, the limits of the previous one are copied."),
            "plan_ahead": _("The amount per day does not include payments that are still ahead this month."),
            "show_comparison": _("A block with the last six months on the overview page."),
        }


class RegisterForm(UserCreationForm):
    email = forms.EmailField(
        label=_("E-mail (optional)"),
        required=False,
        help_text=_("Used only to restore access if you forget your password."),
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username", "email"]


def _too_many(minutes: int) -> forms.ValidationError:
    return forms.ValidationError(
        ngettext(
            "Too many attempts. Try again in %(n)s minute.", "Too many attempts. Try again in %(n)s minutes.", minutes
        )
        % {"n": minutes},
        code="throttled",
    )


class LoginForm(AuthenticationForm):
    """Tells a blocked visitor how long to wait. The block itself is in ThrottledBackend."""

    def clean(self):
        name = self.cleaned_data.get("username")
        if name and (minutes := throttle.minutes_left(Attempt.LOGIN, name, self.request)):
            raise _too_many(minutes)
        return super().clean()


class ResetRequestForm(PasswordResetForm):
    """Limits reset letters, so nobody can flood a mailbox through this form."""

    def __init__(self, *args, request, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request

    def clean(self):
        data = super().clean()
        if email := data.get("email"):
            if minutes := throttle.minutes_left(Attempt.RESET, email, self.request):
                raise _too_many(minutes)
            throttle.record(Attempt.RESET, email, self.request)
        return data


class ConfirmPasswordForm(forms.Form):
    """Asks for the current password before a dangerous action."""

    password = forms.CharField(
        label=_("Current password"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError(_("Wrong password."))
        return password


class EmailForm(ConfirmPasswordForm):
    """The address can be used to reset the password, so changing it needs the password too."""

    email = forms.EmailField(label=_("E-mail"), required=False)
    field_order = ["email", "password"]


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
