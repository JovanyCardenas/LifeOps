from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from .household_models import Household, HouseholdEvent, HouseholdExpense, HouseholdItem, HouseholdNote, HouseholdTask
from .household_records import household_events
from .household_recurrence import post_household_due
from .models import DashboardWidget, Message, Requirement, ScheduleEvent
from .site_models import SiteAdminLog, SiteControl


pytestmark = pytest.mark.django_db


def account(name, **kwargs):
    return get_user_model().objects.create_user(name, **kwargs)


def test_admin_config_maintenance_banners_and_feature_guards(client):
    member = account("member")
    staff = account("staff", is_staff=True)
    url = reverse("site_admin")
    client.force_login(member)
    assert client.get(url).status_code == 404
    assert b"Site administration" not in client.get(reverse("workspace_settings")).content
    client.force_login(staff)
    assert client.get(url).status_code == 200
    assert client.post(url, {
        "maintenance": "on", "banner": "Heads up", "banner_level": "yellow", "disabled_features": ["career"],
    }).status_code == 302
    assert SiteAdminLog.objects.filter(actor=staff).exists()
    assert client.get(reverse("dashboard")).status_code == 200
    client.force_login(member)
    assert client.get(reverse("dashboard")).status_code == 503
    assert client.get(reverse("login")).status_code == 200
    SiteControl.objects.update(maintenance=False)
    response = client.get(reverse("dashboard"))
    assert b"Heads up" in response.content and b"notice-yellow" in response.content
    assert client.get(reverse("module_list", args=["career"])).status_code == 404


def test_login_notice_displays_once_and_superuser_preview_has_no_writes(client):
    admin = account("root", is_staff=True, is_superuser=True)
    member = account("member")
    staff = account("staff", is_staff=True)
    SiteControl.objects.create(pk=1, login_notice="New calendar is available")
    client.force_login(member)
    assert b"New calendar is available" in client.get(reverse("dashboard")).content
    assert b"New calendar is available" not in client.get(reverse("dashboard")).content
    client.force_login(staff)
    assert client.post(reverse("site_preview"), {"username": "member"}).status_code == 404
    client.force_login(admin)
    DashboardWidget.objects.filter(user=member).delete()
    assert client.post(reverse("site_preview"), {"username": "member"}).status_code == 302
    assert b"Read-only preview as member" in client.get(reverse("dashboard")).content
    assert client.get(reverse("dashboard")).context["widgets"]
    assert client.get(reverse("dashboard_settings")).context["widgets"]
    assert not DashboardWidget.objects.filter(user=member).exists()
    assert client.post(reverse("module_add", args=["requirements"]), {"title": "bad"}).status_code == 403
    assert client.get(reverse("csv_export", args=["requirements"])).status_code == 403
    assert client.post(reverse("site_preview"), {"action": "stop"}).status_code == 302
    assert b"Read-only preview" not in client.get(reverse("dashboard")).content


def test_invited_role_is_enforced_and_arbitrary_commands_are_rejected(client):
    admin = account("root", is_staff=True, is_superuser=True)
    staff = account("staff", is_staff=True)
    client.force_login(staff)
    assert client.post(reverse("site_invite"), {"role": "staff"}).status_code == 404
    assert client.post(reverse("site_command"), {"command": "shell"}).status_code == 400
    client.force_login(admin)
    invite = client.post(reverse("site_invite"), {"role": "staff", "email": "new@example.test"})
    assert invite.status_code == 200
    path = urlsplit(invite.context["invite_url"]).path
    client.logout()
    result = client.post(path, {"username": "invited", "password1": "Test-password-51", "password2": "Test-password-51"})
    assert result.status_code == 302
    invited = get_user_model().objects.get(username="invited")
    assert invited.is_staff and not invited.is_superuser
    assert client.get(path).status_code == 404


def test_csv_and_ics_exports_are_owned_and_imports_deduplicate(client):
    owner, other = account("owner"), account("other")
    Requirement.objects.create(user=other, title="Private elsewhere")
    now = timezone.now().replace(second=0, microsecond=0)
    ScheduleEvent.objects.create(user=owner, title="My event", starts_at=now, ends_at=now + timedelta(hours=1))
    ScheduleEvent.objects.create(user=other, title="Private event", starts_at=now, ends_at=now)
    client.force_login(owner)
    url = reverse("data_transfer")
    for _ in range(2):
        csv = SimpleUploadedFile("requirements.csv", b"title,category\nRenew license,task\n")
        preview = client.post(url, {"kind": "requirements", "file": csv})
        assert preview.status_code == 200
        assert client.post(url, {"action": "restore", "preview": preview.context["preview"].pk}).status_code == 302
    assert Requirement.objects.filter(user=owner).count() == 1
    file = client.get(reverse("csv_export", args=["requirements"]))
    assert b"Renew license" in file.content and b"Private elsewhere" not in file.content
    calendar = client.get(reverse("calendar_export"))
    assert b"My event" in calendar.content and b"Private event" not in calendar.content
    schedule = client.get(reverse("module_list", args=["schedule"]))
    assert b"calendar.google.com/calendar/render?" in schedule.content
    assert b"text=My+event" in schedule.content
    imported = client.post(url, {"kind": "calendar", "file": SimpleUploadedFile("my.ics", calendar.content)})
    assert imported.status_code == 200 and imported.context["preview"], imported.context["form"].errors
    assert client.post(url, {"action": "restore", "preview": imported.context["preview"].pk}).status_code == 302
    assert ScheduleEvent.objects.filter(user=owner).count() == 1


