from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .household_models import (
    Household, HouseholdAccessToken, HouseholdEvent, HouseholdExpense, HouseholdInvite, HouseholdItem,
    HouseholdMembership, HouseholdMessage, HouseholdNote, HouseholdTask,
)
from .models import InventoryItem, Profile, ScheduleEvent, SharedDisplay


pytestmark = pytest.mark.django_db


def users(*names):
    return [get_user_model().objects.create_user(name) for name in names]


def url(name, *args):
    return reverse(name, args=args)


def test_search_finds_hidden_pages_and_only_joined_households(client):
    owner, other = users("owner", "other")
    Profile.objects.create(user=owner, sidebar_preferences={"profile": {"visible": False}})
    active = Household.objects.create(owner=other, name="Cedar house")
    private = Household.objects.create(owner=other, name="Cedar private")
    HouseholdMembership.objects.create(user=owner, household=active)
    HouseholdTask.objects.create(household=active, title="Cedar cleanup")
    HouseholdTask.objects.create(household=private, title="Cedar secret")
    client.force_login(owner)
    response = client.get(url("workspace_search"), {"q": "profile"})
    assert any(section["url"] == url("profile_settings") for section in response.context["sections"])
    assert all(section["key"] != "profile" for section in response.context["sidebar_links"])
    page = client.get(url("workspace_search"), {"q": "cedar"})
    assert b"Cedar house" in page.content and b"Cedar cleanup" in page.content
    assert b"Cedar private" not in page.content and b"Cedar secret" not in page.content


def test_invite_accepts_once_owner_can_remove_and_member_cannot_invite(client):
    owner, member, outsider = users("owner", "member", "outsider")
    client.force_login(owner)
    result = client.post(url("household_list"), {"name": "Household", "description": "Shared home"})
    household = Household.objects.get(owner=owner)
    assert result.url == url("household_manage", household.pk)
    invite = client.post(url("household_invite_create", household.pk), {"label": "One housemate"})
    path = urlsplit(invite.context["share_url"]).path
    client.force_login(member)
    assert client.get(url("household_home", household.pk)).status_code == 404
    assert client.get(path).status_code == 200
    assert client.post(path).url == url("household_home", household.pk)
    membership = HouseholdMembership.objects.get(user=member, household=household)
    assert client.post(url("household_invite_create", household.pk)).status_code == 404
    assert client.get(url("household_manage", household.pk)).status_code == 404
    client.force_login(outsider)
    assert client.post(path).status_code == 404
    assert client.get(url("household_home", household.pk)).status_code == 404
    client.force_login(owner)
    assert client.post(url("household_remove_member", household.pk, membership.pk)).status_code == 302
    client.force_login(member)
    assert client.get(url("household_home", household.pk)).status_code == 404


def test_owner_can_revoke_invites_and_expired_invites_cannot_be_used(client):
    owner, member = users("owner", "member")
    household = Household.objects.create(owner=owner, name="Home")
    links = []
    client.force_login(owner)
    for label in ("Revoke", "Expire"):
        response = client.post(url("household_invite_create", household.pk), {"label": label})
        links.append(urlsplit(response.context["share_url"]).path)
    revoked = HouseholdInvite.objects.get(label="Revoke")
    assert client.post(url("household_invite_revoke", household.pk, revoked.pk)).status_code == 302
    HouseholdInvite.objects.filter(label="Expire").update(expires_at=timezone.now() - timedelta(seconds=1))
    client.force_login(member)
    assert [client.get(path).status_code for path in links] == [404, 404]


