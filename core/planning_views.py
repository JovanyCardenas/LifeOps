from decimal import Decimal
from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.utils import timezone

from .connected_records import RECORD_FORMS, RecordConflict, finance_values, record_data, records_for, save_record
from .models import ActivityEntry
from .meal_planning import requested_date


class FinanceEventForm(forms.Form):
    amount = forms.DecimalField(min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    date = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    note = forms.CharField(max_length=300, required=False)
    balance = forms.DecimalField(
        label="Confirmed new balance", min_value=0,
        max_digits=12, decimal_places=2, required=False,
        help_text="Leave blank to log the payment without changing the balance.",
    )
    revision = forms.CharField(widget=forms.HiddenInput)
    request_id = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, section, **kwargs):
        super().__init__(*args, **kwargs)
        if section == "budget":
            self.fields.pop("balance")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def finance_event(request, section, pk):
    if section not in ("budget", "debt"):
        raise Http404
    operation = "expense" if section == "budget" else "payment"
    record = get_object_or_404(records_for(request.user, section), pk=pk)
    before = record_data(section, record)
    form = FinanceEventForm(
        request.POST if request.method == "POST" else None, section=section,
        initial={
            "date": requested_date(request.GET.get("month")) if section == "budget" else timezone.localdate(),
            "revision": before["revision"], "request_id": uuid4(),
        },
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        previous = ActivityEntry.objects.filter(
            user=request.user, section=section, request_id=data["request_id"],
            action=operation, record_id=pk,
        ).exists()
        listing = reverse("module_list", kwargs={"module": section})
        if section == "budget":
            listing = f"{listing}?month={data['date'].replace(day=1).isoformat()}"
        if previous:
            return redirect(listing)
        if data["revision"] != before["revision"]:
            form.add_error(None, "This record changed. Reload this page before trying again.")
        else:
            supplied = {"amount": str(data["amount"]), "date": data["date"].isoformat(), "note": data["note"]}
            if data.get("balance") is not None:
                supplied["balance"] = str(data["balance"])
            values, event = finance_values(section, operation, before, supplied)
            fields = RECORD_FORMS[section].base_fields
            model_form = RECORD_FORMS[section](
                {**{field: before[field] for field in fields}, **values}, instance=record,
            )
            if model_form.is_valid():
                try:
                    save_record(
                        user=request.user, section=section, record=model_form.save(commit=False),
                        before=before, action=operation, event=event, request_id=data["request_id"],
                    )
                except (RecordConflict, ValidationError) as error:
                    form.add_error(None, str(error))
                else:
                    return redirect(listing)
            else:
                for errors in model_form.errors.values():
                    for error in errors:
                        form.add_error(None, error)
    return render(request, "core/finance_event.html", {
        "form": form, "record": record, "section": section, "operation": operation,
    })

