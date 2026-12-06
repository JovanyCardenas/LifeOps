from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.recurring_expenses import post_due_expenses


class Command(BaseCommand):
    help = "Post all due LifeOps budget expenses."

    def handle(self, *args, **options):
        today = timezone.localdate()
        users = get_user_model().objects.filter(
            budgetcategory__recurring_expenses__active=True,
            budgetcategory__recurring_expenses__next_due__lte=today,
        ).distinct()
        total = sum(post_due_expenses(user, today) for user in users.iterator())
        self.stdout.write(f"Posted {total} recurring expenses.")
