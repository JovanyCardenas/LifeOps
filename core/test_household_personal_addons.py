from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from .addon_models import AwayCoverage, AwayPeriod, HandbookEntry, PersonalProject, PersonalRenewal, ProjectTemplate
from .household_models import Household, HouseholdItem, HouseholdMembership, HouseholdTask
from .household_recurrence import post_household_due
from .models import InventoryItem, Requirement
from .workflow_models import ChoreRotation


pytestmark = pytest.mark.django_db


def user(name):
    return get_user_model().objects.create_user(name)


def url(name, *args):
    return reverse(name, args=args)


@pytest.fixture
def home():
    owner, member, backup, stranger = [user(name) for name in ("owner", "member", "backup", "stranger")]
    house = Household.objects.create(owner=owner, name="Maple")
    for account in (member, backup):
        HouseholdMembership.objects.create(household=house, user=account)
    return house, owner, member, backup, stranger


def test_away_coverage_for_future_occurrence_preserves_rotation(client, home):
    house, owner, member, backup, stranger = home
    start = timezone.localdate()
    due = start + timedelta(days=7)
    route = url("household_away", house.pk)
    rule = HouseholdTask.objects.create(household=house, author=owner, assignee=owner, title="Sweep",
                                        due_on=start, repeat_frequency="weekly")
    ChoreRotation.objects.create(task=rule, member=owner, position=0)
    ChoreRotation.objects.create(task=rule, member=member, position=1)
    client.force_login(member)
    assert client.post(route, {"action": "save", "starts_on": due, "ends_on": due}).status_code == 302
    away = AwayPeriod.objects.get(household=house, member=member)
    assert any(row["chore"] == rule and row["planned"] for row in client.get(route).context["periods"][0]["chores"])
    request_data = {"action": "request", "period": away.pk, "chore": rule.pk, "due": due, "planned": "1"}
    assert client.post(route, {**request_data, "recipient": stranger.pk}).status_code == 400
    assert client.post(route, {**request_data, "recipient": backup.pk}).status_code == 302
    coverage = AwayCoverage.objects.get(household=house)
    client.force_login(stranger)
    assert client.get(route).status_code == 404
    assert client.post(route, {"action": "accept", "coverage": coverage.pk}).status_code == 404
    client.force_login(backup)
    assert b"Away coverage requested" in client.get(url("reminder_inbox")).content
    assert client.post(route, {"action": "accept", "coverage": coverage.pk}).status_code == 302
    assert post_household_due(house, due + timedelta(days=14)) == 3
    assert HouseholdTask.objects.get(household=house, generated=True, due_on=due).assignee == backup
    assert HouseholdTask.objects.get(household=house, generated=True, due_on=due + timedelta(days=7)).assignee == owner
    assert HouseholdTask.objects.get(household=house, generated=True, due_on=due + timedelta(days=14)).assignee == member
    assert list(rule.rotation.values_list("member_id", flat=True)) == [owner.pk, member.pk]
    week = client.get(url("household_week", house.pk), {"date": due})
    assert b"Away this week" in week.content


def test_covering_base_occurrence_keeps_default_for_later_repeats(client, home):
    house, owner, member, backup, _ = home
    today = timezone.localdate()
    chore = HouseholdTask.objects.create(household=house, assignee=member, title="Bins",
                                         due_on=today, repeat_frequency="weekly")
    away = AwayPeriod.objects.create(household=house, member=member, starts_on=today, ends_on=today)
    route = url("household_away", house.pk)
    client.force_login(member)
    assert client.post(route, {"action": "request", "period": away.pk, "chore": chore.pk,
                               "due": today, "planned": "0", "recipient": backup.pk}).status_code == 302
    coverage = AwayCoverage.objects.get(chore=chore)
    client.force_login(backup)
    assert client.post(route, {"action": "accept", "coverage": coverage.pk}).status_code == 302
    chore.refresh_from_db()
    assert chore.assignee == backup
    post_household_due(house, today + timedelta(days=7))
    assert HouseholdTask.objects.get(household=house, generated=True).assignee == member


def test_handbook_checklist_guest_snapshot_and_household_privacy(client, home):
    house, owner, member, _, stranger = home
    client.force_login(member)
    add = url("household_handbook_add", house.pk)
    assert client.post(add, {"action": "save", "title": "Pet care", "category": "pets",
                             "body": "Food in the lower cupboard.", "checklist_lines": "Fill bowl\nRefill water"}).status_code == 302
    page = HandbookEntry.objects.get(household=house)
    private = HandbookEntry.objects.create(household=house, title="Private contacts", category="emergency", body="Household only")
    entry = url("household_handbook_entry", house.pk, page.pk)
    assert client.post(entry, {"action": "toggle", "index": "0", "step": "Fill bowl", "done": "yes"}).status_code == 302
    page.refresh_from_db()
    assert page.checklist[0]["done"]
    assert b"Pet care" in client.get(url("household_handbook", house.pk), {"q": "cupboard"}).content
    links = url("household_handbook_links", house.pk)
    assert client.get(links).status_code == 404
    client.force_login(owner)
    response = client.post(links, {"action": "create", "label": "Weekend pets", "days": 7, "entries": [page.pk]})
    guest = urlsplit(response.context["share_url"]).path
    link = house.handbook_guest_links.get()
    page.body = "New household-only instructions."
    page.save()
    client.force_login(stranger)
    assert client.get(entry).status_code == 404
    search = client.get(url("workspace_search"), {"q": "Pet care"})
    assert not any(group["label"] == "Household handbook" for group in search.context["groups"])
    client.logout()
    viewed = client.get(guest)
    assert b"lower cupboard" in viewed.content
    assert private.title.encode() not in viewed.content and b"New household-only instructions" not in viewed.content
    assert viewed["X-Robots-Tag"] == "noindex, nofollow"
    assert client.post(guest).status_code == 405
    client.force_login(owner)
    assert client.post(links, {"action": "revoke", "link": link.pk}).status_code == 302
    assert client.get(guest).status_code == 404


