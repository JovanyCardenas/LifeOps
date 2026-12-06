from datetime import timedelta
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .addon_models import AwayCoverage, PersonalRenewal
from .household_access import households_for
from .household_models import HouseholdTask
from .models import JobApplication, MaintenancePlan, RecurringExpense, Requirement
from .workflow_models import ChoreHandoff, ReminderPreferences, ReminderReceipt, ReminderSnooze


CATEGORIES = {
    "requirements": "Requirements",
    "chores": "Assigned household chores",
    "handoffs": "Chore handoff requests",
    "bills": "Upcoming recurring bills",
    "career": "Application deadlines and follow-ups",
    "maintenance": "Inventory maintenance",
    "renewals": "Personal renewals and cancellation deadlines",
}


def visible_households(request):
    disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
    household = households_for(request.user)
    return household.none() if "households" in disabled else household


def reminder_entries(request, *, include_muted=False, include_snoozed=False, external=False):
    user = request.user
    config = ReminderPreferences.objects.filter(user=user).first()
    selected = config.categories if config else CATEGORIES
    if config and not config.in_app and not external:
        return []
    today = timezone.localdate()
    end = today + timedelta(days=config.lead_days if config else 2)
    if config and config.muted_until and config.muted_until >= today and not include_muted:
        return []
    entries = []

    def add(kind, record, title, due, url, subtitle):
        audience = {"requirement": "requirements", "chore": "chores", "handoff": "handoffs", "bill": "bills",
                    "followup": "career", "deadline": "career", "service": "maintenance", "coverage": "handoffs", "renewal": "renewals", "cancel_by": "renewals"}[kind]
        entries.append({"key": f"{kind}:{record}:{due.isoformat()}", "title": title, "due": due,
                        "url": url, "subtitle": subtitle, "overdue": due < today and kind not in {"handoff", "coverage"},
                        "date_label": "Requested" if kind == "handoff" else "Coverage date" if kind == "coverage" else "Due",
                        "category": CATEGORIES[audience],
                        "digest": bool(config and audience in config.digest_categories and kind not in {"handoff", "coverage"})})

    if "requirements" in selected:
        tasks = Requirement.objects.filter(user=user, completed=False, due_at__date__lte=end).order_by("due_at", "pk")[:50]
        for task in tasks:
            add("requirement", task.pk, task.title, timezone.localtime(task.due_at).date(),
                reverse("module_edit", args=["requirements", task.pk]), "Requirement")
    households = visible_households(request)
    if "chores" in selected:
        chores = HouseholdTask.objects.filter(
            household__in=households, assignee=user, completed_at__isnull=True, due_on__lte=end,
        ).select_related("household").order_by("due_on", "pk")[:50]
        for task in chores:
            add("chore", task.pk, task.title, task.due_on,
                reverse("household_chore_workflow", args=[task.household_id, task.pk]), task.household.name)
    if "handoffs" in selected:
        handoffs = ChoreHandoff.objects.filter(
            task__household__in=households, recipient=user, status="pending", task__completed_at__isnull=True,
        ).select_related("task", "task__household").order_by("-created_at", "-pk")[:50]
        for handoff in handoffs:
            add("handoff", handoff.pk, handoff.task.title, timezone.localtime(handoff.created_at).date(),
                reverse("household_chore_workflow", args=[handoff.task.household_id, handoff.task_id]), "Handoff request")
        coverage = AwayCoverage.objects.filter(household__in=households, recipient=user, status="pending",
                                               due_on__gte=today).select_related("chore")[:50]
        for request_row in coverage:
            add("coverage", request_row.pk, request_row.chore.title, request_row.due_on,
                reverse("household_away", args=[request_row.household_id]), "Away coverage requested")
    if "bills" in selected:
        bills = RecurringExpense.objects.filter(category__user=user, active=True, next_due__lte=end)[:50]
        for bill in bills:
            add("bill", bill.pk, bill.name, bill.next_due,
                reverse("recurring_expense_edit", args=[bill.pk]), f"Recurring expense · {bill.amount} USD")
    disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
    if "career" in selected and "career" not in disabled:
        applications = JobApplication.objects.filter(
            Q(follow_up_on__lte=end) | Q(status="saved", deadline__lte=end), user=user,
        ).exclude(status__in=JobApplication.CLOSED_STATUSES)[:50]
        for item in applications:
            if item.follow_up_on and item.follow_up_on <= end:
                add("followup", item.pk, item.role, item.follow_up_on,
                    reverse("career_detail", args=[item.pk]), f"Follow up · {item.company}")
            if item.status == "saved" and item.deadline and item.deadline <= end:
                add("deadline", item.pk, item.role, item.deadline,
                    reverse("career_detail", args=[item.pk]), f"Apply · {item.company}")
    if "maintenance" in selected:
        plans = MaintenancePlan.objects.filter(
            Q(personal_item__user=user, personal_item__archived=False) | Q(shared_item__household__in=households),
            due_on__lte=end,
        ).select_related("personal_item", "shared_item").order_by("due_on", "pk")[:50]
        for plan in plans:
            url = (reverse("inventory_care", args=[plan.personal_item_id]) if plan.personal_item_id else
                   reverse("household_item_care", args=[plan.shared_item.household_id, plan.shared_item_id]))
            add("service", plan.pk, plan.title, plan.due_on, url, "Maintenance")
    if "renewals" in selected:
        renewals = PersonalRenewal.objects.filter(user=user, closed_at__isnull=True).filter(
            Q(due_on__lte=today + timedelta(days=365)) | Q(cancel_by__lte=today + timedelta(days=365))
        ).order_by("due_on", "pk")
        for renewal in renewals:
            lead = today + timedelta(days=renewal.lead_days)
            url = reverse("renewal_detail", args=[renewal.pk])
            if renewal.due_on <= lead:
                add("renewal", renewal.pk, renewal.title, renewal.due_on, url, renewal.get_kind_display())
            if renewal.cancel_by and renewal.cancel_by <= lead:
                add("cancel_by", renewal.pk, renewal.title, renewal.cancel_by, url, "Cancellation deadline")
    snoozed = dict(ReminderSnooze.objects.filter(user=user, until__gt=timezone.now()).values_list("key", "until"))
    if not include_snoozed:
        entries = [entry for entry in entries if entry["key"] not in snoozed]
    for entry in entries:
        entry["snoozed_until"] = snoozed.get(entry["key"])
    read = set(ReminderReceipt.objects.filter(user=user, key__in=[row["key"] for row in entries]).values_list("key", flat=True))
    for entry in entries:
        entry["read"] = entry["key"] in read
    return sorted(entries, key=lambda item: (item["read"], item["due"], item["title"].casefold()))


