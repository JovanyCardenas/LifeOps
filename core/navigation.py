from django.urls import reverse

from .household_access import households_for
from .household_models import HouseholdSidebarPreference


SIDEBAR = (
    ("dashboard", "Dashboard", "dashboard", ()),
    ("today", "Today", "today_page", ()),
    ("notifications", "Notifications", "reminder_inbox", ()),
    ("search", "Search", "workspace_search", ()),
    ("schedule", "Schedule", "module_list", ("schedule",)),
    ("requirements", "Requirements", "module_list", ("requirements",)),
    ("projects", "Projects and checklists", "projects", ()),
    ("habits", "Habits", "module_list", ("habits",)),
    ("budget", "Budget", "module_list", ("budget",)),
    ("debt", "Debt", "module_list", ("debt",)),
    ("meals", "Meals", "module_list", ("meals",)),
    ("shopping", "Shopping", "personal_shopping", ()),
    ("recipes", "Recipe library", "recipe_list", ()),
    ("career", "Career", "module_list", ("career",)),
    ("pantry", "Pantry", "module_list", ("pantry",)),
    ("inventory", "Personal inventory", "module_list", ("inventory",)),
    ("renewals", "Personal renewals", "renewals", ()),
    ("messages", "Messages", "messages_page", ()),
    ("activity", "Activity", "connected_activity", ()),
    ("profile", "Profile", "profile_settings", ()),
    ("households", "Households", "household_list", ()),
)
DEFAULT_HIDDEN = {"recipes"}


DEFAULT_DIVIDERS = (
    {"key": "divider-planning", "label": "Planning", "anchor": "schedule"},
    {"key": "divider-life", "label": "Life management", "anchor": "budget"},
)


def sidebar_items(user, path=""):
    preferences = getattr(getattr(user, "profile", None), "sidebar_preferences", {})
    items = []
    for index, (key, label, name, args) in enumerate(SIDEBAR):
        stored = preferences.get(key, {})
        url = reverse(name, args=args)
        items.append({
            "key": key, "label": label, "url": url, "kind": "link",
            "position": stored.get("position", index + 1),
            "visible": stored.get("visible", key not in DEFAULT_HIDDEN),
            "active": path == url or (path.startswith(url) and key != "profile"),
        })
    return sorted(items, key=lambda item: item["position"])


def ordered_sidebar_layout(layout, preferences, default_dividers):
    layout = sorted(layout, key=lambda item: item["position"])
    if "_dividers" in preferences:
        layout.extend({**divider, "kind": "divider", "visible": True} for divider in preferences["_dividers"])
        layout.sort(key=lambda item: item["position"])
    else:
        # Preserve any saved section order when introducing the default headings.
        for divider in default_dividers:
            index = next((i for i, row in enumerate(layout) if row["key"] == divider["anchor"]), None)
            if index is not None:
                layout.insert(index, {**divider, "kind": "divider", "visible": True})
    return [{**item, "position": position} for position, item in enumerate(layout, start=1)]



def sidebar_layout(user, path=""):
    preferences = getattr(getattr(user, "profile", None), "sidebar_preferences", {})
    return ordered_sidebar_layout(sidebar_items(user, path), preferences, DEFAULT_DIVIDERS)


def navigation_groups(rows, disabled=()):
    groups = [{"links": []}]
    for row in rows:
        if not row["visible"] or row["key"] in disabled:
            continue
        if row["kind"] == "divider":
            groups.append({"divider": row, "links": []})
        else:
            groups[-1]["links"].append(row)
    return [group for group in groups if group.get("divider") or group["links"]]


HOUSEHOLD_DIVIDERS = (
    {"key": "divider-planning", "label": "Planning", "anchor": "weekly_review"},
    {"key": "divider-supplies", "label": "Supplies and spending", "anchor": "shopping"},
    {"key": "divider-manage", "label": "Manage household", "anchor": "members"},
)


