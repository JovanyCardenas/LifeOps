import hashlib
import json
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .api_support import after_page, page_options
from .inventory_api import authenticate_inventory
from .models import ActivityEntry, Recipe
from .recipe_service import recipe_snapshot, save_recipe


def recipe_access(request, scope):
    access = authenticate_inventory(request)
    if access is None:
        response = JsonResponse({"error": "Unauthorized"}, status=401)
        response["WWW-Authenticate"] = "Bearer"
        return None, response
    if not access.allows(scope):
        return None, JsonResponse({"error": "Recipe permission required."}, status=403)
    return access, None


@never_cache
@require_GET
def recipe_read(request, pk=None):
    access, error = recipe_access(request, "recipes:read")
    if error is not None:
        return error

    recipes = Recipe.objects.filter(user_id=access.user_id, archived=False)
    if pk is not None:
        recipe = recipes.filter(pk=pk).first()
        if recipe is None:
            return JsonResponse({"error": "Recipe not found."}, status=404)
        return JsonResponse({"account": access.user.get_username(), "recipe": recipe_snapshot(recipe)})

    query = request.GET.get("q", "").strip()[:180]
    if query:
        recipes = recipes.filter(title__icontains=query)
    try:
        offset, limit = page_options(request.GET)
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    page = list(recipes.values("id", "title", "servings", "prep_minutes", "cook_minutes", "revision")[
        offset:offset + limit + 1
    ])
    return JsonResponse({
        "account": access.user.get_username(),
        "recipes": page[:limit], "next_offset": after_page(offset, limit, page),
    })


def replay_recipe(user_id, request_id, fingerprint):
    change = ActivityEntry.objects.filter(
        user_id=user_id, section="recipes", request_id=request_id,
    ).first()
    if change is None:
        return None
    if change.request_fingerprint != fingerprint:
        return JsonResponse({"error": "Request ID was used for a different edit."}, status=409)
    return JsonResponse({"recipe": change.after, "change_id": change.pk, "replayed": True})


@csrf_exempt
@never_cache
@require_POST
def recipe_write(request):
    access, error = recipe_access(request, "recipes:write")
    if error is not None:
        return error
    if request.content_type != "application/json":
        return JsonResponse({"error": "Send JSON."}, status=415)
    if len(request.body) > 65536:
        return JsonResponse({"error": "Request is too large."}, status=413)

    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError
        if set(data) - {"request_id", "recipe_id", "expected_revision", "recipe", "ingredients", "steps"}:
            raise ValueError
        request_id = UUID(data["request_id"])
        values, ingredients, steps = data["recipe"], data["ingredients"], data["steps"]
        recipe_id = data.get("recipe_id")
        revision = data.get("expected_revision")
        if recipe_id is not None and (
            type(recipe_id) is not int or not 0 < recipe_id <= 2**63 - 1
            or type(revision) is not int or revision < 1
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        return JsonResponse({"error": "Invalid recipe request."}, status=400)

    fingerprint = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    previous = replay_recipe(access.user_id, request_id, fingerprint)
    if previous is not None:
        return previous

    if recipe_id is not None:
        current = Recipe.objects.filter(user_id=access.user_id, pk=recipe_id, archived=False).first()
        if current is None:
            return JsonResponse({"error": "Recipe not found."}, status=404)
        if current.revision != revision:
            previous = replay_recipe(access.user_id, request_id, fingerprint)
            if previous is not None:
                return previous
            return JsonResponse({"error": "Recipe changed. Read it again before editing."}, status=409)

    try:
        change = save_recipe(
            user=access.user, values=values, ingredients=ingredients, steps=steps,
            recipe_id=recipe_id, expected_revision=revision,
            source=f"Token #{access.pk}: {access.label}",
            request_id=request_id, request_fingerprint=fingerprint,
        )
    except (IntegrityError, ValidationError) as exc:
        previous = replay_recipe(access.user_id, request_id, fingerprint)
        if previous is not None:
            return previous
        if recipe_id is not None and not Recipe.objects.filter(
            user_id=access.user_id, pk=recipe_id, revision=revision, archived=False,
        ).exists():
            return JsonResponse({"error": "Recipe changed. Read it again before editing."}, status=409)
        if isinstance(exc, ValidationError):
            return JsonResponse({"error": " ".join(exc.messages)}, status=400)
        raise
    except OperationalError as exc:
        if "locked" in str(exc).lower():
            return JsonResponse({"error": "Database busy. Retry with the same request ID."}, status=503)
        raise

    return JsonResponse(
        {"recipe": change.after, "change_id": change.pk, "replayed": False},
        status=201 if recipe_id is None else 200,
    )
