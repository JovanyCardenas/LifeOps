from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import MealPlan, Message, Profile, ScheduleEvent, SharedDisplay


pytestmark = pytest.mark.django_db


def new_user(name):
    return get_user_model().objects.create_user(name)


def create_display(client, owner, **changes):
    client.force_login(owner)
    response = client.post(reverse("display_add"), {
        "name": "Kitchen", "mode": "tv", "calendar_view": "week", "category": "personal",
        "time_zone": "America/Los_Angeles", "show_calendar": "on", **changes,
    }, follow=True)
    assert response.status_code == 200
    return urlsplit(response.context["share_url"]).path


def test_sidebar_updates_visibility_and_order_per_user(client):
    owner = new_user("owner")
    other = new_user("other")
    client.force_login(owner)
    settings = reverse("sidebar_settings")
    response = client.post(settings, {
        "action": "save", "visible_schedule": "on", "position_schedule": "2",
        "visible_messages": "on", "position_messages": "1",
    })
    assert response.status_code == 302
    page = client.get(reverse("dashboard"))
    assert [item["key"] for item in page.context["sidebar_links"]] == ["messages", "schedule"]
    assert reverse("workspace_settings").encode() in page.content
    assert client.get(reverse("module_list", args=["habits"])).status_code == 200
    client.force_login(other)
    assert any(item["key"] == "habits" for item in client.get(settings).context["sidebar_links"])
    client.force_login(owner)
    client.post(settings, {"action": "reset"})
    assert Profile.objects.get(user=owner).sidebar_preferences == {}


def test_sidebar_hub_and_custom_dividers(client):
    owner = new_user("owner")
    client.force_login(owner)
    hub = client.get(reverse("workspace_settings"))
    assert reverse("sidebar_settings").encode() in hub.content
    assert b'data-sidebar-editor' not in hub.content

    editor = reverse("sidebar_settings")
    default = client.get(editor)
    assert [row["label"] for row in default.context["items"] if row["kind"] == "divider"] == [
        "Planning", "Life management",
    ]
    client.post(editor, {
        "action": "save", "visible_schedule": "on", "position_schedule": "3",
        "visible_meals": "on", "position_meals": "1",
        "divider_key": ["divider-1", "divider-2", "divider-removed"],
        "label_divider-1": "Daily tools", "position_divider-1": "2",
        "label_divider-2": "", "position_divider-2": "4", "remove_divider-removed": "on",
    })
    page = client.get(reverse("dashboard"))
    custom_layout = [(row["kind"], row["label"]) for row in page.context["sidebar_layout"]]
    assert custom_layout == [("link", "Meals"), ("divider", "Daily tools"), ("link", "Schedule"), ("divider", "")]
    assert b'<hr class="sidebar-divider sidebar-divider-line">' in page.content
    client.post(editor, {"action": "reset"})
    assert any(row["label"] == "Planning" for row in client.get(editor).context["items"])


def test_quick_theme_persists_to_account_and_validates_input(client):
    owner, other = new_user("owner"), new_user("other")
    url = reverse("quick_theme")
    client.force_login(owner)
    assert client.get(url).status_code == 405
    response = client.post(url, {"theme": "dark"}, HTTP_ACCEPT="application/json")
    assert response.json() == {"theme": "dark"}
    assert b'data-theme="dark"' in client.get(reverse("workspace_settings")).content
    assert client.post(url, {"theme": "unknown"}).status_code == 400
    assert Profile.objects.get(user=owner).theme == "dark"
    fallback = client.post(url, {"theme": "light", "next": "//example.com"})
    assert fallback.url == reverse("dashboard")
    assert Profile.objects.get(user=owner).theme == "light"
    client.force_login(other)
    assert b'data-theme="system"' in client.get(reverse("dashboard")).content


def test_dashboard_message_shows_sender_and_preview_without_marking_read(client):
    owner, sender, other = [new_user(name) for name in ("owner", "sender", "other")]
    owned = Message.objects.create(sender=sender, recipient=owner, body="Lunch is ready.")
    Message.objects.create(sender=sender, recipient=other, body="Someone else's message.")
    client.force_login(owner)
    page = client.get(reverse("dashboard"))
    assert b"From sender" in page.content
    assert b"Lunch is ready." in page.content
    assert b"Message object" not in page.content
    assert b"Someone else" not in page.content
    owned.refresh_from_db()
    assert owned.read_at is None


def test_tv_display_scopes_data_and_credentials(client):
    owner, other = new_user("owner"), new_user("other")
    starts = timezone.now() + timedelta(days=1)
    ScheduleEvent.objects.create(user=owner, title="Shared event", category="personal", starts_at=starts, ends_at=starts)
    ScheduleEvent.objects.create(user=owner, title="Hidden event", category="work", starts_at=starts, ends_at=starts)
    ScheduleEvent.objects.create(user=other, title="Other event", category="personal", starts_at=starts, ends_at=starts)
    MealPlan.objects.create(user=owner, meal_date=timezone.localdate(), meal_type="dinner", recipe_name="Meal on screen")
    link = create_display(client, owner, calendar_view="list", show_meals="on")
    display = SharedDisplay.objects.get(user=owner)
    raw = link.rstrip("/").rsplit("/", 1)[1]
    assert display.token_hash != raw
    client.logout()
    page = client.get(link + "?category=work&view=month")
    assert page.status_code == 200
    assert b"Shared event" in page.content and b"Meal on screen" in page.content
    assert b"Hidden event" not in page.content and b"Other event" not in page.content
    assert page.context["schedule_mode"] == "list"
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert "no-store" in page.headers["Cache-Control"]
    assert client.post(link).status_code == 405

    action_url = reverse("display_credential", args=[display.pk])
    client.force_login(other)
    assert client.post(action_url, {"action": "revoke"}).status_code == 404
    client.force_login(owner)
    rotated = client.post(action_url, {"action": "rotate"}, follow=True)
    new_link = urlsplit(rotated.context["share_url"]).path
    assert client.get(link).status_code == 404
    assert client.get(new_link).status_code == 200
    client.post(action_url, {"action": "revoke"})
    assert client.get(new_link).status_code == 404


