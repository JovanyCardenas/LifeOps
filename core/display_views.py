from base64 import urlsafe_b64encode
from datetime import timedelta
import hashlib
import re
import secrets
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseBadRequest
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .display_weather import current_weather
from .household_access import household_for, households_for, members_for
from .household_models import HouseholdEvent, HouseholdItem, HouseholdNote, HouseholdTask
from .household_records import household_events
from .models import MealPlan, ScheduleEvent, SharedDisplay
from .schedule_calendar import calendar_context
from .schedule_occurrences import schedule_occurrences
from .share_access import may_issue_credentials


class DisplayForm(forms.ModelForm):
    category = forms.ChoiceField(required=False, choices=[("", "All categories"), *ScheduleEvent.CATEGORIES])
    latitude = forms.DecimalField(min_value=-90, max_value=90, max_digits=5, decimal_places=2, required=False)
    longitude = forms.DecimalField(min_value=-180, max_value=180, max_digits=5, decimal_places=2, required=False)

    class Meta:
        model = SharedDisplay
        fields = [
            "name", "mode", "calendar_view", "category", "time_zone", "expires_on",
            "show_calendar", "show_clock", "show_meals", "show_alerts", "announcement",
            "show_weather", "weather_place", "latitude", "longitude",
            "show_household_chores", "show_household_notes", "show_household_stock",
        ]
        widgets = {"expires_on": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}
        labels = {"show_meals": "Show today’s meal names", "show_alerts": "Show upcoming event alerts",
                  "show_clock": "Show clock", "show_calendar": "Show calendar", "show_weather": "Show weather"}

    def __init__(self, *args, household=None, **kwargs):
        super().__init__(*args, **kwargs)
        if household is not None:
            self.fields["category"].choices = [("", "All household categories"), *HouseholdEvent.CATEGORIES]
            self.fields.pop("show_meals")
        else:
            for field in ("show_household_chores", "show_household_notes", "show_household_stock"):
                self.fields.pop(field)

    def clean_time_zone(self):
        key = self.cleaned_data["time_zone"]
        try:
            ZoneInfo(key)
        except (ZoneInfoNotFoundError, ValueError):
            raise forms.ValidationError("Enter an IANA time zone such as America/Los_Angeles.") from None
        return key

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("show_weather") and any(cleaned.get(key) is None for key in ("latitude", "longitude")):
            raise forms.ValidationError("Enter latitude and longitude to show the local weather.")
        return cleaned


def token_digest(raw):
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def token_for_nonce(nonce, secret):
    digest = salted_hmac("lifeops.shared-display.v1", nonce, secret=secret, algorithm="sha256").digest()
    return urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def recover_token(display):
    if display.token_nonce:
        for secret in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS):
            raw = token_for_nonce(display.token_nonce, secret)
            if constant_time_compare(display.token_hash, token_digest(raw)):
                return raw
    return None


def set_token(display):
    display.token_nonce = secrets.token_hex(32)
    raw = token_for_nonce(display.token_nonce, settings.SECRET_KEY)
    display.token_hash = token_digest(raw)


def display_scope(request, household_pk):
    household = household_for(request.user, household_pk, owner=True) if household_pk else None
    return SharedDisplay.objects.filter(user=request.user, household=household), household


def display_url(household, name, *args):
    if household:
        return reverse(f"household_display_{name}", args=(household.pk, *args))
    return reverse(f"display_{name}", args=args)


def manage_page(request, displays, household, selected=None):
    raw = recover_token(selected) if selected else None
    url = request.build_absolute_uri(reverse("shared_display", args=[raw])) if raw else None
    entries = [
        {"display": display, "link": display_url(household, "link", display.pk),
         "edit": display_url(household, "edit", display.pk),
         "credential": display_url(household, "credential", display.pk)}
        for display in displays
    ]
    response = render(request, "core/display_manage.html", {
        "entries": entries, "share_url": url, "selected_display": selected,
        "household": household, "add_url": display_url(household, "add"),
    })
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@login_required
@never_cache
@require_safe
def display_manage(request, household_pk=None):
    displays, household = display_scope(request, household_pk)
    if not may_issue_credentials(request.user):
        return render(request, "core/credentials_unavailable.html", {"feature": "Shared displays"})
    return manage_page(request, displays, household)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def display_editor(request, pk=None, household_pk=None):
    if not may_issue_credentials(request.user):
        raise Http404
    displays, household = display_scope(request, household_pk)
    display = get_object_or_404(displays, pk=pk, revoked_at__isnull=True) if pk is not None else None
    form = DisplayForm(
        request.POST if request.method == "POST" else None, instance=display, household=household,
        initial={"time_zone": settings.TIME_ZONE} if display is None else None,
    )
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        if display is None:
            record.user = request.user
            record.household = household
            set_token(record)
            record.save()
            return redirect(display_url(household, "link", record.pk))
        # Editing presentation options must not replace a rotated credential.
        changes = {field: form.cleaned_data[field] for field in form.fields}
        changes["updated_at"] = timezone.now()
        if not displays.filter(pk=display.pk, revoked_at__isnull=True).update(**changes):
            raise Http404
        return redirect(display_url(household, "manage"))
    return render(request, "core/display_editor.html", {
        "form": form, "display": display, "household": household,
        "manage_url": display_url(household, "manage"),
    })


