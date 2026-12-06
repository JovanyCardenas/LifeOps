from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .connected_records import finance_values, record_data, save_record
from .household_access import make_credential
from .household_models import Household, HouseholdItem
from .models import BudgetCategory, Habit, HabitCheckIn, InventoryAccessToken, InventoryItem, Recipe, RecipeIngredient
from .test_recipes import token_headers


pytestmark = pytest.mark.django_db


def account(name):
    return get_user_model().objects.create_user(name)


def write_json(client, name, payload, headers):
    return client.post(reverse(name), payload, content_type="application/json", **headers)


def test_legacy_pantry_is_unchanged_and_new_stock_scopes_are_independent(client):
    owner, other = account("owner"), account("other")
    rice = InventoryItem.objects.create(user=owner, name="Rice", is_food=True, quantity=2, reorder_threshold=2)
    InventoryItem.objects.create(user=owner, name="Zucchini", is_food=True, quantity=0)
    brush = InventoryItem.objects.create(user=owner, name="Paint brush", quantity=3)
    outside = InventoryItem.objects.create(user=other, name="Secret rice", is_food=True, quantity=6)
    legacy = token_headers(owner, ["inventory:read"])
    pantry = token_headers(owner, ["pantry:read"])
    household = token_headers(owner, ["household_items:read"])

    old = client.get(reverse("inventory_api_list"), **legacy).json()
    assert set(old) == {"account", "items", "can_write", "scopes"}
    assert [item["id"] for item in old["items"]] == [rice.pk]
    assert client.get(reverse("pantry_api_list"), **legacy).status_code == 403
    assert client.get(reverse("items_api_list"), **pantry).status_code == 403
    first = client.get(reverse("pantry_api_list"), {"stock": "low", "limit": 1}, **pantry).json()
    assert first["items"][0]["id"] == rice.pk and first["items"][0]["low_stock"]
    assert first["next_offset"] == 1
    second = client.get(reverse("pantry_api_list"), {"stock": "low", "limit": 1, "offset": 1}, **pantry).json()
    assert [item["name"] for item in second["items"]] == ["Zucchini"]
    assert second["next_offset"] is None
    assert client.get(reverse("pantry_api_list"), {"changed_since": "yesterday"}, **pantry).status_code == 400
    assert client.get(reverse("pantry_api_detail", args=[outside.pk]), **pantry).status_code == 404
    assert client.get(reverse("pantry_api_detail", args=[brush.pk]), **pantry).status_code == 404
    assert client.get(reverse("items_api_detail", args=[brush.pk]), **household).json()["item"]["name"] == "Paint brush"


def test_pantry_writes_restock_edit_archive_and_replay(client):
    owner = account("owner")
    writer = token_headers(owner, ["pantry:read", "pantry:write"])
    reader = token_headers(owner, ["pantry:read"])
    payload = {"request_id": str(uuid4()), "operation": "add", "name": "Rice", "quantity": "3",
               "unit": "cup", "location": "Top shelf", "printed_date": "2027-01-01", "reorder_threshold": 2}
    result = write_json(client, "pantry_api_write", payload, writer)
    assert result.status_code == 201, result.json()
    record = result.json()
    pk, revision = record["item_id"], record["revision"]
    assert write_json(client, "pantry_api_write", payload, reader).status_code == 403
    assert write_json(client, "pantry_api_write", payload, writer).json()["replayed"]
    assert InventoryItem.objects.filter(user=owner).count() == 1

    restock = {"request_id": str(uuid4()), "operation": "restock", "item_id": pk,
               "expected_revision": revision, "quantity": "2.5", "unit": "cup"}
    stocked = write_json(client, "pantry_api_write", restock, writer)
    assert Decimal(stocked.json()["recorded_quantity"]) == Decimal("5.5")
    assert write_json(client, "pantry_api_write", {**restock, "request_id": str(uuid4())}, writer).status_code == 409
    edited = write_json(client, "pantry_api_write", {
        "request_id": str(uuid4()), "operation": "edit", "item_id": pk,
        "expected_revision": stocked.json()["revision"], "location": "Lower shelf", "printed_date": None,
    }, writer).json()
    item = client.get(reverse("pantry_api_detail", args=[pk]), **reader).json()["item"]
    assert item["printed_date"] is None and item["location"] == "Lower shelf"

    assert write_json(client, "pantry_api_write", {
        "request_id": str(uuid4()), "operation": "archive", "item_id": pk, "expected_revision": edited["revision"],
    }, writer).status_code == 201
    assert client.get(reverse("pantry_api_detail", args=[pk]), **reader).status_code == 404
    page = client.get(reverse("pantry_api_list"), {
        "include_archived": "1", "changed_since": (timezone.now() - timedelta(minutes=5)).isoformat(),
    }, **reader).json()
    assert page["items"][0]["archived"]


def test_first_use_updates_token_but_immediate_reads_do_not(client):
    owner = account("owner")
    headers = token_headers(owner, ["pantry:read"])
    path = reverse("connected_info")
    profile = client.get(path, **headers).json()
    assert set(profile["resources"]) == {"pantry"}
    assert profile["resources"]["pantry"]["read"] == reverse("pantry_api_list")
    first = InventoryAccessToken.objects.get(user=owner).last_used_at
    assert first is not None
    client.get(path, **headers)
    assert InventoryAccessToken.objects.get(user=owner).last_used_at == first