class PreferencesForm(forms.Form):
    categories = forms.MultipleChoiceField(choices=list(CATEGORIES.items()), widget=forms.CheckboxSelectMultiple,
                                            required=False)
    digest_categories = forms.MultipleChoiceField(label="Group into daily digest", choices=list(CATEGORIES.items()),
                                                widget=forms.CheckboxSelectMultiple, required=False)
    lead_days = forms.IntegerField(label="Days in advance", min_value=0, max_value=14)
    muted_until = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    in_app = forms.BooleanField(label="Show in-app reminders", required=False, initial=True)
    email_delivery = forms.BooleanField(label="Send email reminders", required=False)
    push_delivery = forms.BooleanField(label="Send browser push reminders", required=False)
    quiet_start = forms.TimeField(label="Quiet hours start", required=False, widget=forms.TimeInput(attrs={"type": "time"}))
    quiet_end = forms.TimeField(label="Quiet hours end", required=False, widget=forms.TimeInput(attrs={"type": "time"}))
    digest_at = forms.TimeField(label="Daily digest time", required=False, widget=forms.TimeInput(attrs={"type": "time"}))

    def clean(self):
        from datetime import time
        data = super().clean()
        if bool(data.get("quiet_start")) != bool(data.get("quiet_end")):
            self.add_error("quiet_end", "Choose both quiet hour times.")
        if self.data.get("delivery_fields") != "1":
            for key in ("in_app", "email_delivery", "push_delivery", "quiet_start", "quiet_end", "digest_at"):
                data[key] = self.initial.get(key)
        data["digest_at"] = data.get("digest_at") or time(8)
        return data


