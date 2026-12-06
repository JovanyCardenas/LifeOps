from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .forms import (
    BudgetCategoryForm, DebtForm, HabitForm, JobApplicationForm, MealPlanForm,
    MessageForm, RequirementForm, ScheduleEventForm,
)
from .models import ActivityEntry


RECORD_FORMS = {
    "schedule": ScheduleEventForm,
    "requirements": RequirementForm,
    "habits": HabitForm,
    "budget": BudgetCategoryForm,
    "debt": DebtForm,
    "meals": MealPlanForm,
    "career": JobApplicationForm,
    "messages": MessageForm,
}


class RecordConflict(Exception):
    pass


def records_for(user, section):
    model = RECORD_FORMS[section]._meta.model
    if section == "messages":
        return model.objects.filter(Q(sender=user) | Q(recipient=user)).order_by("-created_at", "-pk")
    return model.objects.filter(user=user).order_by("-updated_at", "-pk")


def record_data(section, record):
    if section == "messages":
        return {
            "id": record.pk, "sender_id": record.sender_id,
            "recipient_id": record.recipient_id, "body": record.body,
            "created_at": record.created_at.isoformat(),
            "read_at": record.read_at.isoformat() if record.read_at else None,
        }

    values = {}
    for field in RECORD_FORMS[section].base_fields:
        value = record.recipe_id if section == "meals" and field == "recipe" else getattr(record, field)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        elif value is not None and not isinstance(value, (int, bool, str)):
            value = str(value)
        values[field] = value
    return {"id": record.pk, "revision": record.updated_at.isoformat(), **values}


def validate_record(section, record):
    if section == "schedule" and record.ends_at < record.starts_at:
        raise ValidationError("The end time must be at or after the start time.")
    nonnegative_fields = {
        "budget": ("monthly_limit", "current_spend"),
        "debt": ("balance", "minimum_payment", "apr"),
    }
    for field in nonnegative_fields.get(section, ()):
        if getattr(record, field) < 0:
            raise ValidationError(f"{field.replace('_', ' ').capitalize()} must be zero or more.")


@transaction.atomic
def save_record(*, user, section, record, before=None, source="LifeOps",
                request_id=None, fingerprint="", action=None, event=None):
    before = before or {}
    if section == "meals" and record.recipe_id and record.recipe.user_id != user.pk:
        raise ValidationError("Choose one of your saved recipes.")
    validate_record(section, record)
    if section == "career" and record.status == "applied" and before.get("status") != "applied":
        if record.applied_on is None:
            record.applied_on = timezone.localdate()
    if section == "requirements":
        if not record.completed:
            record.completed_at = None
        elif not before.get("completed"):
            record.completed_at = timezone.now()
    if section == "messages":
        record.sender = user
        record.save()
    elif before:
        fields = tuple(RECORD_FORMS[section].base_fields)
        if section == "requirements":
            fields += ("completed_at",)
        record.updated_at = timezone.now()
        updated = records_for(user, section).filter(
            pk=record.pk, updated_at=before["revision"],
        ).update(
            **{field: getattr(record, field) for field in fields},
            updated_at=record.updated_at,
        )
        if not updated:
            raise RecordConflict("The record changed. Reload it before editing.")
    else:
        record.user = user
        record.save()

    record.refresh_from_db()
    after = record_data(section, record)
    if event is not None:
        after["event"] = event
    return ActivityEntry.objects.create(
        user=user, section=section, action=action or ("edit" if before else "add"),
        record_id=record.pk, record_label=(
            f"Message to user {record.recipient_id}" if section == "messages"
            else str(record)[:180]
        ),
        source=source, before=before, after=after, request_id=request_id,
        request_fingerprint=fingerprint,
    )


@transaction.atomic
def delete_record(*, user, section, record, expected_revision):
    before = record_data(section, record)
    owned = records_for(user, section).filter(pk=record.pk, updated_at=expected_revision)
    current = owned.select_for_update().first()
    if current is None:
        raise RecordConflict("The record changed. Reload it before deleting.")
    current.delete()
    ActivityEntry.objects.create(
        user=user, section=section, action="delete", record_id=record.pk,
        record_label=str(record)[:180], source="LifeOps", before=before, after={},
    )



def finance_values(section, operation, before, values):
    fields = {"amount", "date", "note", "balance"}
    if set(values) - fields or ("balance" in values and section != "debt"):
        raise ValueError("Invalid financial event fields.")
    try:
        money = values["amount"]
        if not isinstance(money, str) or len(money) > 16:
            raise ValueError
        amount = Decimal(money)
        if not amount.is_finite() or not 0 < amount <= Decimal("9999999999.99"):
            raise ValueError
        if amount.as_tuple().exponent < -2:
            raise ValueError
        event_date = date.fromisoformat(values["date"]).isoformat()
        note = values.get("note", "")
        if not isinstance(note, str) or len(note) > 300:
            raise ValueError
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise ValueError("Provide a positive decimal amount, an ISO date, and an optional short note.") from None

    event = {"operation": operation, "amount": str(amount), "date": event_date, "note": note}
    if section == "budget":
        return {"current_spend": Decimal(before["current_spend"]) + amount}, event
    # A payment alone does not establish the new lender balance.
    return ({"balance": values["balance"]} if "balance" in values else {}), event