def test_budget_transactions_use_dates_and_do_not_include_other_accounts(client):
    owner, other = account("owner"), account("other")
    for user, name in ((owner, "My category"), (other, "Private category")):
        category = BudgetCategory.objects.create(user=user, name=name)
        for day in ("2026-11-01", "2026-12-01"):
            before = record_data("budget", category)
            values, event = finance_values("budget", "expense", before, {"amount": "4.90", "date": day})
            category.current_spend = values["current_spend"]
            save_record(user=user, section="budget", record=category, before=before, action="expense", event=event)
    token = token_headers(owner, ["budget:read"])
    page = client.get(reverse("budget_api_transactions"), {"start": "2026-12-01"}, **token).json()
    assert [(row["category"], row["date"], row["amount"]) for row in page["transactions"]] == [
        ("My category", "2026-12-01", "4.90"),
    ]


def test_habit_checkin_retries_do_not_reapply_after_undo(client):
    owner, other = account("owner"), account("other")
    habit = Habit.objects.create(user=owner, name="Read")
    other_habit = Habit.objects.create(user=other, name="Private")
    token = token_headers(owner, ["habit_checkins:read", "habit_checkins:write"])
    path = "habit_checkins_api_write"
    payload = {"request_id": str(uuid4()), "habit_id": habit.pk, "date": timezone.localdate().isoformat(), "status": "done"}
    assert write_json(client, path, {**payload, "habit_id": other_habit.pk}, token).status_code == 404
    assert write_json(client, path, payload, token).json()["changed"]
    listed = client.get(reverse("habit_checkins_api"), {"habit_id": habit.pk}, **token).json()
    assert listed["checkins"][0]["habit"] == "Read"
    assert write_json(client, path, {**payload, "status": "undo"}, token).status_code == 409
    assert write_json(client, path, {**payload, "request_id": str(uuid4()), "status": "undo"}, token).json()["changed"]
    assert write_json(client, path, payload, token).json()["replayed"]
    assert not HabitCheckIn.objects.filter(habit=habit).exists()


def test_recipe_matches_require_both_scopes_and_only_use_owned_food(client):
    owner, other = account("owner"), account("other")
    recipe = Recipe.objects.create(user=owner, title="Rice bowl")
    RecipeIngredient.objects.create(recipe=recipe, position=1, name="Rice", unit="cup", amount="2")
    InventoryItem.objects.create(user=other, name="Rice", quantity=20, is_food=True, unit="cup")
    InventoryItem.objects.create(user=owner, name="Rice", quantity=20, is_food=False, unit="cup")
    poor = token_headers(owner, ["recipes:read"])
    allowed = token_headers(owner, ["recipes:read", "inventory:read"])
    path = reverse("recipe_api_pantry_matches")
    assert client.get(path, **poor).status_code == 403
    assert client.get(path, **allowed).json()["matches"][0]["missing"] == ["Rice"]
    InventoryItem.objects.create(user=owner, name="Rice", quantity=2, is_food=True, unit="cup")
    assert client.get(path, {"recipe_id": recipe.pk}, **allowed).json()["matches"][0]["ready"]


def test_household_token_can_search_and_page_only_its_selected_workspace(client):
    owner = account("owner")
    household = Household.objects.create(owner=owner, name="Home")
    HouseholdItem.objects.create(household=household, name="Blue towels")
    HouseholdItem.objects.create(household=household, name="Yellow towels")
    raw, digest = make_credential()
    household.access_tokens.create(label="Test", digest=digest, scopes=["inventory"])
    path = reverse("household_api", args=[household.pk, "inventory"])
    headers = {"HTTP_AUTHORIZATION": f"Bearer {raw}"}
    first = client.get(path, {"page_size": 1, "q": "towels"}, **headers).json()
    assert first["next_page"] == 2 and first["records"][0]["name"] == "Blue towels"
    second = client.get(path, {"page_size": 1, "page": 2, "q": "towels"}, **headers).json()
    assert second["next_page"] is None and second["records"][0]["name"] == "Yellow towels"


def test_original_pantry_write_keeps_result_and_revision_contract(client):
    owner = account("owner")
    token = token_headers(owner, ["inventory:read", "inventory:write"])
    created = write_json(client, "inventory_api_write", {
        "request_id": str(uuid4()), "operation": "add", "name": "Rice", "quantity": "4", "unit": "cup",
    }, token)
    assert created.status_code == 201
    result = created.json()
    used = write_json(client, "inventory_api_write", {
        "request_id": str(uuid4()), "operation": "use", "item_id": result["item_id"],
        "expected_revision": result["revision"], "quantity": "1", "unit": "cup",
    }, token)
    assert used.status_code == 201
    assert set(used.json()) == {"request_id", "change_id", "item_id", "revision", "recorded_quantity", "unit", "replayed"}
    assert Decimal(used.json()["recorded_quantity"]) == Decimal("3")


def test_recipe_list_paginates_by_stable_title_order(client):
    owner = account("owner")
    for title in ("Barley", "Apples"):
        Recipe.objects.create(user=owner, title=title)
    token = token_headers(owner, ["recipes:read"])
    first = client.get(reverse("recipe_api_list"), {"limit": 1}, **token).json()
    assert first["recipes"][0]["title"] == "Apples"
    assert first["next_offset"] == 1
