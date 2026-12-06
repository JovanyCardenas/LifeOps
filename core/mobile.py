import json
from urllib.parse import urlsplit

from django.conf import settings
from django.templatetags.static import static
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .workflow_models import PushDevice


@require_safe
def manifest(request):
    today = reverse("today_page")
    return JsonResponse({
        "id": reverse("landing"), "name": "LifeOps", "short_name": "LifeOps",
        "description": "Personal planning, household coordination, and day-to-day essentials.",
        "start_url": today, "scope": reverse("landing"), "display": "standalone",
        "background_color": "#111b2e", "theme_color": "#111b2e",
        "icons": [
            {"src": static("core/img/lifeops-mark-v2-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("core/img/lifeops-mark-v2-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("core/img/lifeops-mark-v2-maskable.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [{"name": "Quick capture", "url": today + "#quick-capture"},
                      {"name": "Shopping", "url": reverse("personal_shopping")},
                      {"name": "Capture a receipt", "url": today + "?capture=receipt#quick-capture"}],
        "share_target": {"action": reverse("mobile_share"), "method": "GET",
                         "params": {"title": "title", "text": "text", "url": "url"}},
    }, content_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@require_safe
def service_worker(request):
    response = render(request, "core/lifeops_worker.js", content_type="application/javascript")
    response.headers["Cache-Control"] = "no-cache"
    return response


@require_safe
def offline_page(request):
    return render(request, "core/lifeops_offline.html")


@login_required
@never_cache
@require_safe
def mobile_share(request):
    from urllib.parse import urlencode
    value = (request.GET.get("url") or request.GET.get("text") or "")[:500]
    target = {"capture": "recipe", "url": value, "title": request.GET.get("title", "")[:160]}
    return redirect(reverse("today_page") + "?" + urlencode(target) + "#quick-capture")


def push_endpoint_allowed(value):
    try:
        url = urlsplit(value)
        return (
            url.scheme == "https" and url.port in {None, 443} and not url.username and not url.password
            and not url.fragment and not url.query and bool(url.path)
            and (url.hostname in {"fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com",
                                  "notify.windows.com"} or (url.hostname or "").endswith(".notify.windows.com"))
        )
    except ValueError:
        return False


@login_required
@never_cache
@require_POST
def push_device(request):
    if not settings.LIFEOPS_VAPID_PUBLIC_KEY or len(request.body) > 8192:
        return JsonResponse({"error": "Browser push is unavailable."}, status=400)
    try:
        data = json.loads(request.body)
        endpoint = data["endpoint"]
        if not isinstance(endpoint, str) or len(endpoint) > 500 or not push_endpoint_allowed(endpoint):
            raise ValueError
        if data.get("remove") is True:
            PushDevice.objects.filter(user=request.user, endpoint=endpoint).delete()
        else:
            keys = {key: data["keys"][key] for key in ("auth", "p256dh")}
            if any(not isinstance(value, str) or not 16 <= len(value) <= 160 or
                   not all(c.isascii() and (c.isalnum() or c in "-_=") for c in value) for value in keys.values()):
                raise ValueError
            devices = PushDevice.objects.filter(user=request.user)
            if devices.count() >= 12 and not devices.filter(endpoint=endpoint).exists():
                return JsonResponse({"error": "Device limit reached."}, status=400)
            PushDevice.objects.update_or_create(user=request.user, endpoint=endpoint, defaults={"keys": keys})
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "Invalid browser subscription."}, status=400)
    return JsonResponse({"saved": True})
