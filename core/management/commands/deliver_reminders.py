import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from core.reminder_delivery import deliver_notifications


class Command(BaseCommand):
    help = "Send due reminders through configured channels. Schedule every minute or use --watch."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            count = deliver_notifications(on_error=lambda channel, account, error: self.stderr.write(
                f"{channel} delivery failed for account #{account}: {error}"
            ))
            self.stdout.write(f"Sent {count} notification(s).")
            if not options["watch"]:
                return
            time.sleep(60)
