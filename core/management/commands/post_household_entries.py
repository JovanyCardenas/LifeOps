from django.core.management.base import BaseCommand

from core.household_models import Household
from core.household_recurrence import post_household_due


class Command(BaseCommand):
    help = "Post due recurring chores and expenses for all households."

    def handle(self, *args, **options):
        posted = sum(post_household_due(household) for household in Household.objects.iterator())
        self.stdout.write(self.style.SUCCESS(f"Posted {posted} household entries."))
