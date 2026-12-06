import hashlib
import json
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from django.utils.dateparse import parse_date
from django.urls import reverse

from .api_support import after_page, page_options
from .access_scopes import TOOL_SECTIONS

from .connected_records import (
    RECORD_FORMS, RecordConflict, finance_values, record_data, records_for, save_record,
)
from .schedule_occurrences import schedule_occurrences
from .inventory_api import authenticate_inventory
from .models import ActivityEntry


def error(message, status):
    return JsonResponse({"error": message}, status=status)


def authorize(request, section, operation):
    if section not in RECORD_FORMS:
        return None, error("Unknown section.", 404)
    access = authenticate_inventory(request)
    if access is None:
        response = error("Unauthorized", 401)
        response["WWW-Authenticate"] = "Bearer"
        return None, response
    if not access.allows(f"{section}:{operation}"):
        return None, error(f"This token cannot {operation} {section}.", 403)
    return access, None


@never_cache
@require_GET
def read_records(request, section, pk=None):
    access, failure = authorize(request, section, "read")
    if failure is not None:
        return failure
    records = records_for(access.user, section)
    account = access.user.get_username()
    if pk is not None:
        record = records.filter(pk=pk).first()
        if record is None:
            return error("Record not found.", 404)
        return JsonResponse({"account": account, "record": record_data(section, record)})

    try:
        offset, limit = page_options(request.GET)
    except ValueError as exc:
        return error(str(exc), 400)
    if section == "schedule" and "start" in request.GET:
        try:
            start = parse_date(request.GET["start"])
            days = int(request.GET.get("days", 7))
            if start is None or not 1900 <= start.year <= 9998 or not 1 <= days <= 31:
                raise ValueError
        except ValueError:
            return error("Use an ISO start date and a range of 1 to 31 days.", 400)
        end = start + timedelta(days=days - 1)
        query = request.GET.get("q", "").strip()[:180].casefold()
        occurrences = schedule_occurrences(access.user, start, end)
        if query:
            occurrences = [
                item for item in occurrences
                if query in item.title.casefold() or query in item.location.casefold()
            ]
        return JsonResponse({
            "account": account,
            "records": [record_data(section, item) for item in occurrences[offset:offset + limit]],
            "next_offset": offset + limit if len(occurrences) > offset + limit else None,
        })

    query = request.GET.get("q", "").strip()[:180]
    if query:
        search_fields = {
            "schedule": ("title", "location"), "requirements": ("title", "notes"),
            "habits": ("name",), "budget": ("name",), "debt": ("name",),
            "meals": ("recipe_name",), "career": ("company", "role", "location", "contact_name"),
            "messages": ("body",),
        }
        conditions = Q()
        for field in search_fields[section]:
            conditions |= Q(**{f"{field}__icontains": query})
        records = records.filter(conditions)
    page = list(records[offset:offset + limit + 1])
    return JsonResponse({
        "account": account, "records": [record_data(section, item) for item in page[:limit]],
        "next_offset": after_page(offset, limit, page),
    })


def result(entry, *, replayed, status):
    return JsonResponse({
        "account": entry.user.get_username(), "record": entry.after,
        "change_id": entry.pk, "request_id": str(entry.request_id), "replayed": replayed,
    }, status=status)


def replay(user, section, request_id, fingerprint):
    entry = ActivityEntry.objects.filter(user=user, section=section, request_id=request_id).first()
    if entry is None:
        return None
    if entry.request_fingerprint != fingerprint:
        return error("Request ID already used for different data.", 409)
    return result(entry, replayed=True, status=200)


