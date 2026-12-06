from decimal import Decimal

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import BudgetCategory, RecurringExpense


class RecurringExpenseForm(forms.ModelForm):
    amount = forms.DecimalField(min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    original_due = forms.DateField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = RecurringExpense
        fields = ["name", "category", "amount", "frequency", "next_due", "active"]
        labels = {"next_due": "Next charge date"}
        widgets = {"next_due": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}
        help_texts = {
            "next_due": "Past dates catch up through today. Choose a future date if earlier charges were already recorded.",
            "active": "Pause to stop posting. If you resume, charges catch up from the next charge date.",
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = BudgetCategory.objects.filter(user=user).order_by("name")
        self.initial["original_due"] = self.instance.next_due

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk and cleaned.get("original_due") != self.initial["original_due"]:
            raise forms.ValidationError("The next charge date changed. Reload before editing this expense.")
        return cleaned

    def clean_next_due(self):
        value = self.cleaned_data["next_due"]
        if not 1900 <= value.year <= 9998:
            raise forms.ValidationError("Choose a date from 1900 through 9998.")
        return value


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def recurring_expense_editor(request, pk=None):
    rule = None
    if pk is not None:
        rules = RecurringExpense.objects.filter(category__user=request.user)
        if request.method == "POST":
            rules = rules.select_for_update()
        rule = get_object_or_404(rules, pk=pk)
    form = RecurringExpenseForm(
        request.POST if request.method == "POST" else None, user=request.user, instance=rule,
        initial={"next_due": timezone.localdate()} if rule is None else None,
    )
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        if rule is None or "next_due" in form.changed_data:
            record.anchor_day = record.next_due.day
        record.save()
        return redirect("module_list", module="budget")
    return render(request, "core/recurring_expense_form.html", {"form": form, "rule": rule})
