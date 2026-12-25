"""Protection against password guessing.

Failed logins are counted in the database, so the limit also works with several server
processes. The check lives in the authentication backend, which means it protects the
site login and the /admin/ login alike.

Limits (sliding window of 15 minutes):
- 5 attempts for the same name from the same address: stops guessing one password;
- 30 attempts from one address: stops trying one password on many accounts. It is higher
  because students on campus Wi-Fi may share one address.

The name is stored only as a keyed hash: people sometimes type a password into that field.
"""

import datetime as dt
import math

from django.conf import settings
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.exceptions import PermissionDenied
from django.dispatch import receiver
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Attempt

WINDOW = dt.timedelta(minutes=15)
MAX_PER_NAME = 5
MAX_PER_ADDRESS = 30


def client_address(request) -> str:
    """Address of the visitor. X-Forwarded-For can be forged, so it is read only when the
    site is known to run behind a proxy; the last entry is the one our proxy added."""
    if request is None:
        return ""
    if settings.TRUST_PROXY:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip()
        if forwarded:
            return forwarded[:45]
    return request.META.get("REMOTE_ADDR", "")[:45]


def _key(name) -> str:
    return salted_hmac("budget.throttle", str(name or "").strip().lower(), algorithm="sha256").hexdigest()


def _blocked_until(attempts, limit: int, now):
    """When a sliding window with `limit` attempts frees up, or None if it is not full."""
    times = list(attempts.filter(created__gt=now - WINDOW).order_by("-created").values_list("created", flat=True)[:limit])
    return times[-1] + WINDOW if len(times) == limit else None


def minutes_left(scope: str, name, request) -> int:
    """Minutes until the next attempt is allowed; 0 means it is allowed now."""
    now = timezone.now()
    from_address = Attempt.objects.filter(scope=scope, address=client_address(request))
    ends = [
        _blocked_until(from_address.filter(name_key=_key(name)), MAX_PER_NAME, now),
        _blocked_until(from_address, MAX_PER_ADDRESS, now),
    ]
    ends = [end for end in ends if end]
    return math.ceil((max(ends) - now).total_seconds() / 60) if ends else 0


def record(scope: str, name, request) -> None:
    Attempt.objects.filter(created__lte=timezone.now() - WINDOW).delete()  # keep the table small
    Attempt.objects.create(scope=scope, name_key=_key(name), address=client_address(request))


def clear_login(name) -> None:
    """Forget failed logins of one user, e.g. after they have set a new password."""
    Attempt.objects.filter(scope=Attempt.LOGIN, name_key=_key(name)).delete()


class ThrottledBackend(ModelBackend):
    """The standard username/password check, refused while there are too many failures."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is not None and minutes_left(Attempt.LOGIN, username, request):
            raise PermissionDenied
        return super().authenticate(request, username=username, password=password, **kwargs)


@receiver(user_login_failed)
def _on_failure(sender, credentials, request=None, **kwargs):
    name = credentials.get("username")
    if not minutes_left(Attempt.LOGIN, name, request):  # attempts during a block do not extend it
        record(Attempt.LOGIN, name, request)


@receiver(user_logged_in)
def _on_success(sender, request, user, **kwargs):
    Attempt.objects.filter(
        scope=Attempt.LOGIN, name_key=_key(user.get_username()), address=client_address(request)
    ).delete()
