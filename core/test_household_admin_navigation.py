from datetime import timedelta

from django.utils import timezone
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from .household_models import Household, HouseholdMembership
from .site_models import SiteAdminLog, SiteControl


pytestmark = pytest.mark.django_db


def user(name, **kwargs):
    return get_user_model().objects.create_user(name, **kwargs)


def test_household_sidebar_replaces_personal_links_and_scopes_switcher(client):
    owner, member, other = user("owner"), user("member"), user("other")
    home = Household.objects.create(owner=owner, name="Oak House")
    second = Household.objects.create(owner=member, name="Maple House")
    private = Household.objects.create(owner=other, name="Private House")
    HouseholdMembership.objects.create(user=member, household=home)
    client.force_login(member)
    response = client.get(reverse("household_section", args=[home.pk, "chores"]))
    menu = response.context["household_menu"]
    assert menu["home"] == home and set(menu["homes"]) == {home, second}
    assert response.context.get("sidebar_groups") is None
    assert b"Exit household" in response.content
    assert b"Private House" not in response.content
    assert b"Members and invites" not in response.content
    active = [item["label"] for group in menu["groups"] for item in group["links"] if item["active"]]
    assert active == ["Chores"]
    assert client.get(reverse("household_home", args=[private.pk])).status_code == 404
    assert client.get(reverse("dashboard")).context.get("household_menu") is None

    client.force_login(owner)
    SiteControl.objects.create(pk=1, disabled_features=["tokens"])
    page = client.get(reverse("household_home", args=[home.pk]))
    assert b"Members and invites" in page.content
    assert b"Connected tools" not in page.content
    assert b'aria-label="Household navigation"' not in page.content


def test_admin_tabs_edit_independently_and_audit_filters(client):
    staff = user("staff", is_staff=True)
    config = SiteControl.objects.create(pk=1, banner="Keep this banner", banner_level="blue")
    client.force_login(staff)
    admin = reverse("site_admin")
    response = client.post(admin, {"settings_tab": "availability", "maintenance_message": "Service check",
                                   "disabled_features": ["recipes"], "banner": "Ignore this"})
    assert response.url.endswith("tab=availability")
    config.refresh_from_db()
    assert config.banner == "Keep this banner" and config.disabled_features == ["recipes"]
    response = client.post(admin, {"settings_tab": "announcements", "banner": "Hello", "banner_level": "green"})
    assert response.url.endswith("tab=announcements")
    config.refresh_from_db()
    assert config.banner == "Hello" and config.disabled_features == ["recipes"]
    audit = client.get(admin, {"tab": "audit", "q": "availability"})
    assert len(audit.context["audit_page"].object_list) == 1
    entry = audit.context["audit_page"].object_list[0]
    assert entry.details == "availability"
    SiteAdminLog.objects.filter(pk=entry.pk).update(created_at=timezone.now() - timedelta(days=10))
    filtered = client.get(admin, {"tab": "audit", "q": "availability", "period": "7"})
    assert filtered.context["audit_page"].paginator.count == 0
    filtered = client.get(admin, {"tab": "audit", "q": "availability", "period": "30"})
    assert filtered.context["audit_page"].paginator.count == 1
    assert b"core/css/site_admin.css" in filtered.content


def test_superuser_account_controls_and_command_output(client):
    admin = user("root", is_staff=True, is_superuser=True)
    staff = user("staff", is_staff=True)
    regular = user("member", email="member@example.test")
    url = reverse("site_account_status", args=[regular.pk])
    client.force_login(staff)
    assert client.post(url, {"action": "suspend"}).status_code == 404
    results = client.get(reverse("site_admin"), {"tab": "accounts", "q": "member"})
    assert b"member@example.test" not in results.content

    client.force_login(admin)
    assert client.post(reverse("site_account_status", args=[admin.pk]), {"action": "suspend"}).status_code == 404
    assert client.post(url, {"action": "suspend"}).status_code == 302
    regular.refresh_from_db()
    assert not regular.is_active
    page = client.get(reverse("site_admin"), {"tab": "accounts", "state": "suspended"})
    assert list(page.context["directory"]) == [regular]
    assert client.post(url, {"action": "restore"}).status_code == 302
    regular.refresh_from_db()
    assert regular.is_active
    response = client.post(reverse("site_command"), {"command": "sync_defaults"}, follow=True)
    assert b"Checked default widgets for 3 active accounts." in response.content
    assert SiteAdminLog.objects.filter(actor=admin, action="Command completed").exists()