def test_members_can_track_chores_notes_expenses_inventory_and_chat(client):
    owner, member, outsider = users("owner", "member", "outsider")
    household = Household.objects.create(owner=owner, name="Home")
    HouseholdMembership.objects.create(user=member, household=household)
    other_household = Household.objects.create(owner=outsider, name="Elsewhere")
    private = HouseholdTask.objects.create(household=other_household, author=outsider, title="Secret task")
    client.force_login(member)
    chores = url("household_record_add", household.pk, "chores")
    invalid = client.post(chores, {"title": "Recycling", "assignee": outsider.pk})
    assert "assignee" in invalid.context["form"].errors
    assert client.post(chores, {"title": "Recycling", "assignee": member.pk}).status_code == 302
    task = HouseholdTask.objects.get(household=household)
    assert client.post(url("household_task_status", household.pk, task.pk), {"status": "done"}).status_code == 302
    task.refresh_from_db()
    assert task.completed_at
    assert client.get(url("household_record_edit", household.pk, "chores", private.pk)).status_code == 404

    assert client.post(url("household_record_add", household.pk, "notes"), {
        "title": "Door instructions", "body": "Lock the side door", "pinned": "on",
    }).status_code == 302
    assert HouseholdNote.objects.get(household=household).pinned
    assert client.post(url("household_record_add", household.pk, "expenses"), {
        "title": "Utilities", "amount": "88.50", "spent_on": timezone.localdate().isoformat(), "payer": member.pk,
    }).status_code == 302
    assert HouseholdExpense.objects.get(household=household).payer_id == member.pk
    assert b"88.50 USD" in client.get(url("household_section", household.pk, "expenses")).content
    assert client.post(url("household_record_add", household.pk, "inventory"), {
        "name": "Dish soap", "quantity": "1.5", "reorder_at": "2", "unit": "bottles",
    }).status_code == 302
    assert HouseholdItem.objects.get(household=household).low_stock
    InventoryItem.objects.create(user=member, name="Personal toolkit", is_food=False)
    HouseholdItem.objects.create(household=household, name="Paper towels", quantity=5, reorder_at=1)
    HouseholdItem.objects.create(household=other_household, name="Dish brush", quantity=0)
    inventory = url("household_section", household.pk, "inventory")
    page = client.get(inventory, {"stock": "low", "q": "Dish"})
    assert b"Household inventory" in page.content
    assert [item.name for item in page.context["page"]] == ["Dish soap"]
    personal = client.get(url("module_list", "inventory"))
    assert b"Personal inventory" in personal.content and b"Personal toolkit" in personal.content
    assert b"Dish soap" not in personal.content
    assert b"Personal toolkit" not in client.get(inventory).content
    client.force_login(outsider)
    assert client.get(inventory, {"stock": "low"}).status_code == 404
    client.force_login(member)
    assert client.post(url("household_chat", household.pk), {"body": "Laundry available tonight."}).status_code == 302
    assert b"Laundry available tonight." in client.get(url("household_chat", household.pk)).content
    message = HouseholdMessage.objects.get(household=household)
    client.force_login(outsider)
    assert client.get(url("household_chat", household.pk)).status_code == 404
    assert client.post(url("household_message_delete", household.pk, message.pk)).status_code == 404


def test_household_tokens_are_owner_issued_read_only_and_scoped(client):
    owner, member = users("owner", "member")
    household = Household.objects.create(owner=owner, name="Home")
    other = Household.objects.create(owner=owner, name="Other home")
    HouseholdMembership.objects.create(user=member, household=household)
    HouseholdTask.objects.create(household=household, title="Take bins out")
    HouseholdTask.objects.create(household=other, title="Other household")
    client.force_login(member)
    assert client.post(url("household_tokens", household.pk), {"label": "tool", "scopes": ["chores"]}).status_code == 404
    client.force_login(owner)
    response = client.post(url("household_tokens", household.pk), {"label": "tool", "scopes": ["chores"]})
    raw = response.context["raw_token"]
    issued = HouseholdAccessToken.objects.get(household=household)
    assert issued.digest != raw
    headers = {"HTTP_AUTHORIZATION": f"Bearer {raw}"}
    client.logout()
    path = url("household_api", household.pk, "chores")
    assert [row["title"] for row in client.get(path, **headers).json()["records"]] == ["Take bins out"]
    assert client.get(url("household_api", household.pk, "notes"), **headers).status_code == 403
    assert client.get(url("household_api", other.pk, "chores"), **headers).status_code == 401
    assert client.post(path, **headers).status_code == 405
    client.force_login(owner)
    assert client.post(url("household_token_revoke", household.pk, issued.pk)).status_code == 302
    assert client.get(path, **headers).status_code == 401


def test_household_display_uses_shared_calendar_and_owner_manages_link(client):
    owner, member = users("owner", "member")
    household = Household.objects.create(owner=owner, name="Home")
    HouseholdMembership.objects.create(user=member, household=household)
    now = timezone.now() + timedelta(minutes=12)
    HouseholdEvent.objects.create(household=household, title="Laundry evening", category="laundry",
                                  starts_at=now, ends_at=now + timedelta(hours=1))
    ScheduleEvent.objects.create(user=owner, title="Personal appointment", category="personal",
                                 starts_at=now, ends_at=now + timedelta(hours=1))
    client.force_login(owner)
    display_add = url("household_display_add", household.pk)
    response = client.post(display_add, {"name": "Laundry board", "mode": "tablet", "calendar_view": "list",
                                         "category": "laundry", "time_zone": "America/Los_Angeles",
                                         "show_calendar": "on", "show_alerts": "on"}, follow=True)
    link = urlsplit(response.context["share_url"]).path
    display = SharedDisplay.objects.get(household=household)
    assert client.get(url("display_link", display.pk)).status_code == 404
    client.force_login(member)
    assert client.get(url("household_display_link", household.pk, display.pk)).status_code == 404
    assert b"Add event" in client.get(link).content
    schedule = client.get(url("household_section", household.pk, "schedule"),
                          {"view": "week", "category": "laundry"})
    assert b"Laundry evening" in schedule.content and b"Personal appointment" not in schedule.content
    client.logout()
    page = client.get(link + "?category=personal")
    assert b"Laundry evening" in page.content and b"Personal appointment" not in page.content
    assert b"Add event" not in page.content
