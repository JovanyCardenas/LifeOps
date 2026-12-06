from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import MealPlan, NUTRITION_FIELDS


def requested_date(value):
    try:
        day = parse_date(value or "")
    except ValueError:
        day = None
    return day if day and 1900 <= day.year <= 9998 else timezone.localdate()


def nutrition_totals(meals):
    totals = {}
    for field in NUTRITION_FIELDS:
        known = [getattr(meal, field) for meal in meals if getattr(meal, field) is not None]
        totals[field] = {"value": sum(known) if known else None, "partial": len(known) < len(meals)}
    return totals


def meal_week(queryset, day):
    start = day - timedelta(days=day.weekday())
    end = start + timedelta(days=6)
    meals = list(queryset.filter(meal_date__range=(start, end)).order_by("meal_date", "pk"))
    order = {key: index for index, (key, _) in enumerate(MealPlan.MEAL_TYPES)}
    days = []
    for offset in range(7):
        date = start + timedelta(days=offset)
        entries = sorted(
            (meal for meal in meals if meal.meal_date == date),
            key=lambda meal: order.get(meal.meal_type, len(order)),
        )
        days.append({"date": date, "meals": entries, "nutrition": nutrition_totals(entries)})
    return {
        "days": days, "nutrition": nutrition_totals(meals), "week_start": start, "week_end": end,
        "previous_week": start - timedelta(days=7), "next_week": start + timedelta(days=7),
    }