@login_required
@require_http_methods(["GET", "POST"])
def reminder_inbox(request):
    filters = {"unread": "Unread", "all": "All reminders", "read": "Read", "snoozed": "Snoozed"}
    view = request.GET.get("view", "unread")
    entries = reminder_entries(request, include_snoozed=True)
    if view not in filters:
        view = "unread"
    destination = reverse("reminder_inbox")
    if view != "unread":
        destination += "?" + urlencode({"view": view})

    config = ReminderPreferences.objects.filter(user=request.user).first()
    action = request.POST.get("action")
    form = PreferencesForm(
        request.POST if action == "preferences" else None,
        initial={"categories": config.categories if config else list(CATEGORIES), "lead_days": config.lead_days if config else 2,
                 "digest_categories": config.digest_categories if config else [],
                 "muted_until": config.muted_until if config else None,
                 "in_app": config.in_app if config else True, "email_delivery": config.email_delivery if config else False,
                 "push_delivery": config.push_delivery if config else False,
                 "quiet_start": config.quiet_start if config else None, "quiet_end": config.quiet_end if config else None,
                 "digest_at": config.digest_at if config else "08:00"},
    )
    if request.method == "POST":
        if action == "preferences":
            if form.is_valid():
                ReminderPreferences.objects.update_or_create(user=request.user, defaults=form.cleaned_data)
                messages.success(request, "Reminder preferences saved.")
                return redirect(destination)
        elif action in {"snooze_hour", "snooze_day", "unsnooze"}:
            key = request.POST.get("key")
            if key not in {row["key"] for row in entries}:
                return HttpResponseBadRequest("Choose one of your reminders.")
            if action == "unsnooze":
                ReminderSnooze.objects.filter(user=request.user, key=key).delete()
            else:
                duration = timedelta(hours=1 if action == "snooze_hour" else 24)
                ReminderSnooze.objects.update_or_create(user=request.user, key=key, defaults={"until": timezone.now() + duration})
            return redirect(destination)
        elif action in {"read", "read_all", "unread"}:
            status = {row["key"]: row["read"] for row in entries if not row["snoozed_until"]}
            key = request.POST.get("key")
            if action == "unread":
                if status.get(key) is True:
                    ReminderReceipt.objects.filter(user=request.user, key=key).delete()
            else:
                keys = [item for item, read in status.items() if not read] if action == "read_all" else (
                    [key] if status.get(key) is False else []
                )
                ReminderReceipt.objects.bulk_create(
                    [ReminderReceipt(user=request.user, key=item) for item in keys], ignore_conflicts=True,
                )
            return redirect(destination)
        else:
            return HttpResponseBadRequest("Choose a reminder action.")
    snoozed = [row for row in entries if row["snoozed_until"]]
    active = [row for row in entries if not row["snoozed_until"]]
    unread = sum(not row["read"] for row in active)
    groups = {"unread": [row for row in active if not row["read"]],
              "read": [row for row in active if row["read"]],
              "snoozed": snoozed, "all": active}
    visible = groups[view]
    return render(request, "core/reminder_inbox.html", {
        "entries": [row for row in visible if not row["digest"]],
        "digest": [row for row in visible if row["digest"]],
        "form": form, "muted_until": config.muted_until if config and config.muted_until and config.muted_until >= timezone.localdate() else None,
        "unread": unread, "view": view,
        "push_key": settings.LIFEOPS_VAPID_PUBLIC_KEY,
        "email_available": settings.LIFEOPS_EMAIL_DELIVERY_ENABLED,
        "filters": [{"key": key, "label": label, "count": len(groups[key])}
                    for key, label in filters.items()],
    })
