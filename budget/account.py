"""Account pages: e-mail, password change and reset, deleting data and the account."""

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from . import throttle
from .forms import ConfirmPasswordForm, EmailForm, LoginForm, ResetRequestForm
from .models import CategoryLimit, MerchantRule, MonthlyLimit, RecurringPayment, Transaction
from .views import SESSION_KEY


def _page(request, **forms):
    context = {
        "email_form": EmailForm(user=request.user, initial={"email": request.user.email}),
        "data_form": ConfirmPasswordForm(user=request.user, auto_id="data_%s"),
        "account_form": ConfirmPasswordForm(user=request.user, auto_id="account_%s"),
        "transaction_count": Transaction.objects.filter(user=request.user).count(),
    }
    return render(request, "account/account.html", context | forms)


@login_required
@require_GET
def account(request):
    return _page(request)


@login_required
@require_POST
def change_email(request):
    form = EmailForm(request.POST, user=request.user)
    if not form.is_valid():
        return _page(request, email_form=form)
    request.user.email = form.cleaned_data["email"]
    request.user.save(update_fields=["email"])
    messages.success(request, _("E-mail saved."))
    return redirect("account")


@login_required
@require_POST
def delete_data(request):
    """Remove everything about the user's money; the account and the category names stay."""
    form = ConfirmPasswordForm(request.POST, user=request.user, auto_id="data_%s")
    if not form.is_valid():
        return _page(request, data_form=form)
    with transaction.atomic():
        Transaction.objects.filter(user=request.user).delete()
        MonthlyLimit.objects.filter(user=request.user).delete()
        CategoryLimit.objects.filter(category__user=request.user).delete()
        MerchantRule.objects.filter(user=request.user).delete()
        RecurringPayment.objects.filter(user=request.user).delete()
    request.session.pop(SESSION_KEY, None)  # an uploaded statement that was not confirmed yet
    messages.success(request, _("Your data has been deleted."))
    return redirect("dashboard")


@login_required
@require_POST
def delete_account(request):
    form = ConfirmPasswordForm(request.POST, user=request.user, auto_id="account_%s")
    if not form.is_valid():
        return _page(request, account_form=form)
    user = request.user
    logout(request)  # also destroys the session
    user.delete()  # categories, transactions, limits and rules are deleted with the user
    messages.success(request, _("Your account has been deleted."))
    return redirect("login")


class Login(auth_views.LoginView):
    form_class = LoginForm


class PasswordChange(auth_views.PasswordChangeView):
    template_name = "account/password_change.html"
    success_url = reverse_lazy("account")

    def form_valid(self, form):
        messages.success(self.request, _("Password changed."))
        return super().form_valid(form)


class PasswordReset(auth_views.PasswordResetView):
    form_class = ResetRequestForm
    template_name = "account/password_reset.html"
    email_template_name = "account/password_reset_email.txt"
    subject_template_name = "account/password_reset_subject.txt"

    def get_form_kwargs(self):
        return super().get_form_kwargs() | {"request": self.request}


class PasswordResetDone(auth_views.PasswordResetDoneView):
    template_name = "account/password_reset_done.html"


class PasswordResetConfirm(auth_views.PasswordResetConfirmView):
    template_name = "account/password_reset_confirm.html"
    success_url = reverse_lazy("login")

    def form_valid(self, form):
        response = super().form_valid(form)
        throttle.clear_login(self.user.get_username())
        messages.success(self.request, _("Password changed. You can log in now."))
        return response
