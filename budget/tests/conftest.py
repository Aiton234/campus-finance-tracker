import datetime as dt
from decimal import Decimal

import pytest
from django.contrib.auth.models import User

from budget.models import ExchangeRate
from budget.services import create_default_categories


@pytest.fixture(autouse=True)
def _plain_static_storage(settings):
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    settings.SECURE_SSL_REDIRECT = False
    # The real hash is slow on purpose; tests create many users and do not need that protection.
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def _english():
    """A request in Russian leaves the language active in this thread; start every test in English."""
    from django.utils import translation

    translation.activate("en")
    yield
    translation.deactivate()


@pytest.fixture
def rate(db):
    return ExchangeRate.objects.create(date=dt.date.today(), usd_kzt=Decimal("500.0000"))


@pytest.fixture
def user(db, rate):
    u = User.objects.create_user("alice", password="correct-horse-battery")
    create_default_categories(u)
    return u


@pytest.fixture
def other(db):
    u = User.objects.create_user("bob", password="correct-horse-battery")
    create_default_categories(u)
    return u


@pytest.fixture
def client_in(client, user):
    client.force_login(user)
    return client
