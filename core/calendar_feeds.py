from datetime import timedelta
import secrets

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .data_transfer import calendar_response
from .display_views import token_for_nonce
from .household_access import credential_digest
from .household_models import Household, HouseholdEvent
from .household_records import household_events
from .models import ScheduleEvent
from .schedule_occurrences import schedule_occurrences
from .share_access import may_issue_credentials
from .workflow_models import CalendarFeed


class FeedForm(forms.Form):
    name = forms.CharField(max_length=80)
    household = forms.ModelChoiceField(queryset=None, required=False, empty_label="Personal calendar")
    category = forms.CharField(required=False, max_length=20,
                              help_text="Optional category key. Personal: school, work, personal. Household: general, laundry, maintenance.")
    include_location = forms.BooleanField(required=False)

    def __init__(self, request, *args, **kwargs):
        super().__init__(*args, **kwargs)
        owned = Household.objects.filter(owner=request.user)
        if "households" in getattr(getattr(request, "site_control", None), "disabled_features", []):
            owned = owned.none()
        self.fields["household"].queryset = owned

    def clean(self):
        data = super().clean()
        keys = dict(HouseholdEvent.CATEGORIES if data.get("household") else ScheduleEvent.CATEGORIES)
        if data.get("category") and data["category"] not in keys:
            self.add_error("category", "Choose a valid category key for that calendar.")
        return data


def feed_token(nonce, secret):
    return token_for_nonce("calendar:" + nonce, secret)


def new_credential():
    nonce = secrets.token_hex(32)
    return nonce, credential_digest(feed_token(nonce, settings.SECRET_KEY))


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def calendar_feeds(request):
    if not may_issue_credentials(request.user):
        return render(request, "core/credentials_unavailable.html", {"feature": "Calendar subscriptions"})
    feeds = CalendarFeed.objects.filter(user=request.user).filter(
        Q(household__isnull=True) | Q(household__owner=request.user),
    ).select_related("household")
    if "households" in getattr(getattr(request, "site_control", None), "disabled_features", []):
        feeds = feeds.filter(household__isnull=True)
    action = request.POST.get("action")
    form = FeedForm(request, request.POST if action == "create" else None)
    if request.method == "POST":
        if action == "create":
            if form.is_valid():
                nonce, digest = new_credential()
                feed = CalendarFeed.objects.create(user=request.user, nonce=nonce, digest=digest, **form.cleaned_data)
                return redirect(reverse("calendar_feeds") + f"?show={feed.pk}")
        elif action in {"rotate", "revoke"}:
            feed = get_object_or_404(feeds, pk=request.POST.get("feed") if request.POST.get("feed", "").isdigit() else 0,
                                     revoked_at__isnull=True)
            active = feeds.filter(pk=feed.pk, revoked_at__isnull=True)
            if action == "revoke":
                active.update(revoked_at=timezone.now())
                return redirect("calendar_feeds")
            nonce, digest = new_credential()
            if not active.update(nonce=nonce, digest=digest):
                raise Http404
            return redirect(reverse("calendar_feeds") + f"?show={feed.pk}")
    share_url = None
    wanted = request.GET.get("show", "")
    if wanted.isascii() and wanted.isdecimal() and len(wanted) <= 18:
        selected = get_object_or_404(feeds, pk=wanted, revoked_at__isnull=True)
        for secret in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS):
            raw = feed_token(selected.nonce, secret)
            if credential_digest(raw) == selected.digest:
                share_url = request.build_absolute_uri(reverse("calendar_feed", args=[raw]))
                break
    return render(request, "core/calendar_feeds.html", {
        "feeds": feeds.order_by("-created_at", "-pk"), "form": form, "share_url": share_url,
    })


@never_cache
@require_safe
def calendar_feed(request, token):
    feed = get_object_or_404(
        CalendarFeed.objects.select_related("user", "household"), digest=credential_digest(token),
        revoked_at__isnull=True, user__is_active=True,
    )
    today = timezone.localdate()
    start, end = today - timedelta(days=90), today + timedelta(days=365)
    if not may_issue_credentials(feed.user):
        raise Http404
    if feed.household:
        disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
        if feed.household.owner_id != feed.user_id or "households" in disabled:
            raise Http404
        events = household_events(feed.household, start, end, feed.category)
    else:
        events = schedule_occurrences(feed.user, start, end, feed.category)
    response = calendar_response(events, f"subscription-{feed.pk}", feed.name,
                                 include_location=feed.include_location, attachment=False)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response
