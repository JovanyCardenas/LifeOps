from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.signals import user_logged_in
from django.contrib.sessions.models import Session
from django.db import transaction
from django.dispatch import receiver
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import AccountSession, HandbookGuestLink, Household, InventoryAccessToken, Profile, SharedDisplay
from .workflow_models import CalendarFeed


MODES = {
    "personal": ("Personal", "Plan your days, meals, and expenses."),
    "household": ("Household", "Coordinate chores, shopping, and shared expenses."),
    "both": ("Both", "Use a personal workspace and one or more households."),
}
HOUSEHOLD_CORE = {"dashboard", "households", "today", "notifications", "search", "profile", "messages"}


@receiver(user_logged_in, dispatch_uid="lifeops_account_session")
def record_session(sender, request, user, **kwargs):
    key = request.session.session_key
    if key:
        AccountSession.objects.get_or_create(
            key=key, defaults={"user": user, "device": request.headers.get("User-Agent", "")[:250]},
        )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def workspace_setup(request):
    mode = ""
    if request.method == "POST":
        mode = request.POST.get("mode", "")
        if mode not in {*MODES, "skip"}:
            return HttpResponseBadRequest("Choose a workspace type.")
        if mode == "skip":
            return redirect("dashboard")
        if "households" in getattr(getattr(request, "site_control", None), "disabled_features", []) and mode in {"household", "both"}:
            return HttpResponseBadRequest("Households are currently unavailable.")
        if not request.POST.get("confirm"):
            return render(request, "core/workspace_setup.html", {"modes": MODES, "mode": mode})
        with transaction.atomic():
            profile, _ = Profile.objects.select_for_update().get_or_create(user=request.user)
            from .navigation import DEFAULT_HIDDEN, SIDEBAR
            layout = profile.sidebar_preferences.copy()
            for key, *_ in SIDEBAR:
                if key not in layout:
                    visible = key in HOUSEHOLD_CORE if mode == "household" else key not in DEFAULT_HIDDEN
                    if key == "households" and mode == "personal":
                        visible = False
                    layout[key] = {"visible": visible}
            profile.sidebar_preferences = layout
            profile.save(update_fields=["sidebar_preferences"])
        messages.success(request, "Your workspace is ready.")
        target = request.POST.get("confirm")
        if mode == "household" or (mode == "both" and target == "household"):
            return redirect(reverse("household_list") + "#new-household")
        if target == "meal":
            return redirect("module_add", module="meals")
        return redirect("dashboard")
    return render(request, "core/workspace_setup.html", {"modes": MODES, "mode": mode})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def account_access(request):
    active = Session.objects.filter(expire_date__gt=timezone.now())
    key = request.session.session_key
    record_session(None, request, request.user)
    owned = AccountSession.objects.filter(user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "others":
            targets = owned.exclude(key=key)
        elif request.POST.get("action") == "revoke":
            supplied = request.POST.get("session", "")
            entry = get_object_or_404(owned.exclude(key=key), pk=supplied if supplied.isascii() and supplied.isdecimal() and len(supplied) <= 18 else None)
            targets = owned.filter(pk=entry.pk)
        else:
            raise Http404
        Session.objects.filter(session_key__in=targets.values("key")).delete()
        targets.delete()
        messages.success(request, "Selected sessions signed out.")
        return redirect("account_access")
    owned.exclude(key__in=active.values("session_key")).delete()
    homes = Household.objects.filter(owner=request.user)
    now = timezone.now()
    return render(request, "core/account_access.html", {
        "sessions": owned.order_by("-started_at"), "current_key": key,
        "tools": InventoryAccessToken.objects.filter(user=request.user, revoked_at__isnull=True).count(),
        "displays": SharedDisplay.objects.filter(user=request.user, household__isnull=True, revoked_at__isnull=True).count(),
        "feeds": CalendarFeed.objects.filter(user=request.user, revoked_at__isnull=True).count(),
        "guest_count": HandbookGuestLink.objects.filter(household__in=homes, revoked_at__isnull=True, expires_at__gt=now).count(),
        "owned_homes": homes,
    })
