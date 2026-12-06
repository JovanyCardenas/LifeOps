from copy import copy
from datetime import datetime, time, timedelta

from django.db.models import Q
from django.utils import timezone

from .models import ScheduleEvent


def schedule_occurrences(user, first_day, last_day, category=""):
    return expand_occurrences(ScheduleEvent.objects.filter(user=user), first_day, last_day, category)


def expand_occurrences(queryset, first_day, last_day, category=""):
    """Expand dates inclusively using the active time zone."""
    zone = timezone.get_current_timezone()
    first = datetime.combine(first_day, time.min, tzinfo=zone)
    end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=zone)
    events = queryset.filter(starts_at__lt=end).filter(
        Q(ends_at__gte=first) | (
            Q(repeat_frequency__in=("daily", "weekdays", "weekly"))
            & Q(repeat_until__gte=first_day - timedelta(days=1))
        )
    )
    if category:
        events = events.filter(category=category)

    occurrences = []
    for event in events:
        if event.repeat_frequency == "none":
            occurrences.append(event)
            continue

        start = timezone.localtime(event.starts_at, zone)
        finish = timezone.localtime(event.ends_at, zone)
        # Include a preceding occurrence when it overlaps the requested window.
        back = max(0, (finish.date() - start.date()).days)
        day = max(start.date(), first_day - timedelta(days=back))
        last_repeat = min(event.repeat_until or start.date(), last_day)
        while day <= last_repeat:
            distance = (day - start.date()).days
            matches = (
                distance == 0 or event.repeat_frequency == "daily"
                or (event.repeat_frequency == "weekly" and distance % 7 == 0)
                or (event.repeat_frequency == "weekdays" and day.weekday() < 5)
            )
            if matches:
                shift = timedelta(days=distance)
                occurrence = copy(event)
                occurrence.starts_at = start + shift
                occurrence.ends_at = finish + shift
                if occurrence.ends_at >= first and occurrence.starts_at < end:
                    occurrences.append(occurrence)
            day += timedelta(days=1)

    return sorted(occurrences, key=lambda event: (event.starts_at.timestamp(), event.pk))

