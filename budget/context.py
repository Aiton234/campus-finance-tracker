from .services import get_preferences


def preferences(request):
    """Makes the user's settings available in every template (the theme is needed in base.html)."""
    user = getattr(request, "user", None)
    return {"prefs": get_preferences(user) if user is not None and user.is_authenticated else None}
