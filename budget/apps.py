from django.apps import AppConfig


class BudgetConfig(AppConfig):
    name = "budget"

    def ready(self):
        from . import throttle  # noqa: F401  connects the login signals
