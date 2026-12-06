from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .connected_records import RecordConflict, record_data, save_record
from .models import ActivityEntry, JobApplication


BOARD_LIMIT = 8


@login_required
@never_cache
def career_page(request):
    today = timezone.localdate()
    upcoming = today + timedelta(days=7)
    records = JobApplication.objects.filter(user=request.user)
    active = records.exclude(status__in=JobApplication.CLOSED_STATUSES)
    attention_filter = Q(follow_up_on__lte=upcoming) | Q(status="saved", deadline__lte=upcoming)
    status = request.GET.get("filter", "")
    if status != "active" and status not in dict(JobApplication.STATUSES):
        status = ""
    view = request.GET.get("view", "board")
    query = request.GET.get("q", "").strip()[:120]
    needs_attention = request.GET.get("attention") == "1"
    results = active.filter(attention_filter) if needs_attention else records
    if query:
        results = results.filter(
            Q(company__icontains=query) | Q(role__icontains=query) | Q(location__icontains=query)
            | Q(contact_name__icontains=query) | Q(notes__icontains=query)
        )
    if status == "active":
        results = results.exclude(status__in=JobApplication.CLOSED_STATUSES)
    elif status:
        results = results.filter(status=status)

    groups = []
    page = None
    if view == "list" or status:
        results = results.order_by(
            F("follow_up_on").asc(nulls_last=True), F("deadline").asc(nulls_last=True), "-updated_at", "-pk",
        )
        page = Paginator(results, 24).get_page(request.GET.get("page"))
    else:
        counts = dict(results.values("status").order_by().annotate(count=Count("pk")).values_list("status", "count"))
        for key, label in JobApplication.STATUSES:
            groups.append({
                "key": key, "label": label, "count": counts.get(key, 0),
                "items": results.filter(status=key).order_by("-updated_at", "-pk")[:BOARD_LIMIT],
                "has_more": counts.get(key, 0) > BOARD_LIMIT,
            })

    return render(request, "core/career_workspace.html", {
        "groups": groups, "page": page, "list_view": page is not None, "today": today,
        "query": query, "status": status, "statuses": JobApplication.STATUSES, "needs_attention": needs_attention,
        "active_count": active.count(), "interview_count": active.filter(status="interviewing").count(),
        "attention_count": active.filter(attention_filter).count(), "offer_count": active.filter(status="offer").count(),
    })


@login_required
@never_cache
def career_detail(request, pk):
    application = get_object_or_404(JobApplication, pk=pk, user=request.user)
    entries = ActivityEntry.objects.filter(user=request.user, section="career", record_id=pk)
    history = [
        {"status": dict(JobApplication.STATUSES).get(entry.after.get("status")), "date": entry.created_at}
        for entry in entries[:60]
        if entry.after.get("status") and entry.before.get("status") != entry.after.get("status")
    ]
    return render(request, "core/career_detail.html", {
        "application": application, "statuses": JobApplication.STATUSES, "history": history,
    })


@login_required
@require_POST
def career_stage(request, pk):
    application = get_object_or_404(JobApplication, user=request.user, pk=pk)
    status = request.POST.get("status")
    if status not in dict(JobApplication.STATUSES):
        return HttpResponseBadRequest("Choose an application stage.")
    if status != application.status:
        before = record_data("career", application)
        if request.POST.get("revision") != before["revision"]:
            return HttpResponseBadRequest("The application changed. Reload the page and try again.")
        application.status = status
        try:
            save_record(user=request.user, section="career", record=application, before=before)
        except RecordConflict:
            return HttpResponseBadRequest("The application changed. Reload the page and try again.")
    return redirect("career_detail", pk=pk)
