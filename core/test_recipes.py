import hashlib
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import ActivityEntry, InventoryAccessToken, Recipe


pytestmark = pytest.mark.django_db


def token_headers(user, scopes):
    token = uuid4().hex
    InventoryAccessToken.objects.create(
        user=user, label="Test connection", scopes=scopes,
        token_hash=hashlib.sha256(token.encode("ascii")).hexdigest(),
    )
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def recipe_payload():
    return {
        "request_id": str(uuid4()),
        "recipe": {"title": "Tuna tostadas", "servings": 2},
        "ingredients": [{"name": "Tuna", "amount": "1", "unit": "can"}, {"name": "Chile"}],
        "steps": [{"instruction": "Drain the tuna."}, {"instruction": "Mix and serve."}],
    }


def test_recipe_website_edit_and_activity(client):
    user = get_user_model().objects.create_user("cook")
    client.force_login(user)
    form = {
        "title": "Tuna tostadas", "servings": "2",
        "ingredient_lines": "Tuna | 1 | can\nChile",
        "step_lines": "Drain the tuna.\nMix and serve. | 5",
    }
    response = client.post(reverse("recipe_add"), form)
    assert response.status_code == 302
    recipe = Recipe.objects.get(user=user)
    assert client.get(response.url).status_code == 200
    assert b"Tuna tostadas" in client.get(reverse("recipe_list"), {"q": "tuna"}).content
    assert recipe.steps.last().timer_minutes == 5

    url = reverse("recipe_edit", args=[recipe.pk])
    form.update(title="Spicy tuna tostadas", revision=recipe.revision)
    assert client.post(url, form).status_code == 302
    assert client.post(url, form).status_code == 200
    recipe.refresh_from_db()
    assert recipe.title == "Spicy tuna tostadas"
    entry = ActivityEntry.objects.get(section="recipes", action="edit", user=user)
    assert entry.before["title"] == "Tuna tostadas"
    assert entry.after["title"] == recipe.title
    assert ActivityEntry.objects.filter(user=user, section="recipes").count() == 2


def test_recipe_scopes_isolation_and_retries(client):
    User = get_user_model()
    owner = User.objects.create_user("owner")
    other = User.objects.create_user("other")
    writer = token_headers(owner, ["recipes:read", "recipes:write"])
    reader = token_headers(owner, ["recipes:read"])
    stranger = token_headers(other, ["recipes:read", "recipes:write"])
    unscoped = token_headers(owner, ["inventory:read"])
    write = reverse("recipe_api_write")
    listing = reverse("recipe_api_list")
    payload = recipe_payload()

    assert client.get(listing).status_code == 401
    assert client.get(listing, **unscoped).status_code == 403
    assert client.post(write, payload, content_type="application/json", **reader).status_code == 403
    created = client.post(write, payload, content_type="application/json", **writer)
    assert created.status_code == 201
    recipe = created.json()["recipe"]
    repeated = client.post(write, payload, content_type="application/json", **writer)
    assert repeated.status_code == 200
    assert repeated.json()["replayed"] is True
    assert repeated.json()["change_id"] == created.json()["change_id"]
    assert Recipe.objects.filter(user=owner).count() == 1
    assert ActivityEntry.objects.filter(user=owner, section="recipes").count() == 1

    detail = reverse("recipe_api_detail", args=[recipe["id"]])
    assert client.get(detail, **reader).json()["recipe"]["ingredients"][1]["amount"] == ""
    assert client.get(detail, **stranger).status_code == 404
    assert client.get(listing, **stranger).json()["recipes"] == []

    update = dict(payload, request_id=str(uuid4()), recipe_id=recipe["id"],
                  expected_revision=recipe["revision"], recipe={"title": "Updated recipe"})
    assert client.post(write, update, content_type="application/json", **stranger).status_code == 404
    assert client.post(write, update, content_type="application/json", **writer).status_code == 200
    update["request_id"] = str(uuid4())
    assert client.post(write, update, content_type="application/json", **writer).status_code == 409

    client.force_login(other)
    assert client.get(reverse("recipe_detail", args=[recipe["id"]])).status_code == 404
    assert client.post(reverse("recipe_edit", args=[recipe["id"]])).status_code == 404

    payload["recipe"]["title"] = "Different payload"
    assert client.post(write, payload, content_type="application/json", **writer).status_code == 409


def test_invalid_recipe_leaves_no_partial_records(client):
    user = get_user_model().objects.create_user("cook")
    headers = token_headers(user, ["recipes:write"])
    payload = recipe_payload()
    payload["steps"] = [{"instruction": "Mix"}, {"instruction": ""}]
    response = client.post(
        reverse("recipe_api_write"), payload, content_type="application/json", **headers,
    )
    assert response.status_code == 400
    assert not Recipe.objects.filter(user=user).exists()
    assert not ActivityEntry.objects.filter(user=user, section="recipes").exists()

