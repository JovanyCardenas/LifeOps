from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .household_activity import log_household
from .household_access import household_for, members_for
from .household_models import HouseholdTask
from .household_views import page_context
from .workflow_models import ChoreHandoff, ChoreRotation


class RotationForm(forms.Form):
    usernames = forms.CharField(label="Rotation order", required=False, max_length=3000,
                                help_text="Enter usernames separated by commas, in the order each person should take a turn.")


class HandoffForm(forms.Form):
    recipient = forms.ModelChoiceField(queryset=None)
    note = forms.CharField(required=False, max_length=240)


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def chore_workflow(request, pk, record_id):
    household = household_for(request.user, pk, lock=request.method == "POST")
    task = get_object_or_404(HouseholdTask, household=household, pk=record_id)
    members = members_for(household).filter(is_active=True)
    names = dict(members.values_list("username", "pk"))
    can_rotate = (
        not task.generated and task.repeat_frequency not in ("", "none")
        and request.user.pk in {task.author_id, household.owner_id}
    )
    can_request = task.completed_at is None and request.user.pk in {task.assignee_id, household.owner_id}
    action = request.POST.get("action")
    rotation = RotationForm(
        request.POST if request.method == "POST" and action == "rotation" else None,
        initial={"usernames": ", ".join(task.rotation.values_list("member__username", flat=True))},
    )
    handoff = HandoffForm(request.POST if request.method == "POST" and action == "request" else None)
    handoff.fields["recipient"].queryset = members.exclude(pk__in=[pk for pk in (task.assignee_id, request.user.pk) if pk])
    if request.method == "POST" and action == "rotation":
        if not can_rotate:
            raise Http404
        if rotation.is_valid():
            ordered = [name.strip() for name in rotation.cleaned_data["usernames"].split(",") if name.strip()]
            if any(name not in names for name in ordered) or len(set(ordered)) != len(ordered):
                rotation.add_error("usernames", "Use each household member’s current username at most once.")
            else:
                task.rotation.all().delete()
                roster = [names[name] for name in ordered]
                ChoreRotation.objects.bulk_create(
                    ChoreRotation(task=task, member_id=member, position=index) for index, member in enumerate(roster)
                )
                if roster:
                    if task.assignee_id not in roster and not task.completed_at:
                        task.assignee_id = roster[0]
                    task.rotation_cursor = roster.index(task.assignee_id) if task.assignee_id in roster else len(roster) - 1
                else:
                    task.rotation_cursor = 0
                task.save(update_fields=["assignee", "rotation_cursor"])
                messages.success(request, "Rotation saved.")
                return redirect("household_chore_workflow", pk=pk, record_id=record_id)
    elif request.method == "POST" and action == "request":
        if not can_request:
            raise Http404
        if handoff.is_valid():
            if task.handoffs.filter(status="pending").exists():
                handoff.add_error(None, "There is already a pending handoff for this chore.")
            else:
                task.handoffs.create(requested_by=request.user, original_assignee_id=task.assignee_id,
                                     **handoff.cleaned_data)
                messages.success(request, "Handoff requested.")
                return redirect("household_chore_workflow", pk=pk, record_id=record_id)
    roster = list(task.rotation.filter(member__is_active=True, member_id__in=names.values())
                  .select_related("member"))
    next_member = roster[(task.rotation_cursor + 1) % len(roster)].member if roster else None
    requests = task.handoffs.select_related("requested_by", "recipient").order_by("-created_at", "-pk")
    return render(request, "core/household_chore_workflow.html", {
        **page_context(request, household, "chores"), "task": task, "members": names,
        "rotation": rotation, "handoff": handoff, "can_rotate": can_rotate, "can_request": can_request,
        "roster": roster, "next_member": next_member,
        "pending": requests.filter(status="pending").first(),
        "history": requests.exclude(status="pending")[:20],
    })


@login_required
@require_POST
@transaction.atomic
def respond_handoff(request, pk, record_id, handoff_id):
    household = household_for(request.user, pk, lock=True)
    handoff = get_object_or_404(ChoreHandoff.objects.select_related("task"), pk=handoff_id,
                                task_id=record_id, task__household=household, status="pending")
    action = request.POST.get("action")
    if action == "cancel" and request.user.pk in {handoff.requested_by_id, household.owner_id}:
        handoff.status = "cancelled"
    elif action in {"accept", "decline"} and request.user.pk == handoff.recipient_id:
        task = handoff.task
        if action == "decline":
            handoff.status = "declined"
        elif task.completed_at or task.assignee_id != handoff.original_assignee_id:
            handoff.status = "expired"
        else:
            task.assignee_id = handoff.recipient_id
            task.save(update_fields=["assignee", "updated_at"])
            handoff.status = "accepted"
            log_household(household.pk, request.user, "chores", "handoff", task)
    else:
        raise Http404
    handoff.save(update_fields=["status"])
    if handoff.status == "expired":
        messages.warning(request, "The chore changed before this request could be accepted.")
    else:
        messages.success(request, f"Handoff {handoff.status}.")
    return redirect("household_chore_workflow", pk=pk, record_id=record_id)
