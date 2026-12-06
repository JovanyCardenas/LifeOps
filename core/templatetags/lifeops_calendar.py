from datetime import UTC
from urllib.parse import urlencode

from django import template


register = template.Library()


@register.simple_tag
def google_calendar_link(event):
    start = event.starts_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    end = event.ends_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    params = {"action": "TEMPLATE", "text": event.title, "dates": f"{start}/{end}"}
    if event.location:
        params["location"] = event.location
    return "https://calendar.google.com/calendar/render?" + urlencode(params)