@login_required
@never_cache
@require_safe
def display_link(request, pk, household_pk=None):
    if not may_issue_credentials(request.user):
        raise Http404
    displays, household = display_scope(request, household_pk)
    display = get_object_or_404(displays, pk=pk, revoked_at__isnull=True)
    return manage_page(request, displays, household, display)


@login_required
@never_cache
@require_POST
def display_credential(request, pk, household_pk=None):
    if not may_issue_credentials(request.user):
        raise Http404
    displays, household = display_scope(request, household_pk)
    records = displays.filter(pk=pk, revoked_at__isnull=True)
    display = get_object_or_404(records)
    action = request.POST.get("action")
    if action == "revoke":
        records.update(revoked_at=timezone.now())
        return redirect(display_url(household, "manage"))
    if action == "rotate":
        set_token(display)
        if not records.update(token_hash=display.token_hash, token_nonce=display.token_nonce):
            raise Http404
        return redirect(display_url(household, "link", display.pk))
    return HttpResponseBadRequest("Choose rotate or revoke.")


@never_cache
@require_safe
def shared_display(request, token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise Http404
    display = get_object_or_404(
        SharedDisplay.objects.select_related("user", "household"), token_hash=token_digest(token),
        revoked_at__isnull=True, user__is_active=True,
    )
    if not may_issue_credentials(display.user):
        raise Http404
    with timezone.override(ZoneInfo(display.time_zone)):
        today = timezone.localdate()
        if display.expires_on and display.expires_on < today:
            raise Http404
        tablet = display.mode == "tablet"
        household = display.household
        if household:
            owner_controls = tablet and households_for(request.user).filter(pk=household.pk).exists()
            calendar_owner, occurrences, categories = household, household_events, HouseholdEvent.CATEGORIES
        else:
            owner_controls = tablet and request.user.pk == display.user_id
            calendar_owner, occurrences, categories = display.user, schedule_occurrences, ScheduleEvent.CATEGORIES
        context = {
            "display": display, "tablet": tablet, "owner_controls": owner_controls, "now": timezone.localtime(),
            "household": household,
        }
        if display.show_calendar:
            params = {"view": display.calendar_view, "category": display.category}
            if tablet:
                params["view"] = request.GET.get("view", display.calendar_view)
                params["start"] = request.GET.get("start", "")
            context.update(calendar_context(
                request, owner=calendar_owner, params=params, occurrences_for=occurrences, categories=categories,
            ))
        if display.show_meals and household is None:
            context["meals"] = list(MealPlan.objects.filter(
                user=display.user, meal_date=today,
            ).order_by("meal_type", "pk"))
        if display.show_alerts:
            now = timezone.now()
            cutoff = now + timedelta(minutes=30)
            context["alerts"] = [
                event for event in occurrences(
                    calendar_owner, today, timezone.localtime(cutoff).date(), display.category,
                ) if now <= event.starts_at <= cutoff
            ][:3]
        if household:
            if display.show_household_chores:
                context["display_chores"] = HouseholdTask.objects.filter(
                    Q(due_on__lte=today) | Q(due_on__isnull=True),
                    household=household, completed_at__isnull=True,
                ).select_related("assignee").order_by(F("due_on").asc(nulls_last=True), "pk")[:8]
                eligible = set(members_for(household).filter(is_active=True).values_list("pk", flat=True))
                rules = HouseholdTask.objects.filter(
                    household=household, rotation__isnull=False,
                ).exclude(repeat_frequency__in=("", "none")).distinct().order_by("title", "pk").prefetch_related(
                    "rotation__member"
                )[:5]
                rotation = []
                for rule in rules:
                    roster = [turn.member.username for turn in rule.rotation.all() if turn.member_id in eligible]
                    if roster:
                        rotation.append({"title": rule.title, "next": roster[(rule.rotation_cursor + 1) % len(roster)]})
                context["display_rotation"] = rotation
            if display.show_household_notes:
                context["display_notes"] = HouseholdNote.objects.filter(
                    household=household, pinned=True,
                ).order_by("-updated_at", "-pk")[:5]
            if display.show_household_stock:
                context["display_stock"] = HouseholdItem.objects.filter(
                    household=household, quantity__lte=F("reorder_at"),
                ).order_by("quantity", "name", "pk")[:8]
        if display.show_weather and display.latitude is not None and display.longitude is not None:
            context["weather"] = current_weather(display.latitude, display.longitude)
        response = render(request, "core/shared_display.html", context)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    return response
