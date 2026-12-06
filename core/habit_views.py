from collections import defaultdict
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .meal_planning import requested_date
from .models import Habit, HabitCheckIn
from .habit_checkins import set_habit_checkin


@login_required
@never_cache
def habit_page(request):
    today = timezone.localdate()
    anchor = requested_date(request.GET.get("start"))
    anchor = min(anchor, today)
    start = anchor - timedelta(days=anchor.weekday())
    week = [start + timedelta(days=offset) for offset in range(7)]
    dates = defaultdict(set)
    for habit_id, date in HabitCheckIn.objects.filter(
        habit__user=request.user, date__lte=today,
    ).values_list("habit_id", "date"):
        dates[habit_id].add(date)
    rows = []
    for habit in Habit.objects.filter(user=request.user).order_by("name", "pk"):
        checked = dates[habit.pk]
        streak = 0
        cursor = today if today in checked else today - timedelta(days=1)
        while cursor in checked:
            streak += 1
            cursor -= timedelta(days=1)
        best = run = 0
        previous_day = None
        for day in sorted(checked):
            run = run + 1 if previous_day and day - previous_day == timedelta(days=1) else 1
            best = max(best, run)
            previous_day = day
        count = sum(day in checked for day in week)
        rows.append({
            "habit": habit, "count": count, "streak": streak, "best": best,
            "recent": sum(day >= today - timedelta(days=29) for day in checked),
            "met": count >= habit.target_per_week,
            "days": [{"date": day, "done": day in checked, "future": day > today} for day in week],
        })
    return render(request, "core/habit_workspace.html", {
        "rows": rows, "week": week, "today": today, "start": start,
        "previous": start - timedelta(days=7), "following": start + timedelta(days=7),
        "goals_met": sum(row["met"] for row in rows),
    })


@login_required
@require_POST
def habit_check_in(request, pk):
    habit = get_object_or_404(Habit, user=request.user, pk=pk)
    value = request.POST.get("date", "")
    day = requested_date(value)
    status = request.POST.get("status")
    if day.isoformat() != value or day > timezone.localdate() or status not in {"done", "undo"}:
        return HttpResponseBadRequest("Choose a valid check-in date and action.")
    set_habit_checkin(habit, day, status == "done")
    if request.POST.get("return_to") == "today":
        return redirect("today_page")
    return redirect(f"{reverse('module_list', args=['habits'])}?start={day.isoformat()}")
