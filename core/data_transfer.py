import csv
import json
from datetime import UTC, date, datetime, time, timedelta
from io import StringIO

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.core.serializers.json import DjangoJSONEncoder
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe
from icalendar import Calendar, Event

from .connected_records import RECORD_FORMS, record_data
from .forms import DT, InventoryItemForm
from .inventory_service import ITEM_FIELDS, change_inventory, snapshot
from .household_access import household_for
from .household_records import household_events
from .models import ActivityEntry, BudgetCategory, Habit, InventoryItem, JobApplication, MealPlan, Requirement, ScheduleEvent
from .workflow_models import RecoveryReceipt, RestorePreview
from .schedule_occurrences import schedule_occurrences


EXPORTS = {
    "requirements": ("Requirements", Requirement, ("title", "category", "priority", "due_at", "notes", "completed")),
    "habits": ("Habits", Habit, ("name", "target_per_week", "current_streak")),
    "budget": ("Budget categories", BudgetCategory, ("name", "monthly_limit", "current_spend")),
    "meals": ("Planned meals", MealPlan, ("meal_date", "meal_type", "recipe_name", "servings", "calories", "protein_grams", "carbohydrate_grams", "fat_grams")),
    "career": ("Career applications", JobApplication, ("company", "role", "status", "deadline", "follow_up_on", "posting_url", "location", "notes")),
    "inventory": ("Inventory", InventoryItem, ("name", "quantity", "unit", "location", "is_food", "archived")),
}


class ImportForm(forms.Form):
    kind = forms.ChoiceField(choices=[("backup", "LifeOps backup JSON"), ("requirements", "Requirements CSV"), ("calendar", "Calendar ICS")])
    file = forms.FileField()


def plain(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, str) and (value.lstrip().startswith(("=", "-", "+", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


@login_required
@never_cache
@require_safe
def csv_export(request, section):
    if section not in {*EXPORTS, "expenses"} or section in getattr(getattr(request, "site_control", None), "disabled_features", []):
        raise Http404
    response = HttpResponse(content_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="lifeops-{section}.csv"',
    })
    writer = csv.writer(response)
    if section == "expenses":
        writer.writerow(("date", "category", "amount", "note", "source"))
        activities = ActivityEntry.objects.filter(user=request.user, section="budget", action="expense")
        for entry in activities.order_by("after__event__date", "pk").iterator():
            event = entry.after.get("event")
            if event:
                writer.writerow([plain(value) for value in (
                    event["date"], entry.after.get("name", entry.record_label),
                    event["amount"], event.get("note", ""), entry.source,
                )])
        return response
    _, model, fields = EXPORTS[section]
    writer.writerow(fields)
    for row in model.objects.filter(user=request.user).values_list(*fields).iterator():
        writer.writerow([plain(value) for value in row])
    return response


@login_required
@never_cache
@require_safe
def calendar_export(request, household_pk=None):
    today = timezone.localdate()
    start, end = today - timedelta(days=90), today + timedelta(days=365)
    if household_pk is None:
        events = schedule_occurrences(request.user, start, end)
        key = "personal"
        name = "LifeOps Schedule"
    else:
        household = household_for(request.user, household_pk)
        events = household_events(household, start, end)
        key = f"household-{household.pk}"
        name = household.name
    return calendar_response(events, key, name)


def calendar_response(events, key, name, *, include_location=True, attachment=True):
    calendar = Calendar()
    calendar.add("prodid", "-//LifeOps//Schedule//EN")
    calendar.add("version", "2.0")
    calendar.add("x-wr-calname", name)
    for item in events:
        event = Event()
        start_time = item.starts_at.astimezone(UTC)
        suffix = start_time.strftime("%Y%m%dT%H%M%SZ") if item.repeat_frequency not in ("", "none") else "single"
        event.add("uid", f"{key}-{item.pk}-{suffix}@lifeops")
        event.add("dtstamp", item.updated_at)
        event.add("summary", item.title)
        event.add("dtstart", start_time)
        event.add("dtend", item.ends_at.astimezone(UTC))
        if include_location and item.location:
            event.add("location", item.location)
        calendar.add_component(event)
    headers = {"Content-Disposition": f'attachment; filename="lifeops-{key}.ics"'} if attachment else {}
    return HttpResponse(calendar.to_ical(), content_type="text/calendar; charset=utf-8", headers=headers)


def calendar_rows(raw):
    def to_local(value):
        if isinstance(value, date) and not isinstance(value, datetime):
            return timezone.make_aware(datetime.combine(value, time.min))
        return timezone.localtime(value) if timezone.is_aware(value) else timezone.make_aware(value)

    events = Calendar.from_ical(raw).walk("VEVENT")
    for event in events:
        if event.get("rrule") or event.get("rdate") or event.get("recurrence-id"):
            raise ValueError("This calendar contains repeating series. Export individual occurrences and try again.")
        begin = event.decoded("dtstart")
        end = event.decoded("dtend") if event.get("dtend") else begin + (
            event.decoded("duration") if event.get("duration") else
            timedelta(days=1) if not isinstance(begin, datetime) else timedelta()
        )
        yield {
            "title": str(event.get("summary") or "Untitled event"),
            "starts_at": to_local(begin).strftime(DT), "ends_at": to_local(end).strftime(DT),
            "location": str(event.get("location") or ""), "category": "personal", "repeat_frequency": "none",
        }


def requirements_rows(raw):
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""))
    if not reader.fieldnames or "title" not in reader.fieldnames:
        raise ValueError("The CSV needs a title column.")
    for row in reader:
        row = {key: row[key] or "" for key in ("title", "category", "priority", "due_at", "notes", "completed") if key in row}
        row["category"] = row.get("category") or "task"
        row["completed"] = row.get("completed", "").lower() in {"yes", "true", "1"}
        if row.get("due_at"):
            due = datetime.fromisoformat(row["due_at"])
            if timezone.is_aware(due):
                due = timezone.localtime(due)
            row["due_at"] = due.strftime(DT)
        yield row


