import hashlib
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import F, Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .api_support import after_page, iso_day, page_options
from .inventory_service import change_inventory
from .models import InventoryAccessToken, InventoryChange, InventoryItem
from .share_access import may_issue_credentials


STOCK_FIELDS = (
    "id", "name", "quantity", "unit", "location", "printed_date",
    "opened_on", "cooked_on", "frozen_on", "revision",
)
STOCK_EDIT_FIELDS = {"name", "unit", "location", "reorder_threshold"}
FOOD_DATES = {"printed_date", "opened_on", "cooked_on", "frozen_on"}


def authenticate_inventory(request):
    scheme, _, raw_token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not 20 <= len(raw_token) <= 128:
        return None

    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    access = InventoryAccessToken.objects.select_related("user").filter(
        token_hash=digest,
        revoked_at__isnull=True,
        user__is_active=True,
    ).first()

    if access is None:
        return None
    if not may_issue_credentials(access.user):
        return None

    now = timezone.now()
    cutoff = now - timedelta(minutes=5)
    if access.last_used_at is None or access.last_used_at < cutoff:
        try:
            InventoryAccessToken.objects.filter(pk=access.pk, revoked_at__isnull=True).filter(
                Q(last_used_at__isnull=True) | Q(last_used_at__lt=cutoff)
            ).update(last_used_at=now)
        except OperationalError as exc:
            # SQLite may temporarily lock writes while a stock change is committed.
            if "locked" not in str(exc).lower():
                raise
    return access


def stock_query(access, section):
    return InventoryItem.objects.filter(
        user_id=access.user_id, is_food=section != "household_items",
    )


def stock_access(request, section, action):
    access = authenticate_inventory(request)
    if access is None:
        return None, JsonResponse({"error": "Unauthorized"}, status=401, headers={"WWW-Authenticate": "Bearer"})
    if not access.allows(f"{section}:{action}"):
        return None, inventory_error(f"This token cannot {action} this stock section.", 403)
    return access, None


@never_cache
@require_GET
def inventory_list(request, section="inventory", pk=None):
    access, failure = stock_access(request, section, "read")
    if failure is not None:
        return failure
    items = stock_query(access, section).order_by("name", "pk")
    response = {
        "account": access.user.get_username(),
        "can_write": access.allows(f"{section}:write"),
        "scopes": access.scopes,
    }
    if section == "inventory":
        # Keep the original PowerShell and connected-tool response intact.
        response["items"] = list(items.filter(archived=False, quantity__gt=0).values(*STOCK_FIELDS))
        return JsonResponse(response)

    fields = (*STOCK_FIELDS, "reorder_threshold", "is_food", "archived", "updated_at", "low_stock")
    items = items.annotate(low_stock=Q(quantity__lte=F("reorder_threshold")))
    if request.GET.get("include_archived") != "1":
        items = items.filter(archived=False)
    if pk is not None:
        item = items.filter(pk=pk).values(*fields).first()
        if item is None:
            return inventory_error("Stock item not found.", 404)
        response["item"] = item
        return JsonResponse(response)
    try:
        offset, limit = page_options(request.GET)
        stock = request.GET.get("stock", "all")
        conditions = {
            "all": Q(), "in": Q(quantity__gt=0), "out": Q(quantity=0),
            "low": Q(quantity__lte=F("reorder_threshold")),
        }
        if stock not in conditions:
            raise ValueError("Use stock=all, in, out, or low.")
        changed_since = request.GET.get("changed_since")
        if changed_since is not None:
            if len(changed_since) > 40:
                raise ValueError("Pass an ISO timestamp with timezone for changed_since.")
            since = parse_datetime(changed_since)
            if since is None or timezone.is_naive(since):
                raise ValueError("Pass an ISO timestamp with timezone for changed_since.")
            items = items.filter(updated_at__gte=since)
    except ValueError as error:
        return inventory_error(str(error), 400)
    items = items.filter(conditions[stock])
    query = request.GET.get("q", "").strip()[:160]
    location = request.GET.get("location", "").strip()[:160]
    if query:
        items = items.filter(Q(name__icontains=query) | Q(location__icontains=query))
    if location:
        items = items.filter(location__iexact=location)
    page = list(items.values(*fields)[offset:offset + limit + 1])
    response.update({"items": page[:limit], "next_offset": after_page(offset, limit, page)})
    return JsonResponse(response)


def inventory_error(message, status):
    return JsonResponse({"error": message}, status=status)


def inventory_result(change, *, replayed):
    return JsonResponse({
        "request_id": str(change.request_id),
        "change_id": change.pk,
        "item_id": change.item_id,
        "revision": change.item_revision,
        "recorded_quantity": change.after["quantity"],
        "unit": change.after["unit"],
        "replayed": replayed,
    }, status=200 if replayed else 201)


def inventory_replay(owner_id, request_id, fingerprint):
    change = InventoryChange.objects.filter(
        user_id=owner_id, request_id=request_id
    ).first()
    if change is None:
        return None
    if change.request_fingerprint != fingerprint:
        return inventory_error("This request ID was used for a different edit.", 409)
    return inventory_result(change, replayed=True)


