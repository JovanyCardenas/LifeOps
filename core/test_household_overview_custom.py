from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .household_models import (
    Household, HouseholdEvent, HouseholdExpense, HouseholdItem, HouseholdMembership,
    HouseholdMessage, HouseholdSidebarPreference, HouseholdTask,
)
from .models import Profile
from .workflow_models import ChoreHandoff, ShoppingItem


pytestmark = pytest.mark.django_db


@pytest.fixture
def households():
    owner, member, stranger = [get_user_model().objects.create_user(name) for name in ("owner", "member", "stranger")]
    first = Household.objects.create(owner=owner, name="Cedar House")
    second = Household.objects.create(owner=member, name="Maple House")
    private = Household.objects.create(owner=stranger, name="Private House")
    HouseholdMembership.objects.create(household=first, user=member)
    return first, second, private, owner, member, stranger


def sidebar_items(page):
    return [item["key"] for group in page.context["household_menu"]["groups"] for item in group["links"]]


def test_household_sidebar_settings_are_scoped_and_keep_recovery_links(client, households):
    first, second, private, owner, member, stranger = households
    personal = Profile.objects.create(user=member, sidebar_preferences={"habits": {"visible": False}})
    client.force_login(member)
    settings = reverse("household_sidebar_settings", args=[first.pk])
    page = client.get(settings)
    assert b"Household sidebar" in page.content
    assert b"data-sidebar-editor" in page.content
    assert b"Members and invites" not in page.content
    assert client.get(reverse("household_sidebar_settings", args=[private.pk])).status_code == 404
    payload = {
        "action": "save", "visible_shopping": "on", "visible_chores": "on", "visible_members": "on",
        "position_shopping": 1, "position_chores": 3, "divider_key": ["divider-upkeep"],
        "label_divider-upkeep": "Home upkeep", "position_divider-upkeep": 2,
    }
    assert client.post(settings, payload).url == settings
    saved = HouseholdSidebarPreference.objects.get(user=member, household=first)
    assert "members" not in saved.layout
    overview = reverse("household_home", args=[first.pk])
    page = client.get(overview)
    assert sidebar_items(page) == ["shopping", "chores"]
    assert b'Home upkeep' in page.content
    assert b'data-sidebar-group="divider-upkeep"' in page.content
    assert f'data-sidebar-scope="household-{first.pk}"'.encode() in page.content
    assert b"Customize sidebar" in page.content and b"Switch household" in page.content
    results = client.get(reverse("workspace_search"), {"q": "Cedar House handbook"})
    assert {"label": "Cedar House · Handbook", "url": reverse("household_handbook", args=[first.pk])} in results.context["sections"]
    assert "handbook" in sidebar_items(client.get(reverse("household_home", args=[second.pk])))
    personal.refresh_from_db()
    assert personal.sidebar_preferences == {"habits": {"visible": False}}
    client.force_login(owner)
    assert "members" in sidebar_items(client.get(overview))
    assert "handbook" in sidebar_items(client.get(overview))
    client.force_login(stranger)
    assert client.post(settings, payload).status_code == 404
    client.force_login(member)
    assert client.post(settings, {"action": "reset"}).status_code == 302
    assert not HouseholdSidebarPreference.objects.filter(user=member).exists()
    assert "handbook" in sidebar_items(client.get(overview))


def test_overview_summaries_are_live_and_chore_completion_preserves_filter(client, households):
    first, _, private, owner, member, stranger = households
    today = timezone.localdate()
    now = timezone.now()
    chore = HouseholdTask.objects.create(household=first, title="Wash bowls", assignee=member, due_on=today)
    HouseholdTask.objects.create(household=first, title="Take recycling out", assignee=owner, due_on=today - timedelta(days=1))
    HouseholdTask.objects.create(household=private, title="Private chore", assignee=stranger, due_on=today)
    handoff = ChoreHandoff.objects.create(task=chore, recipient=member, requested_by=owner)
    HouseholdEvent.objects.create(household=first, title="Laundry", starts_at=now, ends_at=now + timedelta(hours=1))
    HouseholdExpense.objects.create(household=first, amount="72.50", title="Water", spent_on=today, payer=owner)
    HouseholdExpense.objects.create(household=private, amount="999.99", title="Private water", spent_on=today, payer=stranger)
    HouseholdItem.objects.create(household=first, name="Filters", quantity=0)
    ShoppingItem.objects.create(household=first, name="Sponges", quantity=2)
    HouseholdMessage.objects.create(household=first, author=owner, body="Packages by the door.")
    client.force_login(member)
    overview = reverse("household_home", args=[first.pk])
    response = client.get(overview, {"chores": "mine"})
    assert response.context["due_chore_count"] == 2 and response.context["overdue_chore_count"] == 1
    assert response.context["today_event_count"] == 1
    assert response.context["month_expenses"] == pytest.approx(72.5)
    assert response.context["low_stock_count"] == 1
    assert list(response.context["chores"]) == [chore]
    assert list(response.context["handoffs"]) == [handoff]
    for text in (b"Laundry", b"Sponges", b"Packages by the door.", b"Waiting for your response"):
        assert text in response.content
    assert b"Private chore" not in response.content and b"Private water" not in response.content
    complete = reverse("household_task_status", args=[first.pk, chore.pk])
    assert client.post(complete, {"status": "done", "return_to": "overview_mine"}).url == overview + "?chores=mine#overview-chores"
    refreshed = client.get(overview, {"chores": "mine"})
    assert refreshed.context["due_chore_count"] == 1 and not list(refreshed.context["chores"])
    client.force_login(stranger)
    assert client.get(overview).status_code == 404