def household_sidebar_items(home, user, disabled=(), match=None, preferences=None):
    route = getattr(match, "url_name", "") or ""
    section = getattr(match, "kwargs", {}).get("section")
    if route.startswith("household_chore") or route in {"household_handoff_respond", "household_task_status"}:
        section = "chores"
    elif route in {"household_expense_split", "household_expense_documents", "household_expense_document"}:
        section = "expenses"
    elif route.startswith("household_inventory_") or route.startswith("household_item_care"):
        section = "inventory"
    elif route == "household_calendar_export":
        section = "schedule"
    specs = [
        ("overview", "Overview", "household_home", (), route == "household_home"),
        ("household_activity", "Activity feed", "household_activity", (), route == "household_activity"),
        ("weekly_review", "Weekly review", "household_week", (), route == "household_week"),
        ("away", "Away mode", "household_away", (), route == "household_away"),
        ("handbook", "Handbook", "household_handbook", (), route.startswith("household_handbook")),
        ("chores", "Chores", "household_section", ("chores",), section == "chores"),
        ("schedule", "Schedule", "household_section", ("schedule",), section == "schedule"),
        ("notes", "Notes", "household_section", ("notes",), section == "notes"),
        ("chat", "Chat", "household_chat", (), route.startswith("household_chat") or route == "household_message_delete"),
        ("shopping", "Shopping", "household_shopping", (), route.startswith("household_shopping")),
        ("inventory", "Household inventory", "household_section", ("inventory",), section == "inventory"),
        ("reconciliation", "Monthly reconciliation", "household_reconciliation", (), route == "household_reconciliation"),
        ("expenses", "Expenses", "household_section", ("expenses",), section == "expenses"),
        ("balances", "Balances and settlements", "household_balances", (), route == "household_balances"),
    ]
    if home.owner_id == user.pk:
        specs.append(("members", "Members and invites", "household_manage", (), route == "household_manage"))
        if "displays" not in disabled:
            specs.append(("displays", "Displays", "household_display_manage", (), route.startswith("household_display")))
        if "tokens" not in disabled:
            specs.append(("tokens", "Connected tools", "household_tokens", (), route == "household_tokens"))
    preferences = preferences or {}
    rows = []
    for position, (key, label, name, args, active) in enumerate(specs, start=1):
        stored = preferences.get(key, {})
        rows.append({"key": key, "label": label, "url": reverse(name, args=(home.pk, *args)),
                     "active": active, "kind": "link", "visible": stored.get("visible", True),
                     "position": stored.get("position", position)})
    return rows


def household_sidebar_layout(home, user, disabled=(), match=None, preferences=None):
    if preferences is None:
        preferences = HouseholdSidebarPreference.objects.filter(household=home, user=user).values_list("layout", flat=True).first() or {}
    rows = household_sidebar_items(home, user, disabled, match, preferences)
    return ordered_sidebar_layout(rows, preferences, HOUSEHOLD_DIVIDERS)


def household_navigation(request, disabled):
    match = request.resolver_match
    if not match or "households" in disabled or not (match.url_name or "").startswith("household_"):
        return None
    if match.url_name in {"household_join", "household_api"}:
        return None
    homes = list(households_for(request.user).only("id", "name", "owner_id"))
    active_pk = match.kwargs.get("household_pk", match.kwargs.get("pk"))
    home = next((item for item in homes if item.pk == active_pk), None)
    if active_pk is not None and not home:
        return None
    groups = navigation_groups(household_sidebar_layout(home, request.user, disabled, match)) if home else []
    return {"home": home, "homes": homes, "groups": groups}


def sidebar_context(request):
    if not request.user.is_authenticated:
        return {}
    disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
    household_menu = household_navigation(request, disabled)
    if household_menu is not None:
        return {"household_menu": household_menu}
    rows = [row for row in sidebar_layout(request.user, request.path) if row["visible"] and row["key"] not in disabled]
    return {
        "sidebar_links": [row for row in rows if row["kind"] == "link"],
        "sidebar_layout": rows,
        "sidebar_groups": navigation_groups(rows),
    }
