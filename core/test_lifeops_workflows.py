from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .household_models import Household, HouseholdExpense, HouseholdItem, HouseholdMembership, HouseholdTask
from .household_recurrence import post_household_due
from .models import MealPlan, Recipe, RecipeIngredient, Requirement, ScheduleEvent
from .workflow_models import CalendarFeed, ChoreHandoff, PersonalNote, ReminderReceipt, ShoppingItem


pytestmark = pytest.mark.django_db


@pytest.fixture
def home():
    users = get_user_model()
    owner, member, outsider = [users.objects.create_user(name) for name in ("owner", "member", "outsider")]
    household = Household.objects.create(owner=owner, name="House")
    HouseholdMembership.objects.create(household=household, user=member)
    return household, owner, member, outsider


def url(name, *args):
    return reverse(name, args=args)


def test_shopping_low_stock_claim_and_restock_are_scoped(client, home):
    house, owner, member, outsider = home
    stock = HouseholdItem.objects.create(household=house, name="Towels", quantity=1, reorder_at=3)
    page = url("household_shopping", house.pk)
    client.force_login(outsider)
    assert client.get(page).status_code == 404
    client.force_login(member)
    assert client.get(page).status_code == 200
    for _ in range(2):
        assert client.post(page, {"action": "low"}).status_code == 302
    row = ShoppingItem.objects.get(household=house)
    action = url("household_shopping_item", house.pk, row.pk)
    assert client.post(action, {"action": "claim"}).status_code == 302
    row.refresh_from_db()
    assert row.claimed_by == member
    assert client.post(action, {"action": "stock"}).status_code == 302
    assert client.post(action, {"action": "stock"}).status_code == 400
    stock.refresh_from_db()
    assert stock.quantity == 3


def test_splits_handle_cents_custom_amounts_and_partial_settlement_retries(client, home):
    house, owner, member, outsider = home
    expense = HouseholdExpense.objects.create(household=house, payer=owner, author=owner, title="Power",
                                              amount=Decimal("10.01"), spent_on=timezone.localdate())
    split = url("household_expense_split", house.pk, expense.pk)
    client.force_login(outsider)
    assert client.get(split).status_code == 404
    client.force_login(owner)
    assert client.post(split, {"mode": "equal", "participants": [owner.pk, member.pk]}).status_code == 302
    assert list(expense.shares.order_by("member_id").values_list("amount", flat=True)) == [Decimal("5.01"), Decimal("5.00")]
    assert client.post(split, {"mode": "custom", f"amount_{owner.pk}": "7", f"amount_{member.pk}": "3"}).context["form"].errors
    assert client.post(split, {"mode": "custom", f"amount_{owner.pk}": "7.01", f"amount_{member.pk}": "3"}).status_code == 302
    client.force_login(member)
    balance_url = url("household_balances", house.pk)
    page = client.get(balance_url)
    row = page.context["rows"][0]
    assert row["amount"] == Decimal("3")
    payload = {"sender": member.pk, "recipient": owner.pk, "amount": "1.50", "request_id": row["request_id"]}
    assert client.post(balance_url, payload).status_code == 302
    assert client.post(balance_url, payload).status_code == 302
    assert house.settlements.count() == 1
    assert client.get(balance_url).context["rows"][0]["amount"] == Decimal("1.50")


def test_rotation_assigns_next_cycle_and_handoff_needs_recipient(client, home):
    house, owner, member, outsider = home
    today = timezone.localdate()
    task = HouseholdTask.objects.create(household=house, author=owner, assignee=owner,
                                        title="Floors", due_on=today - timedelta(days=7), repeat_frequency="weekly")
    client.force_login(owner)
    workflow = url("household_chore_workflow", house.pk, task.pk)
    assert client.post(workflow, {"action": "rotation", "usernames": "owner, member"}).status_code == 302
    page = client.get(workflow)
    assert page.context["next_member"] == member
    assert b"Add to rotation" in page.content
    assert post_household_due(house, today) == 1
    due = HouseholdTask.objects.get(household=house, generated=True)
    assert due.assignee == member
    assert post_household_due(house, today) == 0
    client.force_login(member)
    assert client.post(url("household_chore_workflow", house.pk, due.pk), {
        "action": "request", "recipient": owner.pk, "note": "Away tomorrow",
    }).status_code == 302
    handoff = ChoreHandoff.objects.get(task=due)
    respond = url("household_handoff_respond", house.pk, due.pk, handoff.pk)
    client.force_login(outsider)
    assert client.post(respond, {"action": "accept"}).status_code == 404
    client.force_login(owner)
    assert client.post(respond, {"action": "accept"}).status_code == 302
    due.refresh_from_db()
    assert due.assignee == owner


