import os
import subprocess
import sys
from pathlib import Path


def test_early_widget_and_message_timestamp_columns_upgrade(tmp_path):
    code = """
import os
import sqlite3
from contextlib import closing
from pathlib import Path
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
import django
from django.conf import settings
local = Path(os.environ["LIFEOPS_TEST_LEGACY_DB"])
settings.DATABASES["default"]["NAME"] = local
django.setup()
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.db import connection
from core.models import DashboardWidget, Message

call_command("migrate", "auth", verbosity=0)
call_command("migrate", "core", "0018", verbosity=0)
connection.close()
with closing(sqlite3.connect(local)) as db, db:
    db.execute("ALTER TABLE core_dashboardwidget ADD COLUMN created_at datetime NOT NULL")
    db.execute("ALTER TABLE core_dashboardwidget ADD COLUMN updated_at datetime NOT NULL")
    db.execute("ALTER TABLE core_message ADD COLUMN updated_at datetime NOT NULL")
    db.execute("INSERT INTO auth_user (username, password, is_active, is_staff, is_superuser, first_name, last_name, email, date_joined) VALUES ('fixture', '', 1, 0, 0, '', '', '', '2025-01-01')")
    db.execute("INSERT INTO core_dashboardwidget (user_id, key, visible, position, created_at, updated_at) SELECT id, 'schedule', 0, 7, '2025-01-01', '2025-01-01' FROM auth_user WHERE username='fixture'")
    db.execute("INSERT INTO core_message (sender_id, recipient_id, body, created_at, updated_at) SELECT id, id, 'legacy message', '2025-01-01', '2025-01-01' FROM auth_user WHERE username='fixture'")
call_command("migrate", verbosity=0)
old = DashboardWidget.objects.get(user__username="fixture", key="schedule")
assert not old.visible and old.position == 7 and old.created_at.year == 2025
assert Message.objects.get(body="legacy message").updated_at.year == 2025
other = get_user_model().objects.create_user("recipient")
assert Message.objects.create(sender=old.user, recipient=other, body="new").updated_at is not None
assert DashboardWidget.objects.create(user=other, key="schedule").created_at is not None
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            cwd=Path(__file__).resolve().parent.parent,
                            env={**os.environ, "LIFEOPS_TEST_LEGACY_DB": str(tmp_path / "legacy.sqlite3")},
                            timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
