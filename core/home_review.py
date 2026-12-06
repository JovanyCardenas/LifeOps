from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import F, Sum
from django.shortcuts import render
from django.views.decorators.http import require_safe

from .household_access import household_for
from .household_models import HouseholdExpense, HouseholdItem, HouseholdTask
from .household_recurrence import advance
from .household_views import page_context
from .meal_planning import requested_date
from .workflow_models import ChoreHandoff


def expected_bills(household, start, end):
    rules = HouseholdExpense.objects.filter(household=household, generated=False, spent_on__lt=end)
    rows = []
    for rule in rules.exclude(repeat_frequency__in=("", "none")):
        cursor = max(rule.spent_on, rule.recurrence_cursor or rule.spent_on)
        limit = min(end, rule.repeat_until or end)
        interval = {"daily": 1, "weekly": 7, "biweekly": 14}.get(rule.repeat_frequency)
        if interval and cursor < start:
            cursor += timedelta(days=max(0, ((start - cursor).days - 1) // interval) * interval)
        while cursor < limit:
            cursor = advance(cursor, rule.spent_on, rule.repeat_frequency)
            if start <= cursor <= limit:
                rows.append((cursor, rule))
    return sorted(rows, key=lambda row: (row[0], row[1].pk))


@login_required
@require_safe
def household_week(request, pk):
    household = household_for(request.user, pk)
    day = requested_date(request.GET.get("date"))
    start = day - timedelta(days=day.weekday())
    end = start + timedelta(days=6)
    chores = HouseholdTask.objects.filter(household=household, completed_at__isnull=True, assignee__isnull=True)
    return render(request, "core/household_week.html", {
        **page_context(request, household, "week"), "start": start, "end": end,
        "previous": start - timedelta(days=7), "following": start + timedelta(days=7),
        "chores": chores.filter(due_on__lte=end).order_by("due_on", "pk")[:40],
        "undated": chores.filter(due_on__isnull=True).order_by("pk")[:20],
        "handoffs": ChoreHandoff.objects.filter(task__household=household, status="pending",
                                                task__completed_at__isnull=True).select_related("task", "recipient")[:40],
        "low_stock": HouseholdItem.objects.filter(household=household, quantity__lte=F("reorder_at")).order_by("name")[:40],
        "expenses": HouseholdExpense.objects.filter(household=household, spent_on__range=(start, end)).order_by("spent_on", "pk")[:40],
        "expected": expected_bills(household, start, end),
        "away_periods": household.away_periods.filter(starts_on__lte=end, ends_on__gte=start).select_related("member")[:25],
    })


@login_required
@require_safe
def household_reconciliation(request, pk):
    household = household_for(request.user, pk)
    start = requested_date(request.GET.get("date")).replace(day=1)
    following = (start + timedelta(days=32)).replace(day=1)
    expenses = HouseholdExpense.objects.filter(household=household, spent_on__gte=start, spent_on__lt=following)
    payments = household.settlements.filter(created_at__date__gte=start, created_at__date__lt=following)
    expected = expected_bills(household, start, following - timedelta(days=1))
    return render(request, "core/household_reconciliation.html", {
        **page_context(request, household, "reconciliation"), "start": start,
        "previous": (start - timedelta(days=1)).replace(day=1), "following": following,
        "expenses": expenses.select_related("payer").order_by("-spent_on", "-pk"),
        "payments": payments.select_related("sender", "recipient", "confirmation").order_by("-created_at", "-pk"),
        "recorded": expenses.aggregate(total=Sum("amount"))["total"] or Decimal(0),
        "expected_total": sum((rule.amount for _, rule in expected), Decimal(0)),
        "paid": payments.aggregate(total=Sum("amount"))["total"] or Decimal(0), "expected": expected,
    })
