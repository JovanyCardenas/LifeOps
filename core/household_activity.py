from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .household_access import household_for
from .household_models import HouseholdActivity, HouseholdTask
from .household_records import SECTIONS


ACTIVITY_SECTIONS = {"chores": "Chores", "schedule": "Schedule", "expenses": "Expenses",
                     "shopping": "Shopping", "inventory": "Inventory", "notes": "Notes"}
ACTIONS = {"add": "Added", "edit": "Updated", "delete": "Removed", "complete": "Completed",
           "reopen": "Reopened", "buy": "Bought", "restock": "Bought and restocked",
           "undo": "Undid", "split": "Updated split", "settle": "Recorded payment",
           "confirm": "Confirmed receipt", "handoff": "Accepted handoff"}


def log_household(household_id, actor, section, action, item, *, title=None, revision=None, record_id=None):
    return HouseholdActivity.objects.create(
        household_id=household_id, actor=actor, section=section, action=action,
        record_id=record_id if record_id is not None else item.pk,
        title=(title or str(item))[:180],
        revision=revision.isoformat() if revision else "",
    )


def can_undo(entry, user, household):
    return (
        not entry.undone_at and bool(entry.revision) and entry.action in {"complete", "buy", "restock"}
        and user.pk in {entry.actor_id, household.owner_id}
    )


def reverse_change(entry, user, household):
    if entry.section == "chores" and entry.action == "complete":
        task = get_object_or_404(HouseholdTask, household=household, pk=entry.record_id)
        if not task.completed_at or task.updated_at.isoformat() != entry.revision:
            raise ValidationError("This chore changed after completion.")
        task.completed_at = None
        task.save(update_fields=["completed_at", "updated_at"])
    elif entry.section == "shopping" and entry.action in {"buy", "restock"}:
        from .household_shopping import undo_purchase
        item = get_object_or_404(household.shopping_items, pk=entry.record_id)
        if not item.bought_at or item.bought_at.isoformat() != entry.revision:
            raise ValidationError("This purchase changed after it was recorded.")
        undo_purchase(item, user)
    else:
        raise Http404
    entry.undone_at = timezone.now()
    entry.save(update_fields=["undone_at"])
    log_household(household.pk, user, entry.section, "undo", entry, title=entry.title, record_id=entry.record_id)


def entry_link(household, entry, live):
    if entry.section == "shopping":
        return reverse("household_shopping", args=[household.pk]) + f"#shopping-item-{entry.record_id}"
    if entry.action in {"settle", "confirm"}:
        return reverse("household_balances", args=[household.pk]) + f"#settlement-{entry.record_id}"
    if entry.record_id in live.get(entry.section, ()):
        return reverse("household_record_edit", args=[household.pk, entry.section, entry.record_id])
    return reverse("household_section", args=[household.pk, entry.section])


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def activity_page(request, pk):
    household = household_for(request.user, pk, lock=request.method == "POST")
    records = household.activity.all()
    section = request.GET.get("section", "")
    if section in ACTIVITY_SECTIONS:
        records = records.filter(section=section)
    if request.method == "POST":
        raw = request.POST.get("entry", "")
        entry = get_object_or_404(records.select_for_update(), pk=raw if raw.isascii() and raw.isdecimal() and len(raw) <= 18 else None)
        if request.POST.get("action") != "undo" or not can_undo(entry, request.user, household):
            raise Http404
        try:
            with transaction.atomic():
                reverse_change(entry, request.user, household)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            messages.success(request, "Change undone.")
        return redirect("household_activity", pk=pk)
    page = Paginator(records.select_related("actor"), 25).get_page(request.GET.get("page"))
    rows = list(page)
    live = {}
    for key, spec in SECTIONS.items():
        ids = [row.record_id for row in rows if row.section == key and row.action not in {"settle", "confirm"}]
        if ids:
            live[key] = set(spec.form._meta.model.objects.filter(household=household, pk__in=ids).values_list("pk", flat=True))
    return render(request, "core/household_activity.html", {
        "household": household, "sections": ACTIVITY_SECTIONS, "section": section, "page": page,
        "rows": [{"entry": entry, "section": ACTIVITY_SECTIONS[entry.section], "action": ACTIONS[entry.action],
                  "url": entry_link(household, entry, live), "can_undo": can_undo(entry, request.user, household)}
                 for entry in rows],
    })
