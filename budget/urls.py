from django.contrib.auth import views as auth_views
from django.urls import path

from . import account, views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("transactions/add/", views.add_transaction, name="add_transaction"),
    path("transactions/<int:pk>/edit/", views.edit_transaction, name="edit_transaction"),
    path("transactions/<int:pk>/delete/", views.delete_transaction, name="delete_transaction"),
    path("limit/", views.set_limit, name="set_limit"),
    path("limit/category/", views.set_category_limit, name="set_category_limit"),
    path("limit/category/<int:pk>/delete/", views.delete_category_limit, name="delete_category_limit"),
    path("categories/", views.categories, name="categories"),
    path("categories/<int:pk>/rename/", views.rename_category, name="rename_category"),
    path("categories/<int:pk>/delete/", views.delete_category, name="delete_category"),
    path("payments/", views.recurring, name="recurring"),
    path("payments/<int:pk>/edit/", views.edit_recurring, name="edit_recurring"),
    path("payments/<int:pk>/delete/", views.delete_recurring, name="delete_recurring"),
    path("payments/<int:pk>/done/", views.pay_recurring, name="pay_recurring"),
    path("settings/", views.preferences, name="preferences"),
    path("settings/reset/", views.reset_preferences, name="reset_preferences"),
    path("import/", views.import_statement, name="import_statement"),
    path("import/review/", views.import_review, name="import_review"),
    path("import/cancel/", views.import_cancel, name="import_cancel"),
    path("scan/", views.scan_receipt, name="scan_receipt"),
    path("export.csv", views.export_csv, name="export_csv"),
    path("register/", views.register, name="register"),
    path("login/", account.Login.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("account/", account.account, name="account"),
    path("account/email/", account.change_email, name="change_email"),
    path("account/password/", account.PasswordChange.as_view(), name="password_change"),
    path("account/delete-data/", account.delete_data, name="delete_data"),
    path("account/delete/", account.delete_account, name="delete_account"),
    path("password-reset/", account.PasswordReset.as_view(), name="password_reset"),
    path("password-reset/sent/", account.PasswordResetDone.as_view(), name="password_reset_done"),
    path(
        "password-reset/<uidb64>/<token>/", account.PasswordResetConfirm.as_view(), name="password_reset_confirm"
    ),
]
