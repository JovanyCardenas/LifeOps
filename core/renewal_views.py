from datetime import timedelta
from pathlib import PurePath

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .addon_models import PersonalRenewal, RenewalDocument, RenewalHistory
from .household_handbook import checklist_from_text
from .household_recurrence import advance
from .maintenance_views import DocumentForm


class RenewalForm(forms.ModelForm):
    lead_days = forms.IntegerField(label="Remind me this many days ahead", min_value=0, max_value=365, initial=30)
    checklist = forms.CharField(label="Renewal steps", required=False, max_length=6500, widget=forms.Textarea(attrs={"rows": 4}),
                                help_text="Enter one step per line.")

    class Meta:
        model = PersonalRenewal
        fields = ["title", "kind", "due_on", "cancel_by", "lead_days", "repeat", "notes"]
        labels = {"due_on": "Expiration or renewal date", "cancel_by": "Cancel by"}
        widgets = {"due_on": forms.DateInput(attrs={"type": "date"}), "cancel_by": forms.DateInput(attrs={"type": "date"}),
                   "notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["checklist"] = "\n".join(line["text"] for line in self.instance.steps)

    def clean(self):
        data = super().clean()
        due, cancel = data.get("due_on"), data.get("cancel_by")
        if due and not 1900 <= due.year <= 9998:
            self.add_error("due_on", "Choose a date between 1900 and 9998.")
        if cancel and due and (cancel > due or (due - cancel).days > 366):
            self.add_error("cancel_by", "Choose a cancellation date within one year before renewal.")
        return data

    def clean_checklist(self):
        return checklist_from_text(self.cleaned_data["checklist"], self.instance.steps)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def renewal_page(request, pk=None):
    records = PersonalRenewal.objects.filter(user=request.user)
    renewal = get_object_or_404(records.select_for_update(), pk=pk) if pk is not None else None
    action = request.POST.get("action")
    prior_date = renewal.due_on if renewal else None
    form = RenewalForm(request.POST if action == "save" else None, instance=renewal)
    upload = DocumentForm({"kind": "receipt"}, request.FILES) if action == "upload" else DocumentForm(initial={"kind": "receipt"})
    if action == "save" and form.is_valid():
        row = form.save(commit=False)
        row.user = request.user
        row.steps = form.cleaned_data["checklist"]
        if row.due_on != prior_date or not row.repeat_anchor:
            row.repeat_anchor = row.due_on
        row.save()
        messages.success(request, "Renewal saved.")
        return redirect("renewal_detail", pk=row.pk)
    if action in {"renewed", "cancelled", "reopen", "toggle", "upload"} and not renewal:
        raise Http404
    if action == "reopen":
        renewal.closed_at = None
        renewal.save(update_fields=["closed_at"])
        return redirect("renewal_detail", pk=pk)
    if action in {"renewed", "cancelled"}:
        if renewal.closed_at or request.POST.get("due") != renewal.due_on.isoformat():
            return HttpResponseBadRequest("This renewal changed. Reload it and try again.")
        RenewalHistory.objects.create(renewal=renewal, due_on=renewal.due_on, outcome=action,
                                      notes=request.POST.get("notes", "").strip()[:500])
        if action == "renewed" and renewal.repeat != "none":
            old_due = renewal.due_on
            renewal.repeat_anchor = renewal.repeat_anchor or old_due
            renewal.due_on = advance(old_due, renewal.repeat_anchor, renewal.repeat)
            if renewal.cancel_by:
                renewal.cancel_by = renewal.due_on - (old_due - renewal.cancel_by)
            renewal.steps = [{"text": step["text"], "done": False} for step in renewal.steps]
        else:
            renewal.closed_at = timezone.now()
        renewal.save()
        messages.success(request, "Renewal outcome recorded.")
        return redirect("renewal_detail", pk=pk)
    if action == "toggle":
        index = request.POST.get("index", "")
        if (not index.isascii() or not index.isdecimal() or len(index) > 2 or int(index) >= len(renewal.steps)
                or renewal.steps[int(index)]["text"] != request.POST.get("step")):
            return HttpResponseBadRequest("The checklist changed. Reload the page.")
        renewal.steps[int(index)]["done"] = request.POST.get("done") == "yes"
        renewal.save(update_fields=["steps"])
        return redirect("renewal_detail", pk=pk)
    if action == "upload" and upload.is_valid():
        if renewal.documents.count() >= 12:
            upload.add_error("file", "You can attach up to 12 documents to a renewal.")
        else:
            file = upload.cleaned_data["file"]
            renewal.documents.create(filename=PurePath(file.name).name[-150:], content=file.read())
            return redirect("renewal_detail", pk=pk)
    show_closed = request.GET.get("view") == "closed"
    rows = records.filter(closed_at__isnull=not show_closed).order_by("due_on", "pk")
    return render(request, "core/renewals.html", {
        "rows": Paginator(rows, 25).get_page(request.GET.get("page")), "show_closed": show_closed,
        "form": form, "renewal": renewal, "upload": upload, "today": timezone.localdate(),
        "history": renewal.history.order_by("-recorded_at", "-pk")[:30] if renewal else [],
        "docs": renewal.documents.defer("content").order_by("-created_at", "-pk") if renewal else [],
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def renewal_document(request, pk, document_id):
    doc = get_object_or_404(RenewalDocument, renewal__user=request.user, renewal_id=pk, pk=document_id)
    if request.method == "POST":
        if request.POST.get("action") != "remove":
            raise Http404
        doc.delete()
        return redirect("renewal_detail", pk=pk)
    return HttpResponse(bytes(doc.content), content_type="application/octet-stream", headers={
        "Content-Disposition": content_disposition_header(True, doc.filename),
        "X-Content-Type-Options": "nosniff",
    })
