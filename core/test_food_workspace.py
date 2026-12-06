from datetime import date
import json

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import InventoryItem, MealPlan, Recipe, RecipeIngredient


pytestmark = pytest.mark.django_db


def test_pantry_has_own_food_only_and_creates_food_by_default(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    food = InventoryItem.objects.create(user=owner, name="Rolled oats", is_food=True)
    household = InventoryItem.objects.create(user=owner, name="Paint brush")
    InventoryItem.objects.create(user=other, name="Private olives", is_food=True)
    client.force_login(owner)
    pantry = reverse("module_list", args=["pantry"])
    page = client.get(pantry)
    assert b"Rolled oats" in page.content
    assert b"Paint brush" not in page.content
    assert b"Private olives" not in page.content
    assert b"Rolled oats" not in client.get(reverse("module_list", args=["inventory"])).content
    assert client.get(reverse("module_edit", args=["pantry", household.pk])).status_code == 404
    assert client.get(reverse("module_edit", args=["pantry", food.pk])).status_code == 200
    response = client.post(reverse("module_add", args=["pantry"]), {
        "name": "Rice", "quantity": "4", "reorder_threshold": "1", "unit": "cup",
    })
    assert response.status_code == 302
    assert InventoryItem.objects.get(user=owner, name="Rice").is_food


def test_recipe_import_review_and_save(client):
    owner = get_user_model().objects.create_user("owner")
    client.force_login(owner)
    source = json.dumps({"@graph": [{"@type": "Recipe", "name": "Herbed rice",
        "recipeIngredient": ["1 1/2 cups rice"], "recipeInstructions": [
            {"@type": "HowToSection", "itemListElement": [{"@type": "HowToStep", "text": "Simmer."}]}
        ], "recipeYield": "4 servings", "prepTime": "PT10M",
        "nutrition": {"calories": "200 kcal", "proteinContent": "4 g"}}]})
    response = client.post(reverse("recipe_import"), {
        "source": f'<script type="application/ld+json">{source}</script>',
        "source_url": "https://example.com/herbed-rice",
    })
    assert response.context["import_review"]
    initial = response.context["form"].initial
    assert initial["ingredient_lines"] == "rice | 1 1/2 | cups"
    assert initial["step_lines"] == "Simmer."
    assert initial["prep_minutes"] == 10
    assert not Recipe.objects.exists()

    saved = client.post(reverse("recipe_add"), {
        key: value for key, value in initial.items() if value is not None
    })
    assert saved.status_code == 302
    recipe = Recipe.objects.get(user=owner)
    assert recipe.calories == 200
    assert recipe.protein_grams == 4
    assert recipe.source_url == "https://example.com/herbed-rice"


def test_meal_links_recipe_and_snapshots_scaled_nutrition(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    recipe = Recipe.objects.create(user=owner, title="Rice bowl", calories=250, protein_grams=10)
    private_recipe = Recipe.objects.create(user=other, title="Private recipe")
    client.force_login(owner)
    url = reverse("module_add", args=["meals"])
    payload = {"meal_date": "2026-12-08", "meal_type": "lunch", "servings": 2}
    rejected = client.post(url, {**payload, "recipe": private_recipe.pk})
    assert "recipe" in rejected.context["form"].errors
    response = client.post(url, {**payload, "recipe": recipe.pk})
    assert response.status_code == 302
    meal = MealPlan.objects.get(user=owner)
    assert meal.recipe_id == recipe.pk
    assert (meal.calories, meal.protein_grams, meal.fat_grams) == (500, 20, None)
    MealPlan.objects.create(user=owner, meal_date=meal.meal_date, meal_type="dinner", recipe_name="Takeout")
    week = client.get(response.url)
    assert week.context["week_start"] == date(2026, 12, 7)
    assert week.context["nutrition"]["calories"] == {"value": 500, "partial": True}


def test_pantry_matches_only_owned_food_in_enough_quantity(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    recipe = Recipe.objects.create(user=owner, title="Rice bowl")
    for index in (1, 2):
        RecipeIngredient.objects.create(recipe=recipe, position=index, name="Rice", amount="1/2", unit="cup")
    InventoryItem.objects.create(user=other, name="rice", is_food=True, quantity=10, unit="cup")
    InventoryItem.objects.create(user=owner, name="rice", is_food=False, quantity=10, unit="cup")
    food = InventoryItem.objects.create(user=owner, name="RICE", is_food=True, quantity="0.7", unit="cups")
    client.force_login(owner)
    url = reverse("recipe_list")
    assert not client.get(url, {"stock": "available"}).context["cards"]
    food.quantity = 1
    food.save(update_fields=["quantity"])
    assert client.get(url, {"stock": "available"}).context["cards"][0]["recipe"] == recipe