@csrf_exempt
@never_cache
@require_POST
def write_record(request, section):
    access, failure = authorize(request, section, "write")
    if failure is not None:
        return failure
    if request.content_type != "application/json":
        return error("Send an application/json request.", 415)
    if len(request.body) > 32768:
        return error("Request is too large.", 413)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) - {
            "request_id", "operation", "id", "expected_revision", "values",
        }:
            raise ValueError
        request_id = UUID(data["request_id"])
        operation = data["operation"]
        values = data["values"]
        if not isinstance(values, dict) or any(
            type(value) not in (str, int, bool, type(None)) for value in values.values()
        ):
            raise ValueError
        allowed = {
            "budget": ("add", "edit", "expense"),
            "debt": ("add", "edit", "payment"),
            "messages": ("send",),
        }.get(section, ("add", "edit"))
        if operation not in allowed:
            raise ValueError
        creating = operation in ("add", "send")
        if not creating and (
            type(data.get("id")) is not int or not 0 < data["id"] <= 2**63 - 1
            or not isinstance(data.get("expected_revision"), str)
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        return error("Invalid request ID, operation, record ID, revision, or values.", 400)

    fingerprint = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    user = access.user
    previous = replay(user, section, request_id, fingerprint)
    if previous is not None:
        return previous

    form_class = RECORD_FORMS[section]
    record = None
    before = {}
    event = None
    if not creating:
        record = records_for(user, section).filter(pk=data["id"]).first()
        if record is None:
            return error("Record not found.", 404)
        before = record_data(section, record)
        if data["expected_revision"] != before["revision"]:
            previous = replay(user, section, request_id, fingerprint)
            if previous is not None:
                return previous
            return error("The record changed. Read it again before editing.", 409)

    if operation in ("expense", "payment"):
        try:
            values, event = finance_values(section, operation, before, values)
        except ValueError as exc:
            return error(str(exc), 400)
    if set(values) - set(form_class.base_fields):
        return error("One or more fields are unsupported.", 400)

    if section == "messages":
        form = form_class(values, current_user=user)
        form.fields["recipient"].queryset = form.fields["recipient"].queryset.filter(is_active=True)
    else:
        original = {field: before[field] for field in form_class.base_fields} if record else {}
        initial = form_class().initial
        defaults = {
            field: field_config.initial for field, field_config in form_class.base_fields.items()
            if field_config.initial is not None and not callable(field_config.initial)
        }
        form_kwargs = {"current_user": user} if section == "meals" else {}
        form = form_class({**defaults, **initial, **original, **values}, instance=record, **form_kwargs)
    if not form.is_valid():
        return JsonResponse({"error": "Check the supplied fields.", "fields": form.errors.get_json_data()}, status=400)

    try:
        entry = save_record(
            user=user, section=section, record=form.save(commit=False),
            before=before, action=operation, source=f"Token #{access.pk}: {access.label}",
            request_id=request_id, fingerprint=fingerprint, event=event,
        )
    except (RecordConflict, IntegrityError) as exc:
        previous = replay(user, section, request_id, fingerprint)
        if previous is not None:
            return previous
        if isinstance(exc, RecordConflict):
            return error(str(exc), 409)
        raise
    except ValidationError as exc:
        return error(" ".join(exc.messages), 400)
    except OperationalError as exc:
        if "locked" in str(exc).lower():
            return error("Database busy. Retry with the same request ID.", 503)
        raise
    return result(entry, replayed=False, status=201 if creating else 200)



@never_cache
@require_GET
def connection_info(request):
    access = authenticate_inventory(request)
    if access is None:
        response = error("Unauthorized", 401)
        response["WWW-Authenticate"] = "Bearer"
        return response
    dedicated = {
        "inventory": ("inventory_api_list", "inventory_api_write"),
        "pantry": ("pantry_api_list", "pantry_api_write"),
        "household_items": ("items_api_list", "items_api_write"),
        "recipes": ("recipe_api_list", "recipe_api_write"),
        "habit_checkins": ("habit_checkins_api", "habit_checkins_api_write"),
    }
    resources = {}
    for key, label in TOOL_SECTIONS:
        if key in dedicated:
            read_route, write_route = dedicated[key]
            read_url, write_url = reverse(read_route), reverse(write_route)
        else:
            read_url = reverse("connected_list", args=[key])
            write_url = reverse("connected_write", args=[key])
        routes = {}
        if access.allows(f"{key}:read"):
            routes["read"] = read_url
        if access.allows(f"{key}:write"):
            routes["write"] = write_url
        if routes:
            resources[key] = {"label": label, **routes}
    if access.allows("budget:read"):
        resources["budget"]["transactions"] = reverse("budget_api_transactions")
    if access.allows("recipes:read") and (access.allows("pantry:read") or access.allows("inventory:read")):
        resources["recipes"]["pantry_matches"] = reverse("recipe_api_pantry_matches")
    return JsonResponse({"account": access.user.get_username(), "scopes": access.scopes, "resources": resources})


@never_cache
@require_GET
def record_history(request, section, pk):
    access, failure = authorize(request, section, "read")
    if failure is not None:
        return failure
    if not records_for(access.user, section).filter(pk=pk).exists():
        return error("Record not found.", 404)
    changes = ActivityEntry.objects.filter(user_id=access.user_id, section=section, record_id=pk)
    return JsonResponse({
        "account": access.user.get_username(),
        "changes": list(changes.values("id", "action", "source", "created_at", "before", "after")[:50]),
    })
