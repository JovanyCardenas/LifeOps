from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import PurePath
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.http import HttpResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .connected_records import RecordConflict, finance_values, record_data, save_record
from .household_activity import log_household
from .household_models import HouseholdExpense, HouseholdNote, HouseholdTask
from .household_records import household_events
from .household_recurrence import post_household_due
from .maintenance_views import DocumentForm
from .models import CapturedReceipt, BudgetCategory, Habit, HabitCheckIn, MealPlan, RecurringExpense, Requirement
from .reminders import reminder_entries, visible_households
from .schedule_occurrences import schedule_occurrences
from .workflow_models import PersonalNote, ShoppingItem


class CaptureForm(forms.Form):
    kind = forms.ChoiceField(
        choices=[("task", "Task or chore"), ("note", "Note"), ("expense", "Expense"),
                 ("grocery", "Grocery item"), ("receipt", "Receipt"), ("recipe", "Recipe link")],
        widget=forms.RadioSelect, initial="task",
    )
    household = forms.ModelChoiceField(queryset=None, required=False, empty_label="Personal")
    title = forms.CharField(max_length=160)
    notes = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))
    amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"), required=False)
    category = forms.ModelChoiceField(queryset=None, required=False, label="Personal budget category")
    quantity = forms.DecimalField(min_value=Decimal("0.01"), max_digits=9, decimal_places=2, required=False)
    unit = forms.CharField(max_length=32, required=False)
    receipt = forms.FileField(required=False, help_text="PDF, JPEG or PNG, up to 4 MB.")
    recipe_url = forms.URLField(required=False, assume_scheme="https")

    def __init__(self, request, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["household"].queryset = visible_households(request)
        self.fields["category"].queryset = BudgetCategory.objects.filter(user=request.user).order_by("name")

    def clean(self):
        data = super().clean()
        if data.get("kind") == "expense":
            if data.get("amount") is None:
                self.add_error("amount", "Enter an expense amount.")
            if not data.get("household") and not data.get("category"):
                self.add_error("category", "Choose a personal budget category.")
        if data.get("kind") == "receipt":
            validator = DocumentForm({"kind": "receipt"}, {"file": data.get("receipt")})
            if not validator.is_valid():
                self.add_error("receipt", validator.errors["file"])
            elif data.get("household"):
                self.add_error("household", "Attach a shared receipt from the household expense.")
        if data.get("kind") == "recipe":
            if not data.get("recipe_url"):
                self.add_error("recipe_url", "Enter a recipe link.")
            if data.get("household"):
                self.add_error("household", "The recipe library is personal.")
        return data


def save_capture(request, data, today):
    user, household = request.user, data["household"]
    if household:
        household = visible_households(request).select_for_update().get(pk=household.pk)
    title, notes = data["title"], data["notes"]
    if data["kind"] == "grocery":
        ShoppingItem.objects.create(household=household, user=None if household else user, name=title,
                                    quantity=data["quantity"] or Decimal(1), unit=data["unit"] or "count")
    elif data["kind"] == "receipt":
        if CapturedReceipt.objects.filter(user=user).count() >= 100:
            raise ValidationError("Receipt storage is full.")
        file = data["receipt"]
        CapturedReceipt.objects.create(user=user, title=title, filename=PurePath(file.name).name[-150:], content=file.read())
    elif data["kind"] == "task":
        if household:
            entry = HouseholdTask.objects.create(household=household, author=user, title=title, notes=notes, due_on=today,
                                         assignee=user)
            log_household(household.pk, user, "chores", "add", entry)
        else:
            save_record(user=user, section="requirements", record=Requirement(
                title=title, notes=notes, due_at=timezone.make_aware(datetime.combine(today, time(23, 59))),
            ))
    elif data["kind"] == "note":
        if household:
            entry = HouseholdNote.objects.create(household=household, author=user, title=title, body=notes or title)
            log_household(household.pk, user, "notes", "add", entry)
        else:
            PersonalNote.objects.create(user=user, title=title, body=notes)
    elif household:
        entry = HouseholdExpense.objects.create(household=household, author=user, payer=user, title=title, notes=notes,
                                       amount=data["amount"], spent_on=today)
        log_household(household.pk, user, "expenses", "add", entry)
    else:
        category = BudgetCategory.objects.select_for_update().get(user=user, pk=data["category"].pk)
        before = record_data("budget", category)
        values, event = finance_values("budget", "expense", before, {
            "date": today.isoformat(), "amount": str(data["amount"]), "note": f"{title} · {notes}"[:300],
        })
        category.current_spend = values["current_spend"]
        category.full_clean()
        save_record(user=user, section="budget", record=category, before=before, action="expense", event=event)


@login_required
@require_http_methods(["GET", "POST"])
def today_page(request):
    today = timezone.localdate()
    kind = request.GET.get("capture")
    initial = {"kind": kind, "title": request.GET.get("title") or "Shared recipe",
               "recipe_url": request.GET.get("url", "")} if kind == "recipe" else (
        {"kind": kind} if kind in {"receipt", "grocery", "task"} else {})
    form = CaptureForm(request, request.POST if request.method == "POST" else None,
                       request.FILES if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["kind"] == "recipe":
            return redirect(reverse("recipe_import") + "?" + urlencode({"source_url": form.cleaned_data["recipe_url"]}))
        try:
            with transaction.atomic():
                save_capture(request, form.cleaned_data, today)
        except (ValidationError, RecordConflict, ObjectDoesNotExist):
            form.add_error(None, "Could not save this entry. Check the amount or reload and try again.")
        else:
            messages.success(request, f"Saved {form.cleaned_data['title']}.")
            return redirect("today_page")
    scopes = list(visible_households(request))
    if request.method == "GET" and not getattr(request, "site_actor", None):
        for household in scopes:
            post_household_due(household)
    events = [{"record": item, "household": None} for item in schedule_occurrences(request.user, today, today)]
    for household in scopes:
        events.extend({"record": item, "household": household} for item in household_events(household, today, today))
    events.sort(key=lambda entry: entry["record"].starts_at.timestamp())
    reminders = [entry for entry in reminder_entries(request) if not entry["read"]]
    checked = HabitCheckIn.objects.filter(habit__user=request.user, date=today)
    habits = Habit.objects.filter(user=request.user)
    due_tasks = Requirement.objects.filter(user=request.user, completed=False, due_at__date__lte=today)
    due_chores = HouseholdTask.objects.filter(household__in=scopes, assignee=request.user, completed_at__isnull=True,
                                             due_on__lte=today)
    notes = PersonalNote.objects.filter(user=request.user).order_by("-created_at", "-pk")
    meals = MealPlan.objects.filter(user=request.user, meal_date=today).order_by("meal_date", "pk")
    meal_order = {key: index for index, (key, _) in enumerate(MealPlan.MEAL_TYPES)}
    return render(request, "core/today.html", {
        "today": today, "now": timezone.now(), "capture": form, "events": events,
        "tasks": due_tasks.order_by("due_at", "pk")[:8],
        "chores": due_chores.select_related("household").order_by("due_on", "pk")[:8],
        "due_count": due_tasks.count() + due_chores.count(),
        "meals": sorted(meals, key=lambda meal: meal_order.get(meal.meal_type, len(meal_order))),
        "habits": habits.exclude(pk__in=checked.values("habit_id")).order_by("name", "pk")[:8],
        "habit_total": habits.count(), "habit_done": checked.count(),
        "bills": RecurringExpense.objects.filter(category__user=request.user, active=True, next_due__lte=today + timedelta(days=7))[:8],
        "notes": notes[:8],
        "receipts": CapturedReceipt.objects.filter(user=request.user).defer("content").order_by("-created_at", "-pk")[:10],
        "reminder_count": len(reminders),
    })


@login_required
@require_POST
def remove_quick_note(request, pk):
    PersonalNote.objects.filter(user=request.user, pk=pk).delete()
    return redirect("today_page")


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def quick_receipt(request, pk):
    receipt = get_object_or_404(CapturedReceipt, user=request.user, pk=pk)
    if request.method == "POST":
        if request.POST.get("action") != "delete":
            raise Http404
        receipt.delete()
        return redirect("today_page")
    return HttpResponse(bytes(receipt.content), content_type="application/octet-stream", headers={
        "Content-Disposition": content_disposition_header(True, receipt.filename),
        "X-Content-Type-Options": "nosniff",
    })