def test_renewal_documents_reminders_and_recorded_outcomes(client):
    owner, stranger = user("owner"), user("stranger")
    client.force_login(owner)
    today = timezone.localdate()
    due = today + timedelta(days=10)
    cancel = today + timedelta(days=2)
    assert client.post(url("renewals"), {"action": "save", "title": "Roadside plan", "kind": "subscription",
                                        "due_on": due, "cancel_by": cancel, "lead_days": 14,
                                        "repeat": "monthly", "checklist": "Read policy"}).status_code == 302
    renewal = PersonalRenewal.objects.get(user=owner)
    detail = url("renewal_detail", renewal.pk)
    reminders = client.get(url("reminder_inbox")).context["entries"]
    assert {row["subtitle"] for row in reminders} >= {"Subscription", "Cancellation deadline"}
    assert client.post(detail, {"action": "upload", "file": SimpleUploadedFile("policy.pdf", b"%PDF-1.7 policy")}).status_code == 302
    doc = url("renewal_document", renewal.pk, renewal.documents.get().pk)
    assert client.get(doc)["Content-Disposition"].startswith("attachment;")
    client.force_login(stranger)
    assert client.get(detail).status_code == 404
    assert client.get(doc).status_code == 404
    client.force_login(owner)
    assert client.post(detail, {"action": "renewed", "due": due}).status_code == 302
    renewal.refresh_from_db()
    assert renewal.due_on > due and renewal.due_on - renewal.cancel_by == due - cancel
    assert renewal.history.get().outcome == "renewed"
    assert client.post(detail, {"action": "renewed", "due": due}).status_code == 400


def test_inventory_labels_use_signed_in_access_and_produce_printable_png(client, home, settings):
    settings.LIFEOPS_PUBLIC_URL = "https://lifeops.example.test"
    house, owner, member, _, stranger = home
    item = InventoryItem.objects.create(user=member, name="Tool box", location="Shelf 2")
    shared = HouseholdItem.objects.create(household=house, name="Filter", location="Garage")
    client.force_login(member)
    personal = url("inventory_labels")
    print_page = client.post(personal, {"item": [item.pk], "size": "compact"})
    assert b"labels-compact" in print_page.content and b"https://lifeops.example.test" in print_page.content
    qr = client.get(url("inventory_qr", item.pk))
    assert qr["Content-Type"] == "image/png"
    assert qr.content.hex().startswith("89504e470d0a1a0a")
    assert b"Shelf 2" in client.get(url("inventory_scan", item.pk)).content
    shared_labels = url("household_inventory_labels", house.pk)
    assert b"Garage" in client.post(shared_labels, {"item": [shared.pk]}).content
    assert client.get(url("household_inventory_qr", house.pk, shared.pk)).status_code == 200
    client.force_login(owner)
    assert client.get(url("inventory_qr", item.pk)).status_code == 404
    assert client.post(personal, {"item": [item.pk]}).status_code == 400
    client.force_login(stranger)
    assert client.get(url("household_inventory_scan", house.pk, shared.pk)).status_code == 404
    client.logout()
    assert client.get(url("inventory_scan", item.pk)).status_code == 302


def test_reusable_project_dates_linked_tasks_and_stale_preview(client):
    owner, stranger = user("owner"), user("stranger")
    client.force_login(owner)
    assert client.post(url("projects"), {"starter": "move"}).status_code == 302
    template = ProjectTemplate.objects.get(user=owner)
    assert client.get(url("project_template", template.pk)).status_code == 200
    launch = url("project_launch", template.pk)
    start = timezone.localdate()
    end = start + timedelta(days=40)
    fields = {"title": "Apartment move", "starts_on": start, "deadline": end}
    preview = client.post(launch, {**fields, "action": "preview"}).context
    assert preview["rows"][-1]["date"] == end
    assert preview["rows"][0]["date"] == end - timedelta(days=30)
    assert client.post(launch, {**fields, "title": "Other", "action": "create",
                                "preview": preview["preview"]}).status_code == 200
    assert not PersonalProject.objects.exists()
    payload = {**fields, "action": "create", "preview": preview["preview"]}
    assert client.post(launch, payload).status_code == 302
    assert client.post(launch, payload).status_code == 302
    project = PersonalProject.objects.get(user=owner)
    assert Requirement.objects.filter(user=owner).count() == 4
    step = project.steps.first()
    detail = url("project_detail", project.pk)
    assert client.post(detail, {"action": "complete", "step": step.pk}).status_code == 302
    assert Requirement.objects.get(pk=step.requirement_id).completed
    assert client.get(detail).context["done"] == 1
    client.force_login(stranger)
    assert client.get(detail).status_code == 404
    assert client.post(launch, payload).status_code == 404
