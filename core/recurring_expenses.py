from calendar import monthrange
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from django.db import OperationalError, transaction
from django.utils import timezone

from .connected_records import RecordConflict, finance_values, record_data, save_record
from .models import ActivityEntry, BudgetCategory, RecurringExpense


def following_date(rule):
    day = rule.next_due
    if rule.frequency in {"weekly", "biweekly"}:
        return day + timedelta(days=7 if rule.frequency == "weekly" else 14)
    months = 12 if rule.frequency == "yearly" else 1
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    return day.replace(year=year, month=month, day=min(rule.anchor_day, monthrange(year, month)[1]))


@transaction.atomic
def post_rule(user, pk, today):
    rule = RecurringExpense.objects.select_for_update().filter(pk=pk, category__user=user).first()
    if not rule or not rule.active or rule.next_due > today:
        return 0
    category = BudgetCategory.objects.select_for_update().filter(pk=rule.category_id, user=user).first()
    if category is None:
        return 0
    count = 0
    # Keep long catch-ups from holding a transaction for an unbounded amount of time.
    for _ in range(120):
        if rule.next_due > today:
            break
        dated = rule.next_due.isoformat()
        request_id = uuid5(NAMESPACE_URL, f"lifeops:recurring-expense:{rule.pk}:{dated}")
        if not ActivityEntry.objects.filter(user=user, section="budget", request_id=request_id).exists():
            before = record_data("budget", category)
            values, event = finance_values("budget", "expense", before, {
                "amount": str(rule.amount), "date": dated, "note": rule.name,
            })
            category.current_spend = values["current_spend"]
            event["recurring_expense"] = rule.pk
            save_record(user=user, section="budget", record=category, before=before,
                        action="expense", event=event, source="Recurring budget expense",
                        request_id=request_id)
            count += 1
        rule.next_due = following_date(rule)
    rule.save(update_fields=["next_due"])
    return count


def post_due_expenses(user, today=None):
    today = today or timezone.localdate()
    ids = list(RecurringExpense.objects.filter(
        category__user=user, active=True, next_due__lte=today,
    ).values_list("pk", flat=True))
    posted = 0
    for pk in ids:
        for attempt in range(2):
            try:
                posted += post_rule(user, pk, today)
                break
            except RecordConflict:
                if attempt:
                    raise
            except OperationalError as error:
                if attempt or "locked" not in str(error).lower():
                    raise
    return posted