def read_metadata(data, section):
    values = {}
    for field in STOCK_EDIT_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if field == "reorder_threshold":
            if type(value) is not int or value < 0:
                raise ValueError("Send reorder_threshold as a nonnegative integer.")
        else:
            if not isinstance(value, str) or (field != "location" and not value.strip()):
                raise ValueError(f"Provide a valid {field}.")
            value = value.strip()
        values[field] = value
    if section == "pantry":
        for field in FOOD_DATES & data.keys():
            values[field] = None if data[field] is None else iso_day(data[field])
    return values


@csrf_exempt
@never_cache
@require_POST
def inventory_write(request, section="inventory"):
    access, failure = stock_access(request, section, "write")
    if failure is not None:
        return failure
    owner_id = access.user_id

    if request.content_type != "application/json":
        return inventory_error("Send an application/json request.", 415)
    if len(request.body) > 4096:
        return inventory_error("Request is too large.", 413)

    legacy = section == "inventory"
    quantity = None
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError
        request_id = UUID(data["request_id"])
        operation = data["operation"]
        operations = ("add", "use", "set") if legacy else ("add", "use", "set", "restock", "edit", "archive")
        if operation not in operations:
            raise ValueError
        if operation in {"add", "use", "set", "restock"}:
            quantity_text = data["quantity"]
            if not isinstance(quantity_text, str) or len(quantity_text) > 32:
                raise ValueError
            quantity = Decimal(quantity_text)
            if not quantity.is_finite() or quantity < 0 or (quantity == 0 and operation != "set"):
                raise ValueError
            InventoryItem._meta.get_field("quantity").run_validators(quantity)
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation, ValidationError):
        return inventory_error("Invalid request ID, operation, or quantity.", 400)

    if not legacy:
        allowed = {"request_id", "operation"}
        if operation != "add":
            allowed.update(("item_id", "expected_revision"))
        if operation in {"add", "use", "set", "restock"}:
            allowed.update(("quantity", "unit"))
        if operation in {"add", "edit"}:
            allowed.update(STOCK_EDIT_FIELDS)
            if section == "pantry":
                allowed.update(FOOD_DATES)
        if data.keys() - allowed:
            return inventory_error("One or more fields are unsupported for this operation.", 400)

    payload = data if legacy else [section, data]
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    item_id = revision = None
    try:
        with transaction.atomic():
            previous = inventory_replay(owner_id, request_id, fingerprint)
            if previous is not None:
                return previous
            if operation == "add":
                if legacy:
                    values = read_metadata({key: data[key] for key in ("name", "location", "unit") if key in data}, section)
                else:
                    values = read_metadata(data, section)
                if not values.get("name"):
                    return inventory_error("Provide a name for the stock item.", 400)
                values.update(quantity=quantity, is_food=section != "household_items")
                action = "add"
            else:
                item_id = data.get("item_id")
                revision = data.get("expected_revision")
                if (
                    type(item_id) is not int or not 0 < item_id <= 2**63 - 1
                    or type(revision) is not int or revision < 0
                ):
                    return inventory_error("Provide an item ID and expected revision.", 400)

                item = stock_query(access, section).filter(pk=item_id, archived=False).first()
                if item is None or item.revision != revision:
                    previous = inventory_replay(owner_id, request_id, fingerprint)
                    if previous is not None:
                        return previous
                    if item is None:
                        return inventory_error("Stock item not found.", 404)
                    return inventory_error("Inventory changed. Read it again before editing.", 409)
                if operation == "edit":
                    values = read_metadata(data, section)
                    if not values:
                        return inventory_error("Provide at least one field to edit.", 400)
                    action = "edit"
                elif operation == "archive":
                    values, action = {"archived": True}, "archive"
                else:
                    if data.get("unit") != item.unit:
                        return inventory_error(f"Send the quantity in {item.unit}.", 400)
                    if operation == "use":
                        if quantity > item.quantity:
                            return inventory_error("The amount used exceeds the stock on hand.", 400)
                        quantity = item.quantity - quantity
                    elif operation == "restock":
                        quantity = item.quantity + quantity
                    values, action = {"quantity": quantity}, "edit"

            change = change_inventory(
                user=access.user, action=action, values=values, item_id=item_id,
                expected_revision=revision, source=f"Token #{access.pk}: {access.label}"[:32],
                request_id=request_id, request_fingerprint=fingerprint, return_change=True,
            )

        return inventory_result(change, replayed=False)

    except ValueError as error:
        return inventory_error(str(error), 400)
    except ValidationError as error:
        previous = inventory_replay(owner_id, request_id, fingerprint)
        if previous is not None:
            return previous
        current = stock_query(access, section).filter(pk=item_id, archived=False).first()
        if item_id is not None and (current is None or current.revision != revision):
            return inventory_error("Inventory changed. Read it again before editing.", 409)
        return inventory_error(" ".join(error.messages), 400)
    except IntegrityError:
        previous = inventory_replay(owner_id, request_id, fingerprint)
        if previous is not None:
            return previous
        if InventoryChange.objects.filter(request_id=request_id).exists():
            return inventory_error("Request ID is already in use.", 409)
        raise
    except OperationalError as error:
        if "locked" in str(error).lower():
            return inventory_error("Database is busy. Retry with the same request ID.", 503)
        raise
