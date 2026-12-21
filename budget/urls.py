from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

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
    path("import/", views.import_statement, name="import_statement"),
    path("import/review/", views.import_review, name="import_review"),
    path("import/cancel/", views.import_cancel, name="import_cancel"),
    path("scan/", views.scan_receipt, name="scan_receipt"),
    path("export.csv", views.export_csv, name="export_csv"),
    path("register/", views.register, name="register"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]
