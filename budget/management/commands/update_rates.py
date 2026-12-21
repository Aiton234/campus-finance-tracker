from django.core.management.base import BaseCommand, CommandError

from budget.services import fetch_and_store_usd_rate


class Command(BaseCommand):
    help = "Download today's official USD/KZT rate from the National Bank of Kazakhstan."

    def handle(self, *args, **options):
        try:
            obj = fetch_and_store_usd_rate()
        except Exception as exc:  # network or format problems: report clearly
            raise CommandError(f"Could not update rates: {exc}") from exc
        self.stdout.write(self.style.SUCCESS(f"1 USD = {obj.usd_kzt} KZT ({obj.date})"))
