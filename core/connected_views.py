from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache

from .access_scopes import TOOL_SECTIONS
from .models import ActivityEntry, InventoryChange


@never_cache
@login_required
def activity_page(request):
    section = request.GET.get("section", "")
    entries = ActivityEntry.objects.filter(user=request.user)
    inventory = InventoryChange.objects.filter(user=request.user)
    if section:
        entries = entries.filter(section=section)
        if section != "inventory":
            inventory = inventory.none()
    rows = [
        {
            "section": entry.get("section", "inventory"),
            "action": entry["action"], "source": entry["source"],
            "created_at": entry["created_at"],
            "label": entry.get("record_label") or entry["after"].get("name") or "Inventory item",
            "before": entry["before"], "after": entry["after"],
        }
        for entry in [
            *entries.values("section", "action", "source", "created_at", "record_label", "before", "after")[:100],
            *inventory.values("action", "source", "created_at", "before", "after")[:100],
        ]
    ]
    rows.sort(key=lambda row: row["created_at"], reverse=True)
    return render(request, "core/connected_activity.html", {
        "rows": rows[:100], "sections": TOOL_SECTIONS, "selected_section": section,
    })

