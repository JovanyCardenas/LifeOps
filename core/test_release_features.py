from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from .household_models import Household, HouseholdActivity, HouseholdMembership, HouseholdTask
from .models import AccountSession, Profile, Requirement
from .workflow_models import RestorePreview, ShoppingItem


pytestmark = pytest.mark.django_db


def user(name):
    return get_user_model().objects.create_user(name)


def test_signup_setup_and_scoped_first_action(client):
    result = client.post(reverse("signup"), {
        "username": "newmember", "password1": "Strong-password-134", "password2": "Strong-password-134",
    })
    setup = reverse("workspace_setup")
    assert result.url == setup
    new = get_user_model().objects.get(username="newmember")
    assert AccountSession.objects.filter(user=new).exists()
    assert b"Start with a first task" in client.post(setup, {"mode": "household"}).content
    assert client.post(setup, {"mode": "household", "confirm": "household"}).url.endswith("#new-household")
    layout = Profile.objects.get(user=new).sidebar_preferences
    assert layout["households"]["visible"]
    assert not layout["budget"]["visible"]
    another = user("personal")
    client.force_login(another)
    assert client.post(setup, {"mode": "personal", "confirm": "meal"}).url == reverse("module_add", args=["meals"])
    assert not Profile.objects.get(user=another).sidebar_preferences["households"]["visible"]


def test_account_access_only_revokes_owned_other_sessions(client):
    owner, outsider = user("owner"), user("outsider")
    other_session, stranger = Client(), Client()
    client.force_login(owner)
    other_session.force_login(owner)
    stranger.force_login(outsider)
    access = reverse("account_access")
    page = client.get(access)
    assert page.status_code == 200 and len(page.context["sessions"]) == 2
    assert b"Current session" in page.content
    original = client.session.session_key
    other_key = other_session.session.session_key
    stranger_key = stranger.session.session_key
    foreign = AccountSession.objects.get(user=outsider, key=stranger_key)
    assert client.post(access, {"action": "revoke", "session": foreign.pk}).status_code == 404
    mine = AccountSession.objects.get(user=owner, key=original)
    assert client.post(access, {"action": "revoke", "session": mine.pk}).status_code == 404
    assert client.post(access, {"action": "others"}).status_code == 302
    assert not Session.objects.filter(session_key=other_key).exists()
    assert Session.objects.filter(session_key=original).exists()
    assert Session.objects.filter(session_key=stranger_key).exists()


def test_activity_log_scopes_records_and_only_undoes_the_recorded_change(client):
    owner, member, outsider = user("owner"), user("member"), user("outsider")
    house = Household.objects.create(owner=owner, name="House")
    HouseholdMembership.objects.create(user=member, household=house)
    chore = HouseholdTask.objects.create(household=house, title="Sweep")
    status = reverse("household_task_status", args=[house.pk, chore.pk])
    feed = reverse("household_activity", args=[house.pk])
    client.force_login(member)
    assert client.post(status, {"status": "done"}).status_code == 302
    entry = HouseholdActivity.objects.get(household=house, action="complete")
    assert entry.actor == member
    assert b"Sweep" in client.get(feed).content
    client.force_login(outsider)
    assert client.get(feed).status_code == 404
    assert client.post(feed, {"action": "undo", "entry": entry.pk}).status_code == 404
    client.force_login(owner)
    assert client.post(feed, {"action": "undo", "entry": entry.pk}).status_code == 302
    chore.refresh_from_db()
    assert chore.completed_at is None
    assert client.post(feed, {"action": "undo", "entry": entry.pk}).status_code == 404

    item = ShoppingItem.objects.create(household=house, name="Soap", quantity=2)
    purchase = reverse("household_shopping_item", args=[house.pk, item.pk])
    assert client.post(purchase, {"action": "stock"}).status_code == 302
    bought = HouseholdActivity.objects.get(household=house, action="restock")
    assert b"Soap" in client.get(feed, {"section": "shopping"}).content
    assert client.post(feed, {"action": "undo", "entry": bought.pk}).status_code == 302
    item.refresh_from_db()
    assert item.bought_at is None and house.householditem_set.get().quantity == 0

    assert client.post(status, {"status": "done"}).status_code == 302
    later = HouseholdActivity.objects.filter(household=house, action="complete").first()
    HouseholdTask.objects.filter(pk=chore.pk).update(updated_at=timezone.now() + timedelta(seconds=2))
    response = client.post(feed, {"action": "undo", "entry": later.pk}, follow=True)
    assert b"This chore changed after completion." in response.content
    chore.refresh_from_db()
    assert chore.completed_at is not None


def test_downloaded_backup_verifies_without_modifying_records(client):
    account = user("owner")
    client.force_login(account)
    task = Requirement.objects.create(user=account, title="Verify me")
    backup = client.get(reverse("backup_export"))
    result = client.post(reverse("data_transfer"), {"action": "verify", "kind": "backup",
                         "file": SimpleUploadedFile("lifeops.json", backup.content)})
    assert result.context["verification"] == {"total": 1, "sections": ["requirements"], "adds": 0, "matches": 1, "skipped": 0}
    assert not RestorePreview.objects.filter(user=account).exists()
    assert Requirement.objects.get(pk=task.pk).title == "Verify me"
