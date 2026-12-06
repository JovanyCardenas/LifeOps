from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .meal_planning import requested_date
from .models import ActivityEntry, BudgetCategory, RecurringExpense
from .recurring_expenses import post_due_expenses


ZERO = Decimal("0")


def monthly_expense_total(user, day):
    start = day.replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1)
    amounts = ActivityEntry.objects.filter(
        user=user, section="budget", action="expense",
        after__event__date__gte=start.isoformat(), after__event__date__lt=end.isoformat(),
    ).values_list("after__event__amount", flat=True)
    return sum((Decimal(amount) for amount in amounts), ZERO)


@login_required
@never_cache
def budget_page(request):
    date = timezone.localdate()
    if request.method == "GET" and not getattr(request, "site_actor", None):
        post_due_expenses(request.user, date)
    today = date.replace(day=1)
    month = requested_date(request.GET.get("month")).replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    previous_month = (month - timedelta(days=1)).replace(day=1)
    start, end = month.isoformat(), next_month.isoformat()
    categories = list(BudgetCategory.objects.filter(user=request.user).order_by("name", "pk"))
    all_spending = defaultdict(Decimal)
    monthly_spending = defaultdict(Decimal)
    expenses = []
    activity = ActivityEntry.objects.filter(
        user=request.user, section="budget", action="expense",
    ).order_by("-created_at", "-pk")
    for entry in activity.iterator():
        event = entry.after.get("event")
        if not event:
            continue
        amount = Decimal(event["amount"])
        all_spending[entry.record_id] += amount
        if start <= event["date"] < end:
            monthly_spending[entry.record_id] += amount
            expenses.append({**event, "amount": amount, "category": entry.after["name"]})

    rows = []
    over_only = request.GET.get("filter") == "over"
    for category in categories:
        spent = monthly_spending.get(category.pk, ZERO)
        limit = category.monthly_limit
        adjustment = category.current_spend - all_spending[category.pk]
        if over_only and spent <= limit:
            continue
        rows.append({
            "category": category, "spent": spent, "remaining": limit - spent,
            "progress": min(100, int(spent * 100 / limit)) if limit > 0 else (100 if spent else 0),
            "adjustment": adjustment,
        })
    limit_total = sum((category.monthly_limit for category in categories), ZERO)
    spent_total = sum(monthly_spending.values(), ZERO)
    return render(request, "core/budget_workspace.html", {
        "rows": rows, "month": month, "next_month": next_month, "previous_month": previous_month,
        "today": today, "limit_total": limit_total, "spent_total": spent_total,
        "remaining": limit_total - spent_total, "over_only": over_only,
        "expenses": sorted(expenses, key=lambda event: event["date"], reverse=True),
        "recurring_expenses": RecurringExpense.objects.filter(category__user=request.user).select_related("category"),
    })