def test_household_recurring_entries_and_display_panels(client):
    owner = account("owner")
    household = Household.objects.create(name="House", owner=owner)
    today = timezone.localdate()
    anchor = today - timedelta(days=14)
    HouseholdTask.objects.create(household=household, title="Laundry", due_on=anchor, repeat_frequency="weekly")
    HouseholdExpense.objects.create(household=household, title="Subscription", amount=12, spent_on=anchor,
                                    repeat_frequency="weekly")
    starts = timezone.now() - timedelta(days=7)
    HouseholdEvent.objects.create(household=household, title="Cleaning", starts_at=starts,
                                  ends_at=starts + timedelta(hours=1), repeat_frequency="weekly", repeat_until=today)
    HouseholdNote.objects.create(household=household, title="Pinned note", body="Instruction", pinned=True)
    HouseholdItem.objects.create(household=household, name="Dish soap", quantity=1, reorder_at=2)
    assert post_household_due(household, today) == 4
    assert post_household_due(household, today) == 0
    assert HouseholdTask.objects.filter(household=household, generated=True).count() == 2
    assert HouseholdExpense.objects.filter(household=household, generated=True).count() == 2
    assert [event.title for event in household_events(household, today, today)] == ["Cleaning"]
    client.force_login(owner)
    response = client.post(reverse("household_display_add", args=[household.pk]), {
        "name": "Wall board", "time_zone": "America/Los_Angeles", "mode": "tv", "calendar_view": "list",
        "show_household_chores": "on", "show_household_notes": "on", "show_household_stock": "on",
    }, follow=True)
    assert response.status_code == 200
    link = urlsplit(response.context["share_url"]).path
    client.logout()
    page = client.get(link)
    assert all(label in page.content for label in (b"Laundry", b"Pinned note", b"Dish soap"))


def test_confirmed_preview_edit_is_scoped_audited_and_temporary(client):
    admin = account("root", is_staff=True, is_superuser=True)
    member = account("member")
    second = account("second")
    preview = reverse("site_preview")
    dashboard = reverse("dashboard")
    add = reverse("module_add", args=["requirements"])
    form = {"action": "edit", "target": str(member.pk), "confirm_edit": "yes"}
    client.force_login(admin)
    assert client.post(preview, {"username": member.username}).status_code == 302
    assert client.post(preview, {"action": "edit", "target": member.pk}).status_code == 400
    assert client.post(add, {"title": "Read-only"}).status_code == 403
    assert client.post(preview, {**form, "target": str(second.pk)}).status_code == 400
    assert client.post(preview, form).status_code == 302
    assert b"Editing as member" in client.get(dashboard).content
    assert client.post(add, {"title": "Added with confirmation", "category": "task"}).status_code == 302
    assert Requirement.objects.get(title="Added with confirmation").user == member
    thread = f"{reverse('messages_page')}?with={second.pk}"
    assert client.post(thread, {"body": "Sent during confirmed edit mode"}).status_code == 302
    message = Message.objects.get(sender=member, recipient=second)
    assert message.updated_at is not None
    assert message.read_at is None
    assert SiteAdminLog.objects.filter(actor=admin, action="User preview edit request").exists()
    assert client.post(reverse("profile_settings"), {"email": "new@example.test"}).status_code == 403
    assert client.get(reverse("inventory_tokens")).status_code == 403

    assert client.post(preview, {"action": "read", "target": member.pk}).status_code == 302
    assert client.post(add, {"title": "After returning to read-only"}).status_code == 403
    assert client.post(preview, form).status_code == 302
    session = client.session
    session["site_view_edit_until"] = 1
    session.save()
    assert b"Read-only preview as member" in client.get(dashboard).content
    assert client.post(add, {"title": "Expired edit"}).status_code == 403

    assert client.post(preview, form).status_code == 302
    assert client.post(preview, {"username": second.username}).status_code == 302
    assert b"Read-only preview as second" in client.get(dashboard).content
    assert client.post(preview, form).status_code == 400
    assert client.post(preview, {"action": "stop"}).status_code == 302
    assert b"Exit preview" not in client.get(dashboard).content


def test_switching_preview_accounts_invalidates_old_form_tokens(client):
    client.handler.enforce_csrf_checks = True
    admin = account("root", is_staff=True, is_superuser=True)
    first = account("first")
    account("second")
    client.force_login(admin)
    preview = reverse("site_preview")
    dashboard = reverse("dashboard")

    def token():
        client.get(dashboard)
        return client.cookies["csrftoken"].value

    assert client.post(preview, {"username": first.username, "csrfmiddlewaretoken": token()}).status_code == 302
    authorize = {"action": "edit", "target": first.pk, "confirm_edit": "yes", "csrfmiddlewaretoken": token()}
    assert client.post(preview, authorize).status_code == 302
    stale = token()
    assert client.post(preview, {"username": "second", "csrfmiddlewaretoken": stale}).status_code == 302
    second = get_user_model().objects.get(username="second")
    authorize.update(target=second.pk, csrfmiddlewaretoken=token())
    assert client.post(preview, authorize).status_code == 302
    assert client.post(reverse("module_add", args=["requirements"]), {
        "title": "Old form", "category": "task", "csrfmiddlewaretoken": stale,
    }).status_code == 403
    assert not Requirement.objects.filter(title="Old form").exists()
