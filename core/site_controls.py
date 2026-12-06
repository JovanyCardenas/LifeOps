from hashlib import sha256
from time import time

from django.contrib.auth import get_user_model
from django.http import HttpResponse, HttpResponseNotFound
from django.middleware.csrf import rotate_token
from django.shortcuts import render
from django.utils.cache import add_never_cache_headers

from .site_models import SiteAdminLog, SiteControl


FEATURES = {
    "households": "Households",
    "recipes": "Recipes",
    "displays": "Shared displays",
    "tokens": "Connected tools and APIs",
    "career": "Career",
}


PREVIEW_EDIT_SECONDS = 15 * 60


def preview_can_edit(request, target_id):
    expires_at = request.session.get("site_view_edit_until", 0)
    return request.session.get("site_view_as") == target_id and expires_at > time()


def preview_restricted(path, *, writing):
    if path.startswith(("/admin/", "/accounts/", "/settings/data/", "/display/", "/api/",
                        "/demo/", "/settings/calendar-feeds/", "/calendar/feed/", "/profile/password/", "/notifications/device/", "/settings/access/")):
        return True
    if feature_for(path) in {"tokens", "displays"}:
        return True
    parts = path.strip("/").split("/")
    if parts[0] == "households":
        if "join" in parts or "invite" in parts or "invites" in parts or "guest-links" in parts or path.endswith("/calendar.ics"):
            return True
        if writing and ("members" in parts or "leave" in parts or len(parts) == 1):
            return True
    return writing and parts[0] in {"profile", "signup"}


def feature_for(path):
    pieces = path.strip("/").split("/")
    head = pieces[0]
    if pieces[:2] == ["handbook", "guest"]:
        return "households"
    if head == "display" or pieces[:2] == ["settings", "displays"] or (
        head == "households" and len(pieces) > 2 and pieces[2] == "displays"
    ):
        return "displays"
    if head == "api" or pieces[:2] == ["profile", "inventory-access"] or (
        head == "households" and len(pieces) > 2 and pieces[2] == "tokens"
    ):
        return "tokens"
    return head if head in FEATURES else None


def site_context(request):
    settings = getattr(request, "site_control", None)
    return {
        "site_controls": settings, "disabled_features": getattr(settings, "disabled_features", []),
        "viewing_as": getattr(request, "site_actor", None),
        "preview_editing": getattr(request, "site_preview_editing", False),
        "login_announcement": getattr(request, "login_announcement", ""),
    }


class SiteControlMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        config = SiteControl.objects.filter(pk=1).first()
        request.site_control = config
        account = request.user
        admin = account.is_active and account.is_staff
        target = request.session.get("site_view_as")
        writing = request.method not in {"GET", "HEAD", "OPTIONS"}
        if target:
            member = None
            if account.is_active and account.is_superuser and account.is_staff:
                member = get_user_model().objects.filter(pk=target, is_active=True, is_staff=False, is_superuser=False).first()
            if member is None:
                request.session.pop("site_view_as", None)
                request.session.pop("site_view_edit_until", None)
                rotate_token(request)
                if writing:
                    return HttpResponse("The user preview has ended. Reload before continuing.", status=403)
            elif not path.startswith("/settings/admin/"):
                editing = preview_can_edit(request, member.pk)
                if preview_restricted(path, writing=writing):
                    return HttpResponse("Exit user preview to use account, access, or sharing controls.", status=403)
                if writing and not editing:
                    return HttpResponse("Enable edit mode before making changes in user preview.", status=403)
                request.site_actor = account
                request.site_preview_editing = editing
                request.user = member
        if config:
            if config.maintenance and not admin and not (
                path in {"/accounts/login/", "/accounts/logout/", "/lifeops.webmanifest",
                         "/lifeops-service-worker.js", "/lifeops-offline/"}
                or path.startswith(("/admin/", "/static/"))
            ):
                response = render(request, "core/site_maintenance.html", {"maintenance": config}, status=503)
                response.headers["Retry-After"] = "300"
                add_never_cache_headers(response)
                return response
            feature = feature_for(path)
            if feature and (feature in config.disabled_features or
                            (path.startswith(("/households/", "/api/households/")) and "households" in config.disabled_features)
                            or (path.startswith("/api/recipes/") and "recipes" in config.disabled_features)):
                return HttpResponseNotFound("This LifeOps feature is currently unavailable.")
            if request.method == "GET" and request.user.is_authenticated and config.login_notice and not target:
                marker = sha256(config.login_notice.encode()).hexdigest()
                if request.session.get("site_notice_seen") != marker and not path.startswith(("/api/", "/admin/", "/display/", "/settings/admin/", "/handbook/guest/")):
                    request.login_announcement = config.login_notice
        response = self.get_response(request)
        if getattr(request, "login_announcement", "") and response.status_code == 200 and response.headers.get(
            "Content-Type", ""
        ).startswith("text/html") and not response.headers.get("Content-Disposition"):
            request.session["site_notice_seen"] = marker
            add_never_cache_headers(response)
        if getattr(request, "site_actor", None):
            add_never_cache_headers(response)
            if writing and request.resolver_match and 200 <= response.status_code < 400:
                route = request.resolver_match.view_name
                SiteAdminLog.objects.create(
                    actor=request.site_actor,
                    action="User preview edit request",
                    details=f"Account #{request.user.pk} · {request.method} {route}"[:200],
                )
        return response
