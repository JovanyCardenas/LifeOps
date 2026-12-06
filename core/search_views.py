from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import render
from django.urls import reverse

from .models import HandbookEntry, PersonalProject, PersonalRenewal, ProjectTemplate, Recipe
from .household_access import households_for
from .household_records import SECTIONS
from .navigation import SIDEBAR, household_sidebar_items
from .views import MODULES


SEARCH_SECTIONS = {
    "schedule": ("title", "location"),
    "requirements": ("title", "notes"),
    "habits": ("name",),
    "budget": ("name",),
    "debt": ("name",),
    "meals": ("recipe_name",),
    "career": ("company", "role", "notes", "location", "contact_name"),
    "inventory": ("name", "location"),
    "pantry": ("name", "location"),
    "recipes": ("title", "description", "notes"),
}
SECTION_SHORTCUTS = (
    ("settings", "Settings", "workspace_settings", ()),
    ("inventory_labels", "Personal inventory QR labels", "inventory_labels", ()),
    ("sidebar", "Sidebar navigation", "sidebar_settings", ()),
    ("appearance", "Dashboard and appearance", "dashboard_settings", ()),
    ("displays", "Shared displays", "display_manage", ()),
    ("tokens", "Connected-tool tokens", "inventory_tokens", ()),
    ("password", "Change password", "profile_password_change", ()),
    ("calendar_feeds", "Calendar subscriptions", "calendar_feeds", ()),
)
SECTION_ALIASES = {
    "profile": "account profile personal details",
    "appearance": "theme light dark dashboard widgets",
    "displays": "calendar television tv tablet private share",
    "tokens": "API access credentials integrations inventory token",
    "households": "household roommates housemates family shared space",
    "requirements": "tasks to do checklist",
    "renewals": "expiration passport license documents cancel subscriptions renewal deadline",
    "projects": "checklist tasks templates milestones trips moves semester",
    "meals": "meal plan nutrition weekly planner",
    "pantry": "food stock ingredient inventory",
    "inventory": "items belongings equipment stock",
}


def section_matches(query, disabled=()):
    terms = query.casefold().split()
    for key, label, name, args in (*SIDEBAR, *SECTION_SHORTCUTS):
        if key in disabled:
            continue
        text = f"{label} {SECTION_ALIASES.get(key, '')}".casefold()
        if all(term in text for term in terms):
            yield {"label": label, "url": reverse(name, args=args)}


HOUSEHOLD_SEARCH_FIELDS = {
    "chores": ("title", "notes"), "schedule": ("title", "location", "notes"),
    "notes": ("title", "body"), "expenses": ("title", "notes"),
    "inventory": ("name", "location", "notes"),
}
RESULT_LIMIT = 10
QUERY_LIMIT = 120


@login_required
def workspace_search(request):
    query = request.GET.get("q", "").strip()[:QUERY_LIMIT]
    groups = []
    disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
    sections = list(section_matches(query, disabled)) if query else []
    if query:
        member_households = households_for(request.user)
        if "households" in disabled:
            member_households = member_households.none()
        households = member_households
        for term in query.split():
            households = households.filter(name__icontains=term)
        sections.extend(
            {"label": household.name, "url": reverse("household_home", args=[household.pk])}
            for household in households[:RESULT_LIMIT]
        )
        terms = query.casefold().split()
        household_links = [
            {"label": f"{home.name} · {item['label']}", "url": item["url"]}
            for home in member_households.only("pk", "name", "owner_id")
            for item in household_sidebar_items(home, request.user, disabled)
            if all(term in f"{home.name} {item['label']}".casefold() for term in terms)
            and any(term in item["label"].casefold() for term in terms)
        ]
        sections.extend(household_links[:RESULT_LIMIT])
        for section, fields in SEARCH_SECTIONS.items():
            if section in disabled:
                continue
            model, label = (Recipe, "Recipes") if section == "recipes" else (
                MODULES[section][0], MODULES[section][2]
            )
            records = model.objects.filter(user=request.user)
            if section == "recipes":
                records = records.filter(archived=False)
            elif section in {"inventory", "pantry"}:
                records = records.filter(archived=False, is_food=section == "pantry")
            for term in query.split():
                matches = Q()
                for field in fields:
                    matches |= Q(**{f"{field}__icontains": term})
                records = records.filter(matches)
            matches = list(records.order_by(fields[0], "pk")[:RESULT_LIMIT + 1])
            if matches:
                results = []
                for record in matches[:RESULT_LIMIT]:
                    kwargs = {"pk": record.pk}
                    route = "recipe_detail"
                    if section == "career":
                        route = "career_detail"
                    elif section != "recipes":
                        route = "module_edit"
                        kwargs["module"] = section
                    results.append({"label": str(record), "url": reverse(route, kwargs=kwargs)})
                groups.append({
                    "label": label,
                    "results": results,
                    "has_more": len(matches) > RESULT_LIMIT,
                })
        for label, model, route, fields in (
            ("Personal renewals", PersonalRenewal, "renewal_detail", ("title", "notes")),
            ("Projects", PersonalProject, "project_detail", ("title", "description")),
            ("Project templates", ProjectTemplate, "project_template", ("title", "description")),
            ("Household handbook", HandbookEntry, "household_handbook_entry", ("title", "body")),
        ):
            is_handbook = model is HandbookEntry
            records = model.objects.filter(household__in=member_households) if is_handbook else model.objects.filter(user=request.user)
            for term in query.split():
                records = records.filter(Q(**{f"{fields[0]}__icontains": term}) | Q(**{f"{fields[1]}__icontains": term}))
            if is_handbook:
                records = records.select_related("household")
            found = list(records.order_by("title", "pk")[:RESULT_LIMIT + 1])
            if found:
                groups.append({"label": label, "has_more": len(found) > RESULT_LIMIT, "results": [
                    {"label": f"{record.household.name} · {record.title}" if is_handbook else record.title,
                     "url": reverse(route, args=[record.household_id, record.pk] if is_handbook else [record.pk])}
                    for record in found[:RESULT_LIMIT]
                ]})
        if member_households.exists():
            for key, fields in HOUSEHOLD_SEARCH_FIELDS.items():
                section = SECTIONS[key]
                records = section.form._meta.model.objects.filter(household__in=member_households)
                for term in query.split():
                    matches = Q()
                    for field in fields:
                        matches |= Q(**{f"{field}__icontains": term})
                    records = records.filter(matches)
                matches = list(records.select_related("household").order_by(fields[0], "pk")[:RESULT_LIMIT + 1])
                if matches:
                    groups.append({
                        "label": f"Household {section.label.lower()}",
                        "results": [{
                            "label": f"{record.household.name} · {record}",
                            "url": reverse("household_record_edit", args=[record.household_id, key, record.pk]),
                        } for record in matches[:RESULT_LIMIT]],
                        "has_more": len(matches) > RESULT_LIMIT,
                    })
    return render(request, "core/workspace_search.html", {
        "search_query": query,
        "groups": groups, "sections": sections,
        "result_limit": RESULT_LIMIT,
    })
