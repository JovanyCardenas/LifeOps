import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.views.decorators.cache import never_cache
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .household_access import household_for
from .household_models import HouseholdSidebarPreference
from .models import Profile
from .navigation import household_sidebar_layout, sidebar_layout


@login_required
@require_safe
def workspace_settings(request):
    return render(request, "core/workspace_settings.html")


def posted_position(data, key, default):
    try:
        position = int(data.get(f"position_{key}", default))
    except ValueError:
        position = default
    return min(999, max(0, position))


def posted_sidebar(data, rows):
    current = {item["key"]: item["position"] for item in rows}
    preferences = {
        row["key"]: {
            "position": posted_position(data, row["key"], current[row["key"]]),
            "visible": data.get(f"visible_{row['key']}") == "on",
        }
        for row in rows if row["kind"] == "link"
    }
    dividers = []
    keys = dict.fromkeys(data.getlist("divider_key"))
    for key in keys:
        if not re.fullmatch(r"divider-[a-z0-9-]{1,30}", key) or data.get(f"remove_{key}") == "on":
            continue
        dividers.append({
            "key": key, "label": data.get(f"label_{key}", "").strip()[:40],
            "position": posted_position(data, key, len(current) + 1),
        })
    preferences["_dividers"] = dividers
    return preferences


def updated_sidebar(request, rows, *, existing=None):
    action = request.POST.get("action")
    if action == "reset":
        messages.success(request, "Default sidebar restored.")
        return {}
    preferences = {**(existing or {}), **posted_sidebar(request.POST, rows)}
    if action == "add_divider":
        dividers = preferences["_dividers"]
        keys = {row["key"] for row in dividers}
        index = 1
        while f"divider-{index}" in keys:
            index += 1
        dividers.append({"key": f"divider-{index}", "label": "", "position": 999})
        messages.success(request, "Divider added. You can give it a label or move it.")
    else:
        messages.success(request, "Sidebar preferences saved.")
    return preferences


@login_required
@require_http_methods(["GET", "POST"])
def sidebar_settings(request):
    if request.method == "POST":
        profile, _ = Profile.objects.get_or_create(user=request.user)
        profile.sidebar_preferences = updated_sidebar(request, sidebar_layout(request.user))
        profile.save(update_fields=["sidebar_preferences"])
        return redirect("sidebar_settings")
    return render(request, "core/sidebar_settings.html", {"items": sidebar_layout(request.user)})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def household_sidebar_settings(request, pk):
    disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
    if request.method == "POST":
        with transaction.atomic():
            home = household_for(request.user, pk, lock=True)
            saved = HouseholdSidebarPreference.objects.filter(user=request.user, household=home)
            current = saved.values_list("layout", flat=True).first() or {}
            rows = household_sidebar_layout(home, request.user, disabled, preferences=current)
            layout = updated_sidebar(request, rows, existing=current)
            if layout:
                saved.update_or_create(user=request.user, household=home, defaults={"layout": layout})
            else:
                saved.delete()
        return redirect("household_sidebar_settings", pk=pk)
    home = household_for(request.user, pk)
    return render(request, "core/sidebar_settings.html", {
        "items": household_sidebar_layout(home, request.user, disabled), "sidebar_household": home,
    })


@login_required
@require_POST
def quick_theme(request):
    theme = request.POST.get("theme")
    if theme not in {"light", "dark"}:
        return HttpResponseBadRequest("Choose Light or Dark.")
    Profile.objects.update_or_create(user=request.user, defaults={"theme": theme})
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"theme": theme})
    next_url = request.POST.get("next", "")
    if next_url.startswith("/") and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("dashboard")