BACKUP_KEYS = {
    "requirements": ("title", "category", "due_at"),
    "schedule": ("title", "starts_at", "ends_at", "location"),
    "habits": ("name",), "budget": ("name",), "debt": ("name",),
    "career": ("company", "role", "posting_url"),
    "meals": ("recipe_name", "meal_date", "meal_type"),
    "inventory": ("name", "unit", "location", "is_food"),
}


def disabled_sections(request):
    return set(getattr(getattr(request, "site_control", None), "disabled_features", []))


def model_for(section):
    return InventoryItem if section == "inventory" else RECORD_FORMS[section]._meta.model


def form_for(section, row, user, instance=None):
    data = row.copy()
    form_type = InventoryItemForm if section == "inventory" else RECORD_FORMS[section]
    if section == "meals":
        data.pop("recipe", None)
        if instance and instance.recipe_id:
            data["recipe"] = instance.recipe_id
    if section == "inventory" and instance:
        data["revision"] = instance.revision
    for key in ("due_at", "starts_at", "ends_at"):
        if data.get(key):
            parsed = parse_datetime(str(data[key]))
            if parsed is None:
                raise ValueError(f"Invalid date for {key}.")
            data[key] = parsed
    extra = {"current_user": user} if section == "meals" else {}
    form = form_type(data, instance=instance, **extra)
    if not form.is_valid():
        text = "; ".join(f"{field}: {', '.join(errors)}" for field, errors in form.errors.items())
        raise ValueError(text)
    item = form.save(commit=False)
    if section == "inventory":
        item.archived = bool(data.get("archived", False))
    item.user = user
    if section == "requirements":
        item.completed_at = (item.completed_at or timezone.now()) if item.completed else None
    return item


