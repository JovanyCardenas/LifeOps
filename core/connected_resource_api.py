import hashlib
import json
from uuid import UUID

from django.db import IntegrityError, OperationalError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .api_support import after_page, iso_day, page_options
from .connected_api import error
from .habit_checkins import set_habit_checkin
from .inventory_api import authenticate_inventory
from .models import ActivityEntry, Habit, HabitCheckIn, Recipe
from .pantry_matching import pantry_stock, recipe_stock


def access_for(request, *scope_groups):
    access = authenticate_inventory(request)
    if access is None:
        return None, JsonResponse({"error": "Unauthorized"}, status=401, headers={"WWW-Authenticate": "Bearer"})
    if not all(any(access.allows(scope) for scope in group) for group in scope_groups):
        return None, error("This token lacks a required permission.", 403)
    return access, None


def numeric_id(value):
    raw = str(value)
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or not 0 < int(raw) <= 2**63 - 1:
        raise ValueError("Use a positive record ID.")
    return int(raw)


def date_window(params):
    start = iso_day(params["start"]) if "start" in params else None
    end = iso_day(params["end"]) if "end" in params else None
    if start and end and start > end:
        raise ValueError("The start date must be on or before the end date.")
    return start, end


@never_cache
@require_GET
def budget_transactions(request):
    access, failure = access_for(request, ("budget:read",))
    if failure is not None:
        return failure
    entries = ActivityEntry.objects.filter(
        user_id=access.user_id, section="budget", action="expense", after__event__isnull=False,
    )
    try:
        offset, limit = page_options(request.GET)
        start, end = date_window(request.GET)
        category = request.GET.get("category_id")
        if category is not None:
            entries = entries.filter(record_id=numeric_id(category))
    except ValueError as exc:
        return error(str(exc), 400)
    if start:
        entries = entries.filter(after__event__date__gte=start.isoformat())
    if end:
        entries = entries.filter(after__event__date__lte=end.isoformat())
    page = list(entries.order_by("-after__event__date", "-pk").values(
        "id", "record_id", "record_label", "source", "created_at", "after__event",
    )[offset:offset + limit + 1])
    return JsonResponse({
        "account": access.user.username,
        "transactions": [{
            "id": row["id"], "category_id": row["record_id"], "category": row["record_label"],
            "source": row["source"], "created_at": row["created_at"],
            **row["after__event"],
        } for row in page[:limit]],
        "next_offset": after_page(offset, limit, page),
    })


@never_cache
@require_GET
def habit_checkins(request):
    access, failure = access_for(request, ("habit_checkins:read",))
    if failure is not None:
        return failure
    checkins = HabitCheckIn.objects.filter(habit__user_id=access.user_id)
    try:
        offset, limit = page_options(request.GET)
        start, end = date_window(request.GET)
        habit_id = request.GET.get("habit_id")
        if habit_id is not None:
            checkins = checkins.filter(habit_id=numeric_id(habit_id))
    except ValueError as exc:
        return error(str(exc), 400)
    if start:
        checkins = checkins.filter(date__gte=start)
    if end:
        checkins = checkins.filter(date__lte=end)
    page = list(checkins.order_by("-date", "-pk").values("id", "habit_id", "date", "habit__name")[
        offset:offset + limit + 1
    ])
    return JsonResponse({
        "account": access.user.username, "checkins": [
            {"id": row["id"], "habit_id": row["habit_id"], "habit": row["habit__name"], "date": row["date"]}
            for row in page[:limit]
        ],
        "next_offset": after_page(offset, limit, page),
    })


def checkin_result(entry, fingerprint, *, replayed):
    if entry.request_fingerprint != fingerprint:
        return error("This request ID was previously used for a different check-in.", 409)
    return JsonResponse({**entry.after, "request_id": str(entry.request_id), "replayed": replayed})


@csrf_exempt
@never_cache
@require_POST
def habit_checkin_change(request):
    access, failure = access_for(request, ("habit_checkins:write",))
    if failure is not None:
        return failure
    if request.content_type != "application/json":
        return error("Send an application/json request.", 415)
    if len(request.body) > 4096:
        return error("Request is too large.", 413)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or data.keys() != {"request_id", "habit_id", "date", "status"}:
            raise ValueError
        request_id = UUID(data["request_id"])
        if type(data["habit_id"]) is not int:
            raise ValueError
        habit_id = numeric_id(data["habit_id"])
        day = iso_day(data["date"])
        if day > timezone.localdate() or data["status"] not in ("done", "undo"):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        return error("Provide a request UUID, habit ID, date through today, and status done or undo.", 400)

    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    history = ActivityEntry.objects.filter(user_id=access.user_id, section="habit_checkins", request_id=request_id)
    try:
        with transaction.atomic():
            previous = history.first()
            if previous:
                return checkin_result(previous, fingerprint, replayed=True)
            habit = Habit.objects.select_for_update().filter(pk=habit_id, user_id=access.user_id).first()
            if habit is None:
                return error("Habit not found.", 404)
            done = data["status"] == "done"
            changed = set_habit_checkin(habit, day, done)
            entry = ActivityEntry.objects.create(
                user_id=access.user_id, section="habit_checkins", action=data["status"],
                record_id=habit.pk, record_label=habit.name, request_id=request_id,
                request_fingerprint=fingerprint, source=f"Token #{access.pk}: {access.label}",
                after={"habit_id": habit_id, "date": day.isoformat(), "done": done, "changed": changed},
            )
    except IntegrityError:
        previous = history.first()
        if previous:
            return checkin_result(previous, fingerprint, replayed=True)
        raise
    except OperationalError as exc:
        if "locked" in str(exc).lower():
            return error("Database is busy. Retry with the same request ID.", 503)
        raise
    return checkin_result(entry, fingerprint, replayed=False)


@never_cache
@require_GET
def recipe_pantry_matches(request):
    access, failure = access_for(request, ("recipes:read",), ("pantry:read", "inventory:read"))
    if failure is not None:
        return failure
    recipes = Recipe.objects.filter(user_id=access.user_id, archived=False).order_by("title", "pk")
    query = request.GET.get("q", "").strip()[:180]
    if query:
        recipes = recipes.filter(title__icontains=query)
    try:
        offset, limit = page_options(request.GET, default=20, maximum=50)
        recipe_id = request.GET.get("recipe_id")
        if recipe_id is not None:
            recipes = recipes.filter(pk=numeric_id(recipe_id))
    except ValueError as exc:
        return error(str(exc), 400)
    page = list(recipes.prefetch_related("ingredients")[offset:offset + limit + 1])
    stock = pantry_stock(access.user) if page else {}
    return JsonResponse({
        "account": access.user.username,
        "matches": [{"id": recipe.pk, "title": recipe.title, **recipe_stock(recipe, stock)} for recipe in page[:limit]],
        "next_offset": after_page(offset, limit, page),
    })
