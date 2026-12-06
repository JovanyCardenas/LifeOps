from collections import Counter
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .addon_models import AwayCoverage, AwayPeriod
from .household_access import household_for, members_for
from .household_models import HouseholdTask
from .household_recurrence import advance, recurring_default_assignee
from .household_views import page_context


class AwayForm(forms.ModelForm):
    class Meta:
        model = AwayPeriod
        fields = ["starts_on", "ends_on", "note"]
        widgets = {field: forms.DateInput(attrs={"type": "date"}) for field in ("starts_on", "ends_on")}

    def __init__(self, *args, household, member, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household
        self.member = member

    def clean(self):
        data = super().clean()
        start, end = data.get("starts_on"), data.get("ends_on")
        if start and end:
            if start.year < 1900 or end.year > 9998 or not 0 <= (end - start).days <= 366 or end < timezone.localdate():
                self.add_error("ends_on", "Choose a current or future range of up to one year.")
            elif self.household.away_periods.filter(member=self.member, starts_on__lte=end, ends_on__gte=start).exclude(pk=self.instance.pk).exists():
                self.add_error("starts_on", "This overlaps one of your away periods.")
        return data


def coverage_candidates(household, member, first, last):
    chores = HouseholdTask.objects.filter(household=household)
    actual = [(chore, chore.due_on, False) for chore in chores.filter(
        assignee=member, completed_at__isnull=True, due_on__range=(first, last),
    )]
    projected = []
    member_ids = list(members_for(household).filter(is_active=True).values_list("pk", flat=True))
    for rule in chores.filter(generated=False, due_on__lt=last).exclude(repeat_frequency__in=("", "none")):
        anchor = rule.due_on
        cursor = max(anchor, rule.recurrence_cursor or anchor)
        limit = min(last, rule.repeat_until or last)
        roster = list(rule.rotation.all().values_list("member_id", flat=True))
        roster = [pk for pk in roster if pk in member_ids]
        if (roster and member.pk not in roster) or (not roster and recurring_default_assignee(rule) != member.pk):
            continue
        index = rule.rotation_cursor
        interval = {"daily": 1, "weekly": 7, "biweekly": 14}.get(rule.repeat_frequency)
        if interval and cursor < first:
            cycles = max(0, ((first - cursor).days - 1) // interval)
            cursor += timedelta(days=interval * cycles)
            index += cycles
        while cursor < limit:
            cursor = advance(cursor, anchor, rule.repeat_frequency)
            index += 1
            if cursor > limit:
                break
            if cursor >= first and (not roster or roster[index % len(roster)] == member.pk):
                projected.append((rule, cursor, True))
    return sorted(actual + projected, key=lambda row: (row[1], row[0].pk))


def suggestions(household, period):
    start = max(period.starts_on, timezone.localdate())
    if start > period.ends_on:
        return []
    rows = coverage_candidates(household, period.member, start, period.ends_on)
    existing = {(row.chore_id, row.due_on, row.planned): row for row in AwayCoverage.objects.filter(
        household=household, due_on__range=(start, period.ends_on), status__in=("pending", "accepted"),
    )}
    members = list(members_for(household).filter(is_active=True).exclude(pk=period.member_id))
    requests = Counter(AwayCoverage.objects.filter(household=household, due_on__range=(start, period.ends_on),
                                                    status__in=("pending", "accepted")).values_list("recipient_id", flat=True))
    assigned = Counter(HouseholdTask.objects.filter(household=household, due_on__range=(start, period.ends_on),
                                                    completed_at__isnull=True).values_list("assignee_id", flat=True))
    absences = list(household.away_periods.filter(ends_on__gte=start, starts_on__lte=period.ends_on))
    return [{
        "chore": chore, "due": due, "planned": planned, "existing": existing.get((chore.pk, due, planned)),
        "people": sorted((person for person in members if not any(
            away.member_id == person.pk and away.starts_on <= due <= away.ends_on for away in absences
        )), key=lambda person: (assigned[person.pk] + requests[person.pk], person.username.casefold())),
    } for chore, due, planned in rows]


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def away_page(request, pk):
    household = household_for(request.user, pk, lock=request.method == "POST")
    periods = household.away_periods.select_related("member")
    owner = household.owner_id == request.user.pk
    action = request.POST.get("action")
    mine = periods.filter(member=request.user)
    instance = None
    raw = request.POST.get("period") if request.method == "POST" else request.GET.get("edit")
    if raw and action in {None, "save", "remove"}:
        instance = get_object_or_404(mine, pk=raw if raw.isascii() and raw.isdecimal() and len(raw) <= 18 else None)
    form = AwayForm(request.POST if action == "save" else None, household=household, member=request.user, instance=instance)
    if action == "save" and form.is_valid():
        entry = form.save(commit=False)
        entry.household, entry.member = household, request.user
        entry.save()
        messages.success(request, "Away dates saved.")
        return redirect("household_away", pk=pk)
    if action == "remove" and instance:
        instance.delete()
        messages.success(request, "Away period removed. Existing coverage requests can be managed below.")
        return redirect("household_away", pk=pk)
    if action == "request":
        for period in (periods if owner else mine).filter(ends_on__gte=timezone.localdate()):
            if request.POST.get("period") != str(period.pk):
                continue
            for row in suggestions(household, period):
                if (request.POST.get("chore") != str(row["chore"].pk) or request.POST.get("due") != row["due"].isoformat()
                        or request.POST.get("planned") != str(int(row["planned"])) or row["existing"]):
                    continue
                recipient = next((person for person in row["people"] if str(person.pk) == request.POST.get("recipient")), None)
                if recipient:
                    AwayCoverage.objects.create(household=household, chore=row["chore"], due_on=row["due"],
                                                planned=row["planned"], requester=request.user,
                                                original_assignee=period.member, recipient=recipient)
                    messages.success(request, f"Coverage requested from {recipient.username}.")
                    return redirect("household_away", pk=pk)
        return HttpResponseBadRequest("That coverage option changed. Reload the away plan.")
    if action in {"accept", "decline", "cancel"}:
        raw = request.POST.get("coverage", "")
        coverage = get_object_or_404(AwayCoverage.objects.select_related("chore", "generated_chore"), household=household,
                                     pk=raw if raw.isascii() and raw.isdecimal() and len(raw) <= 18 else None)
        if action == "cancel":
            if coverage.status == "pending" and request.user.pk in {coverage.requester_id, household.owner_id}:
                coverage.status = "cancelled"
            elif coverage.status == "accepted" and request.user.pk in {
                coverage.requester_id, coverage.original_assignee_id, coverage.recipient_id, household.owner_id,
            }:
                target = coverage.generated_chore if coverage.planned else coverage.chore
                if target:
                    available = members_for(household).filter(pk=coverage.original_assignee_id, is_active=True).exists()
                    if not available or target.completed_at or target.assignee_id != coverage.recipient_id:
                        messages.error(request, "The chore or membership changed. Its current assignment was kept.")
                        return redirect("household_away", pk=pk)
                    target.assignee_id = coverage.original_assignee_id
                    target.save(update_fields=["assignee", "updated_at"])
                coverage.status = "cancelled"
            else:
                raise Http404
        elif coverage.status != "pending" or coverage.recipient_id != request.user.pk:
            raise Http404
        elif action == "decline":
            coverage.status = "declined"
        else:
            target = coverage.generated_chore if coverage.planned else coverage.chore
            if (target and (target.completed_at or target.due_on != coverage.due_on or
                            target.assignee_id != coverage.original_assignee_id)):
                coverage.status = "expired"
            elif not target and (coverage.chore, coverage.due_on, True) not in coverage_candidates(
                household, coverage.original_assignee, coverage.due_on, coverage.due_on,
            ):
                coverage.status = "expired"
            elif household.away_periods.filter(member=request.user, starts_on__lte=coverage.due_on,
                                               ends_on__gte=coverage.due_on).exists():
                messages.error(request, "Your away dates overlap this chore.")
                return redirect("household_away", pk=pk)
            else:
                coverage.status = "accepted"
                if target:
                    target.assignee = request.user
                    target.save(update_fields=["assignee", "updated_at"])
        coverage.save(update_fields=["status"])
        messages.success(request, f"Coverage {coverage.get_status_display().lower()}.")
        return redirect("household_away", pk=pk)
    visible = periods.filter(ends_on__gte=timezone.localdate())[:50]
    return render(request, "core/household_away.html", {
        **page_context(request, household, "away"), "form": form, "editing": instance,
        "periods": [{"period": period, "chores": suggestions(household, period)[:40]
                     if owner or period.member_id == request.user.pk else []} for period in visible],
        "requests": AwayCoverage.objects.filter(household=household).select_related("requester", "recipient", "chore")
                    .order_by("-created_at", "-pk")[:60],
    })