def test_tablet_view_changes_do_not_grant_editor_access(client):
    owner, other = new_user("owner"), new_user("other")
    link = create_display(client, owner, mode="tablet")
    assert client.get(link + "?view=month").context["owner_controls"]
    client.force_login(other)
    response = client.get(link + "?view=month")
    assert response.context["schedule_mode"] == "month"
    assert not response.context["owner_controls"]
    assert b"Add event" not in response.content

    SharedDisplay.objects.update(expires_on=timezone.localdate() - timedelta(days=1))
    assert client.get(link).status_code == 404


@override_settings(DEBUG=True, LIFEOPS_ENABLE_DEMO=False)
def test_local_demo_can_open_connected_tool_tokens(client):
    client.force_login(new_user("demo"))
    assert client.get(reverse("inventory_tokens")).status_code == 200


@override_settings(DEBUG=True, LIFEOPS_ENABLE_DEMO=True)
def test_shared_demo_gets_explanation_without_token_minting(client):
    client.force_login(new_user("demo"))
    response = client.post(reverse("inventory_tokens"), {"label": "test"})
    assert b"Shared demo accounts" in response.content
    assert client.post(reverse("display_add"), {"name": "test"}).status_code == 404


def test_optional_weather_and_near_term_alerts(client, monkeypatch):
    owner = new_user("owner")
    event_time = timezone.now() + timedelta(minutes=15)
    ScheduleEvent.objects.create(user=owner, title="Soon personal event", category="personal",
                                 starts_at=event_time, ends_at=event_time)
    ScheduleEvent.objects.create(user=owner, title="Soon hidden event", category="work",
                                 starts_at=event_time, ends_at=event_time)
    monkeypatch.setattr("core.display_views.current_weather",
                        lambda latitude, longitude: {"temperature": 64, "conditions": "Clear"})
    link = create_display(client, owner, show_calendar="", show_alerts="on", show_weather="on",
                          show_clock="on", weather_place="My city", latitude="47.61", longitude="-122.33")
    client.logout()
    response = client.get(link)
    assert b"Starting soon" in response.content
    assert b"Soon personal event" in response.content
    assert b"Soon hidden event" not in response.content
    assert b"My city" in response.content and b"Clear" in response.content
    assert b"display-clock" in response.content
    assert b"display-schedule-heading" not in response.content


def test_display_link_can_be_reopened_privately_and_rotated_with_csrf(client):
    owner, other = new_user("owner"), new_user("other")
    link = create_display(client, owner)
    display = SharedDisplay.objects.get(user=owner)
    show_url = reverse("display_link", args=[display.pk])
    manage_url = reverse("display_manage")
    assert link.encode() not in client.get(manage_url).content
    reopened = client.get(show_url)
    assert urlsplit(reopened.context["share_url"]).path == link
    assert reopened.headers["Referrer-Policy"] == "same-origin"
    assert "no-store" in reopened.headers["Cache-Control"]

    client.force_login(other)
    assert client.get(show_url).status_code == 404
    owner_client = Client(enforce_csrf_checks=True)
    owner_client.force_login(owner)
    owner_client.get(manage_url)
    action = reverse("display_credential", args=[display.pk])
    data = {"action": "rotate", "csrfmiddlewaretoken": owner_client.cookies["csrftoken"].value}
    assert owner_client.post(action, data, HTTP_ORIGIN="null").status_code == 403
    response = owner_client.post(action, data, HTTP_ORIGIN="http://testserver")
    assert response.status_code == 302 and response.url == show_url
    new_link = urlsplit(owner_client.get(response.url).context["share_url"]).path
    assert new_link != link
    assert urlsplit(owner_client.get(show_url).context["share_url"]).path == new_link
    assert client.get(link).status_code == 404
    assert client.get(new_link).status_code == 200


def test_legacy_display_still_works_until_owner_rotates(client):
    from .display_views import token_digest
    import secrets

    owner = new_user("owner")
    raw = secrets.token_urlsafe(32)
    display = SharedDisplay.objects.create(user=owner, name="Legacy", token_hash=token_digest(raw))
    public = reverse("shared_display", args=[raw])
    assert client.get(public).status_code == 200
    client.force_login(owner)
    response = client.get(reverse("display_link", args=[display.pk]))
    assert b"can\xe2\x80\x99t be recovered" in response.content
    assert response.context["share_url"] is None
    assert client.get(public).status_code == 200


def test_sidebar_dividers_render_as_groups_and_dashboard_order_matches_preferences(client):
    from .models import DashboardWidget

    owner = new_user("owner")
    client.force_login(owner)
    dashboard = reverse("dashboard")
    settings = reverse("dashboard_settings")
    page = client.get(dashboard)
    assert b'data-sidebar-group="divider-planning"' in page.content
    assert b'data-sidebar-toggle' in page.content
    assert b'data-dashboard-editor' in client.get(settings).content

    widgets = DashboardWidget.objects.filter(user=owner)
    schedule = widgets.get(key="schedule")
    pantry = widgets.get(key="pantry")
    response = client.post(settings, {
        f"visible_{schedule.pk}": "on", f"visible_{pantry.pk}": "on",
        f"position_{schedule.pk}": "2", f"position_{pantry.pk}": "1",
    })
    assert response.status_code == 302
    assert [row["key"] for row in client.get(dashboard).context["widgets"]] == ["pantry", "schedule"]
