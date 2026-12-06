from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F, Q, Sum
from django.http import Http404, HttpResponseBadRequest
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .addon_models import AwayCoverage
from .household_activity import log_household
from .household_access import credential_digest, household_for, households_for, make_credential, members_for
from .household_models import Household, HouseholdInvite, HouseholdMembership, HouseholdMessage, HouseholdTask
from .household_recurrence import post_household_due
from .household_records import ChatForm, SECTIONS, household_events, records_for
from .schedule_calendar import calendar_context
from .share_access import may_issue_credentials
from .workflow_models import ChoreHandoff


class HouseholdForm(forms.ModelForm):
    class Meta:
        model = Household
        fields = ["name", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


def page_context(request, household, tab):
    return {"household": household, "owner": household.owner_id == request.user.pk,
            "tab": tab, "sections": SECTIONS}


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def household_list(request):
    form = HouseholdForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        household = form.save(commit=False)
        household.owner = request.user
        household.save()
        return redirect("household_manage", pk=household.pk)
    return render(request, "core/household_list.html", {
        "form": form, "households": households_for(request.user).select_related("owner"),
    })


@login_required
@never_cache
@require_safe
def household_home(request, pk):
    household = household_for(request.user, pk)
    context = page_context(request, household, "overview")
    if request.method == "GET" and not getattr(request, "site_actor", None):
        post_household_due(household)
    now = timezone.now()
    today = timezone.localdate()
    open_chores = records_for(household, "chores").filter(completed_at__isnull=True)
    mine = request.GET.get("chores") == "mine"
    visible_chores = open_chores.filter(assignee=request.user) if mine else open_chores
    due = open_chores.filter(due_on__lte=today)
    shopping = household.shopping_items.filter(bought_at__isnull=True)
    expenses = records_for(household, "expenses").filter(spent_on__range=(today.replace(day=1), today))
    upcoming = [event for event in household_events(household, today, today + timedelta(days=30))
                if event.ends_at >= now]
    supplies = records_for(household, "inventory").filter(quantity__lte=F("reorder_at"))
    context.update({
        "today": today, "mine": mine,
        "chores": visible_chores[:5],
        "due_chore_count": due.count(),
        "overdue_chore_count": due.filter(due_on__lt=today).count(),
        "open_chore_count": open_chores.count(),
        "to_buy_count": shopping.count(),
        "shopping_preview": shopping.select_related("claimed_by").order_by("created_at", "pk")[:4],
        "low_stock_count": supplies.count(),
        "upcoming": upcoming[:5],
        "today_event_count": sum(timezone.localtime(event.starts_at).date() <= today for event in upcoming),
        "pinned_notes": records_for(household, "notes").filter(pinned=True)[:3],
        "recent_chat": HouseholdMessage.objects.filter(household=household)
        .select_related("author").order_by("-created_at", "-pk")[:3],
        "member_count": members_for(household).filter(is_active=True).count(),
        "month_expenses": expenses.aggregate(total=Sum("amount"))["total"] or Decimal(0),
        "recent_expenses": expenses[:3],
        "handoffs": ChoreHandoff.objects.filter(task__household=household, recipient=request.user, status="pending",
                                                task__completed_at__isnull=True).select_related("task", "requested_by")
                                        .order_by("-created_at", "-pk")[:4],
        "coverage": AwayCoverage.objects.filter(household=household, recipient=request.user, status="pending",
                                                due_on__gte=today).select_related("chore", "requester")
                                        .order_by("due_on", "pk")[:4],
    })
    return render(request, "core/household_home.html", context)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def household_manage(request, pk):
    household = household_for(request.user, pk, owner=True)
    form = HouseholdForm(request.POST if request.method == "POST" else None, instance=household)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("household_manage", pk=pk)
    return members_page(request, household, form=form)


def members_page(request, household, *, form=None, share_url=None, issue_error=""):
    context = page_context(request, household, "members")
    context.update({
        "form": form or HouseholdForm(instance=household), "share_url": share_url,
        "issue_error": issue_error, "now": timezone.now(),
        "members": household.memberships.select_related("user").order_by("user__username", "pk"),
        "invites": household.invites.select_related("accepted_by")[:40],
        "can_issue": may_issue_credentials(request.user),
    })
    return render(request, "core/household_manage.html", context)


@login_required
@never_cache
@require_POST
def household_invite_create(request, pk):
    household = household_for(request.user, pk, owner=True)
    if not may_issue_credentials(request.user):
        raise Http404
    label = request.POST.get("label", "").strip()
    if len(label) > 100:
        return members_page(request, household, issue_error="Use a label of 100 characters or fewer.")
    raw, digest = make_credential()
    HouseholdInvite.objects.create(
        household=household, label=label, digest=digest, expires_at=timezone.now() + timedelta(days=7),
    )
    url = request.build_absolute_uri(reverse("household_join", args=[raw]))
    return members_page(request, household, share_url=url)


@login_required
@require_POST
def household_invite_revoke(request, pk, invite):
    household = household_for(request.user, pk, owner=True)
    if not household.invites.filter(pk=invite, accepted_at__isnull=True, revoked_at__isnull=True).update(
        revoked_at=timezone.now(),
    ):
        raise Http404
    return redirect("household_manage", pk=pk)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def household_join(request, token):
    digest = credential_digest(token)
    now = timezone.now()
    invite = get_object_or_404(HouseholdInvite.objects.select_related("household", "household__owner"),
                               digest=digest, revoked_at__isnull=True, expires_at__gt=now,
                               accepted_at__isnull=True, household__owner__is_active=True)
    household = invite.household
    if not may_issue_credentials(household.owner):
        raise Http404
    if request.user.pk == household.owner_id or household.memberships.filter(user=request.user).exists():
        return redirect("household_home", pk=household.pk)
    if request.method == "POST":
        used = HouseholdInvite.objects.filter(
            pk=invite.pk, accepted_at__isnull=True, revoked_at__isnull=True, expires_at__gt=now,
        ).update(accepted_by=request.user, accepted_at=now)
        if not used:
            raise Http404
        HouseholdMembership.objects.get_or_create(household=household, user=request.user)
        return redirect("household_home", pk=household.pk)
    response = render(request, "core/household_join.html", {"household": household})
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@login_required
@require_POST
@transaction.atomic
def household_remove_member(request, pk, member):
    household = household_for(request.user, pk, owner=True, lock=True)
    membership = get_object_or_404(household.memberships, pk=member)
    HouseholdTask.objects.filter(household=household, assignee_id=membership.user_id).update(assignee=None)
    membership.delete()
    return redirect("household_manage", pk=pk)


@login_required
@require_POST
@transaction.atomic
def household_leave(request, pk):
    household = household_for(request.user, pk, lock=True)
    membership = get_object_or_404(household.memberships, user=request.user)
    HouseholdTask.objects.filter(household=household, assignee=request.user).update(assignee=None)
    membership.delete()
    return redirect("household_list")


@login_required
@never_cache
@require_safe
def household_section(request, pk, section):
    household = household_for(request.user, pk)
    if section not in SECTIONS:
        raise Http404
    if request.method == "GET" and section in {"chores", "expenses"} and not getattr(request, "site_actor", None):
        post_household_due(household)
    records = records_for(household, section)
    context = page_context(request, household, section)
    today = timezone.localdate()
    if section == "schedule":
        if request.GET.get("range") != "all":
            records = records.filter(ends_at__gte=timezone.now())
        category = request.GET.get("category", "")
        if category in dict(SECTIONS[section].form._meta.model.CATEGORIES):
            records = records.filter(category=category)
        else:
            category = ""
        categories = SECTIONS[section].form._meta.model.CATEGORIES
        context["categories"] = categories
        context["category"] = category
        if request.GET.get("view") in {"week", "month"}:
            context["calendar"] = calendar_context(
                request, owner=household, occurrences_for=household_events, categories=categories,
            )
        elif request.GET.get("range") != "all":
            records = [event for event in household_events(household, today, today + timedelta(days=90), category)
                       if event.ends_at >= timezone.now()]
    if section == "chores":
        status = request.GET.get("status")
        if status in {"open", "done"}:
            records = records.filter(completed_at__isnull=status == "open")
        if request.GET.get("mine") == "1":
            records = records.filter(assignee=request.user)
    if section == "expenses":
        context["expense_total"] = records.aggregate(total=Sum("amount"))["total"] or 0
        context["payees"] = records.order_by().values("payer__username").annotate(total=Sum("amount")).order_by("-total")
    if section == "inventory":
        query = request.GET.get("q", "").strip()[:120]
        stock_filter = request.GET.get("stock", "")
        for term in query.split():
            records = records.filter(Q(name__icontains=term) | Q(location__icontains=term))
        if stock_filter == "low":
            records = records.filter(quantity__lte=F("reorder_at"))
        context.update({"inventory_query": query, "stock_filter": stock_filter})
    context.update({"spec": SECTIONS[section], "today": today,
                    "page": Paginator(records, 25).get_page(request.GET.get("page"))})
    return render(request, "core/household_section.html", context)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def household_record(request, pk, section, record_id=None):
    household = household_for(request.user, pk, lock=request.method == "POST")
    if section not in SECTIONS:
        raise Http404
    record = get_object_or_404(records_for(household, section), pk=record_id) if record_id is not None else None
    spec = SECTIONS[section]
    form = spec.form(
        request.POST if request.method == "POST" else None, instance=record, household=household,
        initial={"spent_on": timezone.localdate(), "payer": request.user.pk} if record is None and section == "expenses" else None,
    )
    if request.method == "POST" and form.is_valid():
        entry = form.save(commit=False)
        if record is None:
            entry.household = household
            entry.author = request.user
        entry.save()
        log_household(household.pk, request.user, section, "edit" if record_id else "add", entry)
        return redirect("household_section", pk=pk, section=section)
    return render(request, "core/household_record.html", {
        **page_context(request, household, section), "record": record, "form": form, "spec": spec,
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def household_record_delete(request, pk, section, record_id):
    household = household_for(request.user, pk, lock=request.method == "POST")
    if section not in SECTIONS:
        raise Http404
    entry = get_object_or_404(records_for(household, section), pk=record_id)
    if household.owner_id != request.user.pk and entry.author_id != request.user.pk:
        raise Http404
    if request.method == "POST":
        if section == "expenses" and entry.shares.exists():
            return HttpResponseBadRequest("Remove this expense’s split before deleting it.")
        log_household(household.pk, request.user, section, "delete", entry)
        entry.delete()
        return redirect("household_section", pk=pk, section=section)
    return render(request, "core/household_delete.html", {
        **page_context(request, household, section), "entry": entry,
    })


@login_required
@require_POST
@transaction.atomic
def household_task_status(request, pk, record_id):
    household = household_for(request.user, pk, lock=True)
    task = get_object_or_404(HouseholdTask, pk=record_id, household=household)
    action = request.POST.get("status")
    if action not in {"done", "reopen"}:
        return HttpResponseBadRequest("Choose complete or reopen.")
    if action == "done" and task.completed_at is None:
        task.completed_at = timezone.now()
        task.save(update_fields=["completed_at", "updated_at"])
        log_household(household.pk, request.user, "chores", "complete", task, revision=task.updated_at)
    elif action == "reopen" and task.completed_at is not None:
        task.completed_at = None
        task.save(update_fields=["completed_at", "updated_at"])
        log_household(household.pk, request.user, "chores", "reopen", task)
    destination = request.POST.get("return_to")
    if destination == "today":
        return redirect("today_page")
    if destination in {"overview", "overview_mine"}:
        overview = reverse("household_home", args=[pk])
        query = "?" + urlencode({"chores": "mine"}) if destination == "overview_mine" else ""
        return redirect(f"{overview}{query}#overview-chores")
    return redirect("household_section", pk=pk, section="chores")


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def household_chat(request, pk):
    household = household_for(request.user, pk, lock=request.method == "POST")
    form = ChatForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        message = form.save(commit=False)
        message.author = request.user
        message.household = household
        message.save()
        return redirect("household_chat", pk=pk)
    messages = HouseholdMessage.objects.filter(household=household).select_related("author").order_by("-created_at", "-pk")
    page = Paginator(messages, 30).get_page(request.GET.get("page"))
    return render(request, "core/household_chat.html", {
        **page_context(request, household, "chat"), "form": form, "page": page,
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def household_message_delete(request, pk, record_id):
    household = household_for(request.user, pk, lock=request.method == "POST")
    entry = get_object_or_404(HouseholdMessage, pk=record_id, household=household)
    if household.owner_id != request.user.pk and entry.author_id != request.user.pk:
        raise Http404
    if request.method == "POST":
        entry.delete()
        return redirect("household_chat", pk=pk)
    return render(request, "core/household_delete.html", {
        **page_context(request, household, "chat"), "entry": "this message",
    })
