from calendar import monthrange
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .addon_models import AwayCoverage
from .household_models import Household, HouseholdExpense, HouseholdTask
from .household_access import members_for
from .workflow_models import ExpenseShare


def advance(cursor, anchor, frequency):
    steps = {"daily": 1, "weekly": 7, "biweekly": 14}
    if frequency in steps:
        return cursor + timedelta(days=steps[frequency])
    year, month = divmod(cursor.year * 12 + cursor.month - 1 + (12 if frequency == "yearly" else 1), 12)
    month += 1
    return cursor.replace(year=year, month=month, day=min(anchor.day, monthrange(year, month)[1]))


def recurring_default_assignee(rule):
    coverage = rule.coverage_requests.filter(planned=False, due_on=rule.due_on, status="accepted",
                                             recipient_id=rule.assignee_id).first()
    return coverage.original_assignee_id if coverage else rule.assignee_id


@transaction.atomic
def post_household_due(household, today=None):
    today = today or timezone.localdate()
    Household.objects.select_for_update().get(pk=household.pk)
    count = 0
    eligible = members_for(household).filter(is_active=True).values("pk")
    for model, date_field, fields in (
        (HouseholdTask, "due_on", ("title", "notes", "assignee_id")),
        (HouseholdExpense, "spent_on", ("title", "notes", "amount", "payer_id")),
    ):
        rules = model.objects.filter(
            household=household, generated=False, **{f"{date_field}__lt": today},
        ).exclude(repeat_frequency__in=("", "none")).select_for_update()
        for rule in rules:
            anchor = getattr(rule, date_field)
            cursor = max(anchor, rule.recurrence_cursor or anchor)
            stop = min(today, rule.repeat_until or today)
            if cursor >= stop:
                continue
            values = {key: getattr(rule, key) for key in fields}
            batch = []
            cover_by_date = {}
            linked = []
            if model is HouseholdTask:
                values["assignee_id"] = recurring_default_assignee(rule)
                cover_by_date = {row.due_on: row for row in rule.coverage_requests.filter(
                    planned=True, status__in=("pending", "accepted"), due_on__gt=cursor, due_on__lte=stop,
                )}
            roster = list(rule.rotation.filter(member_id__in=eligible).values_list("member_id", flat=True)) if model is HouseholdTask else []
            for _ in range(120):
                next_date = advance(cursor, anchor, rule.repeat_frequency)
                if next_date > stop:
                    break
                cursor = next_date
                if roster:
                    rule.rotation_cursor = (rule.rotation_cursor + 1) % len(roster)
                    values["assignee_id"] = roster[rule.rotation_cursor]
                occurrence = model(household=household, author_id=rule.author_id, generated=True,
                                   **{date_field: next_date}, **values)
                coverage = cover_by_date.get(next_date)
                if coverage:
                    if coverage.original_assignee_id != occurrence.assignee_id or not eligible.filter(pk=coverage.recipient_id).exists():
                        coverage.status = "expired"
                    elif coverage.status == "accepted":
                        occurrence.assignee_id = coverage.recipient_id
                    linked.append((coverage, occurrence))
                batch.append(occurrence)
            if batch:
                model.objects.bulk_create(batch)
                fields_to_save = ["recurrence_cursor"]
                if model is HouseholdTask:
                    fields_to_save.append("rotation_cursor")
                    for coverage, occurrence in linked:
                        coverage.generated_chore = occurrence
                    AwayCoverage.objects.bulk_update([coverage for coverage, _ in linked], ["generated_chore", "status"])
                else:
                    shares = list(rule.shares.values_list("member_id", "amount"))
                    ExpenseShare.objects.bulk_create(
                        ExpenseShare(expense=expense, member_id=member, amount=amount)
                        for expense in batch for member, amount in shares
                    )
                rule.recurrence_cursor = cursor
                rule.save(update_fields=fields_to_save)
                count += len(batch)
    return count
