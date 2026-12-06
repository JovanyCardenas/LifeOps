from io import BytesIO
from urllib.parse import urlsplit

import qrcode
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .household_access import household_for
from .household_models import HouseholdItem
from .household_views import page_context
from .models import InventoryItem


def items_for(user, household):
    if household:
        return HouseholdItem.objects.filter(household=household)
    return InventoryItem.objects.filter(user=user, is_food=False, archived=False)


def routes_for(household, item):
    if household:
        return (
            reverse("household_inventory_scan", args=[household.pk, item.pk]),
            reverse("household_inventory_qr", args=[household.pk, item.pk]),
            reverse("household_record_edit", args=[household.pk, "inventory", item.pk]),
            reverse("household_item_care", args=[household.pk, item.pk]),
        )
    return (
        reverse("inventory_scan", args=[item.pk]), reverse("inventory_qr", args=[item.pk]),
        reverse("module_edit", args=["inventory", item.pk]), reverse("inventory_care", args=[item.pk]),
    )


def label_origin(request):
    base = settings.LIFEOPS_PUBLIC_URL
    try:
        parsed = urlsplit(base)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not (
            parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path
        ):
            return base
    except ValueError:
        pass
    return request.build_absolute_uri("/").rstrip("/")


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def labels(request, pk=None):
    household = household_for(request.user, pk) if pk is not None else None
    inventory = items_for(request.user, household).order_by("name", "pk")
    query = request.GET.get("q", "").strip()[:120]
    printed = []
    size = "compact" if request.POST.get("size") == "compact" else "standard"
    if request.method == "POST":
        selected = request.POST.getlist("item")
        if (not selected or len(selected) > 40 or len(set(selected)) != len(selected)
                or any(not value.isascii() or not value.isdecimal() or len(value) > 18 for value in selected)):
            return HttpResponseBadRequest("Select between 1 and 40 inventory items.")
        records = list(inventory.filter(pk__in=selected))
        if len(records) != len(selected):
            return HttpResponseBadRequest("One of the selected items is unavailable.")
        printed = [{"item": item, "qr": routes_for(household, item)[1]} for item in records]
    if query:
        inventory = inventory.filter(Q(name__icontains=query) | Q(location__icontains=query))
    return render(request, "core/inventory_labels.html", {
        **(page_context(request, household, "inventory") if household else {}),
        "rows": Paginator(inventory, 40).get_page(request.GET.get("page")), "query": query,
        "printed": printed, "size": size, "origin": label_origin(request),
    })


@login_required
@never_cache
@require_safe
def scan(request, item_id, pk=None):
    household = household_for(request.user, pk) if pk is not None else None
    item = get_object_or_404(items_for(request.user, household), pk=item_id)
    _, _, edit, care = routes_for(household, item)
    return render(request, "core/inventory_scan.html", {
        **(page_context(request, household, "inventory") if household else {}),
        "item": item, "edit": edit, "care": care,
    })


@login_required
@never_cache
@require_safe
def qr_image(request, item_id, pk=None):
    household = household_for(request.user, pk) if pk is not None else None
    item = get_object_or_404(items_for(request.user, household), pk=item_id)
    target = label_origin(request) + routes_for(household, item)[0]
    image = qrcode.make(target, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=4)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return HttpResponse(buffer.getvalue(), content_type="image/png", headers={
        "X-Content-Type-Options": "nosniff",
    })
