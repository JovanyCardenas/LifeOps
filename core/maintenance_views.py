from datetime import timedelta
from pathlib import PurePath

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .household_access import household_for
from .household_models import HouseholdExpense, HouseholdItem
from .household_views import page_context
from .maintenance_models import InventoryWarranty, MaintenancePlan, MaintenanceService, PrivateDocument
from .models import InventoryItem


class DocumentForm(forms.Form):
    kind = forms.ChoiceField(choices=PrivateDocument._meta.get_field("kind").choices)
    file = forms.FileField(help_text="PDF, JPEG or PNG, up to 4 MB.")

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 4 * 1024 * 1024:
            raise forms.ValidationError("Choose a file up to 4 MB.")
        header = file.read(8)
        file.seek(0)
        signatures = {
            ".pdf": b"%PDF-", ".png": bytes.fromhex("89504e470d0a1a0a"),
            ".jpg": bytes.fromhex("ffd8ff"), ".jpeg": bytes.fromhex("ffd8ff"),
        }
        signature = signatures.get(PurePath(file.name).suffix.lower())
        if not signature or not header.startswith(signature):
            raise forms.ValidationError("Choose a PDF, JPEG or PNG.")
        return file


class WarrantyForm(forms.ModelForm):
    class Meta:
        model = InventoryWarranty
        fields = ["expires_on", "provider", "notes"]
        widgets = {"expires_on": forms.DateInput(attrs={"type": "date"}), "notes": forms.Textarea(attrs={"rows": 2})}


class PlanForm(forms.ModelForm):
    due_on = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    interval_days = forms.IntegerField(label="Repeat every (days)", min_value=0, max_value=3650,
                                       initial=0, help_text="Enter 0 for a one-time task.")

    class Meta:
        model = MaintenancePlan
        fields = ["title", "due_on", "interval_days", "notes"]
        widgets = {"due_on": forms.DateInput(attrs={"type": "date"}), "notes": forms.Textarea(attrs={"rows": 2})}


class ServiceForm(forms.Form):
    notes = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def item_care(request, item_id, pk=None, expense=False, document_id=None):
    household = None
    if pk is None:
        item = get_object_or_404(InventoryItem, user=request.user, archived=False, is_food=False, pk=item_id)
        scope = {"personal_item": item}
        page_url = reverse("inventory_care", args=[item_id])
        download_route = "inventory_care_document"
        download_args = [item_id]
        back = reverse("module_list", args=["inventory"])
    else:
        household = household_for(request.user, pk, lock=request.method == "POST")
        item = get_object_or_404(HouseholdExpense if expense else HouseholdItem, household=household, pk=item_id)
        scope = {"expense" if expense else "shared_item": item}
        page_url = reverse("household_expense_documents" if expense else "household_item_care", args=[pk, item_id])
        download_route = "household_expense_document" if expense else "household_item_care_document"
        download_args = [pk, item_id]
        back = reverse("household_reconciliation", args=[pk]) if expense else reverse("household_section", args=[pk, "inventory"])

    documents = PrivateDocument.objects.filter(**scope)
    action = request.POST.get("action")
    can_manage = household is None or request.user.pk in {household.owner_id, item.author_id, getattr(item, "payer_id", None)}
    if document_id is not None:
        document = get_object_or_404(documents, pk=document_id)
        if request.method == "POST":
            if action != "delete" or not (can_manage or document.uploader_id == request.user.pk):
                raise Http404
            document.delete()
            return redirect(page_url)
        response = HttpResponse(bytes(document.content), content_type="application/octet-stream")
        response.headers["Content-Disposition"] = content_disposition_header(True, document.filename)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    upload = DocumentForm(request.POST if action == "upload" else None, request.FILES if action == "upload" else None)
    if expense:
        upload.fields["kind"].choices = [("receipt", "Receipt")]
    if action == "upload" and upload.is_valid():
        if documents.count() >= 12:
            upload.add_error("file", "This record already has 12 documents.")
        else:
            file = upload.cleaned_data["file"]
            PrivateDocument.objects.create(**scope, uploader=request.user, kind=upload.cleaned_data["kind"],
                                           filename=PurePath(file.name).name[-150:], content=file.read())
            messages.success(request, "Document attached.")
            return redirect(page_url)

    warranty = plan = service = None
    plans = []
    if not expense:
        warranty = WarrantyForm(request.POST if action == "warranty" else None,
                                instance=InventoryWarranty.objects.filter(**scope).first())
        plan_id = request.POST.get("plan", "")
        scoped_plans = MaintenancePlan.objects.filter(**scope)
        selected = get_object_or_404(scoped_plans.select_for_update(), pk=plan_id if plan_id.isdecimal() else None) if action in {"reschedule", "pause"} else None
        plan = PlanForm(request.POST if action in {"plan", "reschedule"} else None, instance=selected)
        if action == "pause":
            selected.due_on = None
            selected.save(update_fields=["due_on"])
            return redirect(page_url)
        service = ServiceForm(request.POST if action == "complete" else None)
        plans = MaintenancePlan.objects.filter(**scope).prefetch_related("services__performed_by").order_by("due_on", "pk")
        if action == "warranty" and warranty.is_valid():
            record = warranty.save(commit=False)
            for field, value in scope.items():
                setattr(record, field, value)
            record.save()
            return redirect(page_url)
        if action in {"plan", "reschedule"} and plan.is_valid():
            record = plan.save(commit=False)
            for field, value in scope.items():
                setattr(record, field, value)
            record.save()
            return redirect(page_url)
        if action == "complete" and service.is_valid():
            record = get_object_or_404(plans.select_for_update(), pk=request.POST.get("plan", "") if request.POST.get("plan", "").isdecimal() else None)
            if record.due_on is None or record.due_on.isoformat() != request.POST.get("due"):
                service.add_error(None, "This schedule changed. Reload and try again.")
            else:
                today = timezone.localdate()
                MaintenanceService.objects.create(plan=record, performed_by=request.user, performed_on=today,
                                                   notes=service.cleaned_data["notes"])
                record.due_on = today + timedelta(days=record.interval_days) if record.interval_days else None
                record.save(update_fields=["due_on"])
                return redirect(page_url)
    return render(request, "core/item_care.html", {
        **(page_context(request, household, "expenses" if expense else "inventory") if household else {}),
        "item": item, "expense": expense, "back": back, "upload": upload, "warranty": warranty,
        "plan": plan, "plans": plans, "service": service, "editing_plan": plan.instance if plan and plan.instance.pk else None,
        "documents": [{"document": doc, "url": reverse(download_route, args=[*download_args, doc.pk]),
                       "can_remove": can_manage or doc.uploader_id == request.user.pk}
                      for doc in documents.defer("content").order_by("-created_at")],
    })
