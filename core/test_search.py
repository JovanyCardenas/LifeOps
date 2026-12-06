import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from .models import InventoryItem, Recipe, Requirement


pytestmark = pytest.mark.django_db


def test_workspace_search_requires_login(client):
    response = client.get(reverse("workspace_search"), {"q": "dinner"})
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))


def test_workspace_search_finds_owned_active_records_across_modules(client):
    owner = User.objects.create_user("owner")
    other = User.objects.create_user("other")
    requirement = Requirement.objects.create(user=owner, title="Dinner prep", notes="Sunday")
    recipe = Recipe.objects.create(user=owner, title="Sunday dinner")
    Recipe.objects.create(user=other, title="Private Sunday dinner")
    InventoryItem.objects.create(user=owner, name="Archived Sunday dinner", archived=True)
    client.force_login(owner)

    response = client.get(reverse("workspace_search"), {"q": "sunday DINNER"})

    assert response.status_code == 200
    groups = {group["label"]: group["results"] for group in response.context["groups"]}
    assert groups == {
        "Requirements": [{
            "label": "Dinner prep",
            "url": reverse("module_edit", kwargs={"module": "requirements", "pk": requirement.pk}),
        }],
        "Recipes": [{
            "label": "Sunday dinner",
            "url": reverse("recipe_detail", kwargs={"pk": recipe.pk}),
        }],
    }


def test_workspace_search_handles_blank_and_unmatched_queries(client):
    client.force_login(User.objects.create_user("owner"))
    url = reverse("workspace_search")

    blank = client.get(url, {"q": "  "})
    unmatched = client.get(url, {"q": "missing"})

    assert blank.context["groups"] == []
    assert b"No matches" not in blank.content
    assert b"No matches" in unmatched.content