@login_required
@never_cache
@require_safe
def backup_export(request):
    def records():
        for section in sorted(BACKUP_KEYS.keys() - disabled_sections(request)):
            for item in model_for(section).objects.filter(user=request.user).order_by("pk").iterator():
                row = snapshot(item) if section == "inventory" else record_data(section, item)
                row.pop("recipe", None)
                row.pop("id", None)
                row.pop("revision", None)
                yield {"section": section, "data": row}

    payload = {"format": "lifeops-backup-v1", "records": list(records())}
    return HttpResponse(json.dumps(payload, cls=DjangoJSONEncoder, ensure_ascii=False),
                        content_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="lifeops-backup.json"'})


def incoming_records(raw, kind, disabled):
    if kind == "backup":
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("format") != "lifeops-backup-v1":
            raise ValueError("Choose a LifeOps backup JSON file.")
        rows = payload.get("records")
        if not isinstance(rows, list):
            raise ValueError("The backup has no record list.")
    else:
        section = "schedule" if kind == "calendar" else "requirements"
        parser = calendar_rows if kind == "calendar" else requirements_rows
        rows = ({"section": section, "data": row} for row in parser(raw))
    result = []
    for number, row in enumerate(rows, 1):
        if number > 5000:
            raise ValueError("Import at most 5,000 records per file.")
        if not isinstance(row, dict) or not isinstance(row.get("section"), str) or not isinstance(row.get("data"), dict):
            raise ValueError(f"Invalid record at position {number}.")
        if row["section"] not in BACKUP_KEYS or row["section"] in disabled:
            raise ValueError(f"Section {row['section']} is unavailable.")
        if any(not isinstance(value, (str, int, float, bool, type(None))) for value in row["data"].values()):
            raise ValueError(f"Invalid field value at position {number}.")
        result.append(row)
    return result


def compare_records(user, rows):
    matches = []
    identities = set()
    for number, row in enumerate(rows, 1):
        section, data = row["section"], row["data"]
        try:
            item = form_for(section, data, user)
        except (ValueError, TypeError, OverflowError) as error:
            raise ValueError(f"Entry {number}: {error}") from error
        identity = {key: getattr(item, key) for key in BACKUP_KEYS[section]}
        dedupe = section, tuple(identity.values())
        name = getattr(item, "title", None) or getattr(item, "recipe_name", None) or str(item)
        choices = list(model_for(section).objects.filter(user=user, **identity).order_by("pk")[:2])
        duplicate = dedupe in identities or len(choices) > 1
        existing = choices[0] if choices and not duplicate else None
        comparison = {"label": name[:180], "section": section, "status": "Skip" if duplicate else "Replace" if existing else "Add",
                      "id": existing.pk if existing else None, "revision": existing.updated_at.isoformat() if existing else None}
        matches.append(comparison)
        identities.add(dedupe)
    return matches


def apply_preview(request, pk, replace):
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        preview = get_object_or_404(RestorePreview.objects.select_for_update(), user=user, pk=pk,
                                    expires_at__gt=timezone.now())
        if any(row["section"] in disabled_sections(request) for row in preview.rows):
            raise ValueError("One of the backup sections is currently unavailable.")
        comparison = compare_records(user, preview.rows)
        if comparison != preview.comparison:
            raise ValueError("Some records changed since preview. Upload the file again to review the new changes.")
        added = updated = 0
        for row, match in zip(preview.rows, comparison):
            if match["status"] == "Skip" or (match["id"] and not replace):
                continue
            section = row["section"]
            original = model_for(section).objects.filter(user=user, pk=match["id"]).first() if match["id"] else None
            was_archived = bool(original and section == "inventory" and original.archived)
            item = form_for(section, row["data"], user, original)
            if section == "inventory":
                values = {key: getattr(item, key) for key in ITEM_FIELDS}
                action = "undo" if was_archived else "edit" if original else "add"
                change_inventory(user=user, action=action, values=values,
                                 item_id=item.pk, expected_revision=item.revision, source="backup restore")
            else:
                item.save()
            added += not match["id"]
            updated += bool(match["id"])
        preview.delete()
    return added, updated


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def data_transfer(request):
    applying = request.method == "POST" and request.POST.get("action") == "restore"
    form = ImportForm(request.POST if request.method == "POST" and not applying else None,
                      request.FILES if request.method == "POST" and not applying else None)
    preview = None
    verification = None
    if applying:
        pk = request.POST.get("preview", "")
        try:
            added, updated = apply_preview(request, pk if pk.isdecimal() else None,
                                           request.POST.get("replace") == "yes")
        except (ValueError, forms.ValidationError) as error:
            messages.error(request, str(error)[:300])
        else:
            messages.success(request, f"Restored {added} new and {updated} matching records.")
        return redirect("data_transfer")
    if request.method == "POST" and form.is_valid():
        file = form.cleaned_data["file"]
        if file.size > 8 * 1024 * 1024:
            form.add_error("file", "Choose a file up to 8 MB.")
        else:
            try:
                rows = incoming_records(file.read(), form.cleaned_data["kind"], disabled_sections(request))
                comparison = compare_records(request.user, rows)
            except (ValueError, TypeError, KeyError, csv.Error, OverflowError) as error:
                form.add_error("file", f"Could not preview the file. {str(error)[:230]}")
            else:
                if request.POST.get("action") == "verify":
                    verification = {
                        "total": len(comparison), "sections": sorted({row["section"] for row in comparison}),
                        "adds": sum(row["status"] == "Add" for row in comparison),
                        "matches": sum(row["status"] == "Replace" for row in comparison),
                        "skipped": sum(row["status"] == "Skip" for row in comparison),
                    }
                else:
                    RestorePreview.objects.filter(user=request.user).delete()
                    preview = RestorePreview.objects.create(user=request.user, rows=rows, comparison=comparison,
                                                             expires_at=timezone.now() + timedelta(minutes=30))
    return render(request, "core/data_transfer.html", {
        "formats": EXPORTS, "form": form, "preview": preview, "verification": verification,
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def recovery(request):
    sections = BACKUP_KEYS.keys() - disabled_sections(request) - {"inventory"}
    deleted = ActivityEntry.objects.filter(user=request.user, action="delete", section__in=sections,
                                           created_at__gte=timezone.now() - timedelta(days=30),
                                           recovery__isnull=True)
    if request.method == "POST":
        pk = request.POST.get("activity", "")
        item = get_object_or_404(deleted.select_for_update(), pk=pk if pk.isdecimal() else None)
        try:
            restored = form_for(item.section, item.before, request.user)
            if item.section == "meals" and item.before.get("recipe"):
                from .models import Recipe
                restored.recipe = Recipe.objects.filter(pk=item.before["recipe"], user=request.user, archived=False).first()
            restored.save()
        except (ValueError, forms.ValidationError) as error:
            messages.error(request, f"Could not restore {item.record_label}: {str(error)[:150]}")
        else:
            RecoveryReceipt.objects.create(activity=item, restored_id=restored.pk)
            messages.success(request, f"Restored {item.record_label}.")
        return redirect("recovery")
    return render(request, "core/recovery.html", {"deleted": deleted[:100]})