def test_today_capture_and_dismissible_private_reminders(client, home):
    house, owner, member, outsider = home
    client.force_login(outsider)
    assert client.post(url("today_page"), {"kind": "note", "title": "Plant care", "household": house.pk}).status_code == 200
    client.force_login(owner)
    assert client.get(url("today_page")).status_code == 200
    assert client.post(url("today_page"), {"kind": "note", "title": "Private note", "notes": "Call back"}).status_code == 302
    assert PersonalNote.objects.get().user == owner
    assert client.post(url("today_page"), {"kind": "task", "title": "Renew ID"}).status_code == 302
    requirement = Requirement.objects.get(user=owner, title="Renew ID")
    inbox = url("reminder_inbox")
    result = client.get(inbox)
    assert b"Renew ID" in result.content
    key = result.context["entries"][0]["key"]
    assert client.post(inbox, {"action": "read", "key": key}).status_code == 302
    assert ReminderReceipt.objects.filter(user=owner, key=key).exists()
    assert client.get(inbox).context["unread"] == 0
    read_view = f"{inbox}?view=read"
    assert b"Renew ID" in client.get(read_view).content
    assert client.post(read_view, {"action": "unread", "key": key}).url == read_view
    assert b"Renew ID" not in client.get(read_view).content
    assert b"Renew ID" in client.get(inbox).content
    client.force_login(member)
    assert b"Private note" not in client.get(url("today_page")).content
    assert b"Renew ID" not in client.get(inbox).content


def test_calendar_subscription_refreshes_and_rotation_revokes_old_url(client, home):
    house, owner, member, outsider = home
    today = timezone.now()
    ScheduleEvent.objects.create(user=owner, title="Allowed", category="personal", location="Private address",
                                 starts_at=today, ends_at=today + timedelta(hours=1))
    ScheduleEvent.objects.create(user=owner, title="Hidden", category="work", starts_at=today, ends_at=today)
    settings = url("calendar_feeds")
    client.force_login(member)
    assert client.post(settings, {"action": "create", "name": "Other house", "household": house.pk}).status_code == 200
    assert not CalendarFeed.objects.exists()
    client.force_login(owner)
    created = client.post(settings, {"action": "create", "name": "My feed", "category": "personal"}, follow=True)
    first = urlsplit(created.context["share_url"]).path
    feed = CalendarFeed.objects.get(user=owner)
    client.logout()
    response = client.get(first)
    assert response.status_code == 200
    assert b"Allowed" in response.content and b"Hidden" not in response.content and b"Private address" not in response.content
    ScheduleEvent.objects.filter(user=owner, category="personal").update(title="Updated")
    assert b"Updated" in client.get(first).content
    client.force_login(owner)
    rotated = client.post(settings, {"action": "rotate", "feed": feed.pk}, follow=True)
    second = urlsplit(rotated.context["share_url"]).path
    assert client.get(first).status_code == 404
    assert client.post(settings, {"action": "revoke", "feed": feed.pk}).status_code == 302
    assert client.get(second).status_code == 404


def test_shopping_import_scales_linked_meals_and_offsets_shared_stock(client, home):
    house, owner, _, _ = home
    recipe = Recipe.objects.create(user=owner, title="Rice dish", servings=2)
    RecipeIngredient.objects.create(recipe=recipe, position=1, name="Rice", amount="1", unit="cup")
    MealPlan.objects.create(user=owner, recipe=recipe, recipe_name="Rice dish", servings=4,
                            meal_type="dinner", meal_date=timezone.localdate())
    HouseholdItem.objects.create(household=house, name="Rice", quantity=Decimal("0.50"), unit="cups")
    client.force_login(owner)
    page = url("household_shopping", house.pk)
    assert client.post(page, {"action": "meals"}).status_code == 302
    row = ShoppingItem.objects.get(household=house)
    assert row.quantity == Decimal("1.50")
    assert client.post(url("household_shopping_item", house.pk, row.pk), {"action": "stock"}).status_code == 302
    assert HouseholdItem.objects.get(household=house, name="Rice").quantity == Decimal("2.00")


def test_reminder_preferences_group_digest_and_mute(client, home):
    _, owner, _, _ = home
    Requirement.objects.create(user=owner, title="Due", due_at=timezone.now())
    client.force_login(owner)
    inbox = url("reminder_inbox")
    response = client.post(inbox, {"action": "preferences", "categories": ["requirements"],
                                  "digest_categories": ["requirements"], "lead_days": 0})
    assert response.status_code == 302
    page = client.get(inbox)
    assert page.context["digest"][0]["title"] == "Due"
    assert not page.context["entries"]
    client.post(inbox, {"action": "preferences", "categories": ["requirements"], "lead_days": 0,
                        "muted_until": timezone.localdate().isoformat()})
    assert client.get(inbox).context["unread"] == 0
