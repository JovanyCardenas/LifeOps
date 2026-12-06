from datetime import date, datetime, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import InventoryItem, Message, ScheduleEvent


pytestmark = pytest.mark.django_db


def test_week_and_month_boundaries_and_event_privacy(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    start = timezone.make_aware(datetime(2026, 12, 7, 20))
    for user, title, category in [
        (owner, "Overnight shift", "work"),
        (owner, "Private study", "school"),
        (other, "Other account event", "work"),
    ]:
        ScheduleEvent.objects.create(
            user=user, title=title, category=category, starts_at=start,
            ends_at=start + timedelta(hours=8),
        )
    client.force_login(owner)
    url = reverse("module_list", args=["schedule"])
    week = client.get(url, {"view": "week", "start": "2026-12-08", "category": "work"})
    month = client.get(url, {"view": "month", "start": "2026-12-08", "category": "work"})
    assert week.context["schedule_start"] == date(2026, 12, 7)
    assert week.content.count(b"Overnight shift") == 2
    assert b"Private study" not in week.content
    assert b"Other account event" not in week.content
    assert month.context["schedule_start"] == date(2026, 12, 1)
    assert month.context["schedule_end"] == date(2026, 12, 31)
    assert month.context["schedule_next"] == date(2027, 1, 1)


def test_thread_read_status_privacy_and_reply_recipient(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    partner = users.objects.create_user("partner")
    other = users.objects.create_user("other")
    incoming = Message.objects.create(sender=partner, recipient=owner, body="hello")
    unrelated = Message.objects.create(sender=other, recipient=owner, body="also hello")
    Message.objects.create(sender=other, recipient=partner, body="private between others")
    client.force_login(owner)
    url = reverse("messages_page")

    assert client.get(url).status_code == 200
    incoming.refresh_from_db()
    assert incoming.read_at is None
    thread = client.get(url, {"with": partner.pk})
    assert thread.status_code == 200
    assert b"private between others" not in thread.content
    incoming.refresh_from_db()
    unrelated.refresh_from_db()
    assert incoming.read_at is not None
    assert unrelated.read_at is None

    reply = client.post(f"{url}?with={partner.pk}", {"recipient": other.pk, "body": "reply"})
    assert reply.status_code == 302
    assert Message.objects.get(sender=owner, body="reply").recipient == partner


def test_inventory_low_stock_filter_includes_threshold_and_excludes_archived(client):
    owner = get_user_model().objects.create_user("owner")
    client.force_login(owner)
    InventoryItem.objects.create(user=owner, name="Ripe pears", quantity=2, reorder_threshold=2)
    InventoryItem.objects.create(user=owner, name="Stocked apples", quantity=3, reorder_threshold=2)
    InventoryItem.objects.create(user=owner, name="Archived bananas", quantity=0, archived=True)
    response = client.get(reverse("module_list", args=["inventory"]), {"filter": "low"})
    assert response.status_code == 200
    assert b"Ripe pears" in response.content
    assert b"Stocked apples" not in response.content
    assert b"Archived bananas" not in response.content
