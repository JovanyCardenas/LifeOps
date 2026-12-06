from calendar import monthrange
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import ScheduleEvent
from .schedule_occurrences import schedule_occurrences


VIEWS = (("list", "List"), ("week", "Week"), ("month", "Month"))


def calendar_context(request, *, owner=None, params=None, occurrences_for=schedule_occurrences,
                     categories=ScheduleEvent.CATEGORIES):
    params = request.GET if params is None else params
    owner = request.user if owner is None else owner
    today = timezone.localdate()
    try:
        anchor = parse_date(params.get("start", "")) or today
    except ValueError:
        anchor = today
    if not 1900 <= anchor.year <= 9998:
        anchor = today

    mode = params.get("view", "list")
    if mode not in dict(VIEWS):
        mode = "list"
    category = params.get("category", "")
    if category not in dict(categories):
        category = ""

    if mode == "month":
        start = anchor.replace(day=1)
        end = anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
        previous = (start - timedelta(days=1)).replace(day=1)
        following = end + timedelta(days=1)
    else:
        start = anchor - timedelta(days=anchor.weekday()) if mode == "week" else anchor
        length = 30 if mode == "list" and params.get("days") == "30" else 7
        end = start + timedelta(days=length - 1)
        previous = start - timedelta(days=length)
        following = end + timedelta(days=1)

    occurrences = occurrences_for(owner, start, end, category)
    weeks = []
    if mode != "list":
        grid_start = start - timedelta(days=start.weekday())
        grid_end = end + timedelta(days=6 - end.weekday())
        events_by_day = {}
        for event in occurrences:
            first = max(start, timezone.localtime(event.starts_at).date())
            finish = event.ends_at
            if finish > event.starts_at:
                finish -= timedelta(microseconds=1)
            last = min(end, timezone.localtime(finish).date())
            for offset in range((last - first).days + 1):
                day = first + timedelta(days=offset)
                events_by_day.setdefault(day, []).append(event)
        for offset in range((grid_end - grid_start).days + 1):
            if offset % 7 == 0:
                weeks.append([])
            day = grid_start + timedelta(days=offset)
            weeks[-1].append({
                "date": day, "in_range": start <= day <= end,
                "today": day == today, "events": events_by_day.get(day, []),
            })

    return {
        "occurrences": occurrences, "schedule_weeks": weeks, "schedule_mode": mode,
        "schedule_views": VIEWS, "schedule_anchor": anchor, "schedule_today": today,
        "schedule_start": start, "schedule_end": end, "schedule_previous": previous,
        "schedule_next": following, "schedule_days": (end - start).days + 1 if mode == "list" else 7,
        "schedule_categories": categories, "schedule_category": category,
    }
