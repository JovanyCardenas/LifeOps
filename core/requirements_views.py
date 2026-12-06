from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .connected_records import RecordConflict, record_data, save_record
from .models import Requirement


def open_requirements(user):
    return Requirement.objects.filter(user=user, completed=False)


def due_order(queryset):
    return queryset.order_by(F("due_at").asc(nulls_last=True), "-priority", "title", "pk")


@login_required
def requirements_page(request):
    now = timezone.now()
    status_choices = {
        "open": ("Open", Q(completed=False)),
        "overdue": ("Overdue", Q(completed=False, due_at__lt=now)),
        "week": ("Next 7 days", Q(completed=False, due_at__gte=now, due_at__lt=now + timedelta(days=7))),
        "completed": ("Completed", Q(completed=True)),
        "all": ("All", Q()),
    }
    status = request.GET.get("filter", "open")
    if status not in status_choices:
        status = "open"
    records = Requirement.objects.filter(user=request.user).filter(status_choices[status][1])
    category = request.GET.get("category", "")
    if category in dict(Requirement.CATEGORIES):
        records = records.filter(category=category)
    priority = request.GET.get("priority", "")
    if priority in {"1", "2", "3", "4"}:
        records = records.filter(priority=priority)
    query = request.GET.get("q", "").strip()[:120]
    if query:
        records = records.filter(Q(title__icontains=query) | Q(notes__icontains=query))
    if status == "completed":
        records = records.order_by(F("completed_at").desc(nulls_last=True), "-updated_at", "-pk")
    elif request.GET.get("sort") == "priority":
        records = records.order_by("-priority", F("due_at").asc(nulls_last=True), "pk")
    else:
        records = due_order(records)
    summary = open_requirements(request.user)
    return render(request, "core/requirements_workspace.html", {
        "page": Paginator(records, 25).get_page(request.GET.get("page")), "now": now,
        "status_choices": [(key, label) for key, (label, _) in status_choices.items()],
        "status": status, "query": query, "category": category, "priority": priority,
        "categories": Requirement.CATEGORIES, "priorities": Requirement.PRIORITIES,
        "sort": request.GET.get("sort"), "open_count": summary.count(),
        "overdue_count": summary.filter(due_at__lt=now).count(),
    })


@login_required
@require_POST
def requirement_status(request, pk):
    record = get_object_or_404(Requirement, user=request.user, pk=pk)
    action = request.POST.get("status")
    if action not in {"complete", "reopen"}:
        return HttpResponseBadRequest("Choose complete or reopen.")
    complete = action == "complete"
    if record.completed != complete:
        before = record_data("requirements", record)
        record.completed = complete
        try:
            save_record(user=request.user, section="requirements", record=record, before=before)
        except RecordConflict:
            return HttpResponseBadRequest("This requirement changed. Reload the page before trying again.")
    destinations = {"dashboard": "dashboard", "today": "today_page"}
    if request.POST.get("return_to") in destinations:
        return redirect(destinations[request.POST["return_to"]])
    target = reverse("module_list", args=["requirements"])
    return redirect(f"{target}?filter=completed" if not complete else target)
