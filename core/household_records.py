from dataclasses import dataclass


from django import forms
from django.db.models import F
from django.utils import timezone

from .forms import DateInput, DateTimeInput, DT
from .household_access import members_for
from .schedule_occurrences import expand_occurrences
from .household_models import (
    HouseholdEvent, HouseholdExpense, HouseholdItem, HouseholdMessage, HouseholdNote, HouseholdTask,
)


class HouseholdRecordForm(forms.ModelForm):
    def __init__(self, *args, household, **kwargs):
        super().__init__(*args, **kwargs)
        if getattr(self.instance, "generated", False):
            self.fields.pop("repeat_frequency", None)
            self.fields.pop("repeat_until", None)
        for field in ("assignee", "payer"):
            if field in self.fields:
                original = getattr(self.instance, f"{field}_id", None)
                self.fields[field].queryset = members_for(household, include_user=original)
        for field in ("starts_at", "ends_at"):
            if field in self.fields:
                self.fields[field].input_formats = [DT]


    def clean(self):
        data = super().clean()
        if "repeat_frequency" not in self.fields:
            return data
        frequency = data["repeat_frequency"] = data.get("repeat_frequency") or "none"
        if frequency == "none":
            data["repeat_until"] = None
        else:
            start = data.get("due_on") or data.get("spent_on")
            if data.get("starts_at"):
                start = timezone.localtime(data["starts_at"]).date()
            end = data.get("repeat_until")
            if not start:
                field = "starts_at" if self._meta.model is HouseholdEvent else (
                    "spent_on" if self._meta.model is HouseholdExpense else "due_on"
                )
                self.add_error(field, "Choose a first date for the repeating entry.")
            elif end and end < start:
                self.add_error("repeat_until", "The end date must be on or after the first occurrence.")
            elif self._meta.model is HouseholdEvent and (not end or (end - start).days > 730):
                self.add_error("repeat_until", "Choose an end date within two years of the first event.")
        return data


class TaskForm(HouseholdRecordForm):
    class Meta:
        model = HouseholdTask
        fields = ["title", "notes", "assignee", "due_on", "repeat_frequency", "repeat_until"]
        widgets = {"due_on": DateInput(format="%Y-%m-%d"), "repeat_until": DateInput(format="%Y-%m-%d"), "notes": forms.Textarea(attrs={"rows": 4})}


class EventForm(HouseholdRecordForm):
    class Meta:
        model = HouseholdEvent
        fields = ["title", "category", "starts_at", "ends_at", "location", "notes", "repeat_frequency", "repeat_until"]
        widgets = {
            "starts_at": DateTimeInput(format=DT), "ends_at": DateTimeInput(format=DT),
            "repeat_until": DateInput(format="%Y-%m-%d"),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        data = super().clean()
        start, end = data.get("starts_at"), data.get("ends_at")
        if start and end and end < start:
            self.add_error("ends_at", "The event must end at or after its start.")
        if start and end and data.get("repeat_frequency", "none") != "none":
            if (timezone.localtime(end).date() - timezone.localtime(start).date()).days > 1:
                self.add_error("ends_at", "A repeating event can run into the following day only.")
        if start and end and (end - start).days > 366:
            self.add_error("ends_at", "Choose an event duration of up to one year.")
        return data


class NoteForm(HouseholdRecordForm):
    class Meta:
        model = HouseholdNote
        fields = ["title", "body", "pinned"]
        widgets = {"body": forms.Textarea(attrs={"rows": 6})}


class ExpenseForm(HouseholdRecordForm):
    class Meta:
        model = HouseholdExpense
        fields = ["title", "amount", "spent_on", "payer", "notes", "repeat_frequency", "repeat_until"]
        widgets = {"spent_on": DateInput(format="%Y-%m-%d"), "repeat_until": DateInput(format="%Y-%m-%d"), "notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["payer"].required = True
        if self.instance.pk and self.instance.shares.exists():
            self.fields["amount"].disabled = True
            self.fields["payer"].disabled = True
            self.fields["amount"].help_text = "Remove the split before changing the amount or payer."


class ItemForm(HouseholdRecordForm):
    class Meta:
        model = HouseholdItem
        fields = ["name", "quantity", "unit", "location", "reorder_at", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}


class ChatForm(forms.ModelForm):
    class Meta:
        model = HouseholdMessage
        fields = ["body"]
        labels = {"body": "Message"}
        widgets = {"body": forms.Textarea(attrs={"rows": 3, "placeholder": "Leave a message for your household"})}


@dataclass(frozen=True)
class Section:
    label: str
    add: str
    form: type
    order: tuple
    api_fields: tuple


SECTIONS = {
    "chores": Section("Chores", "Add chore", TaskForm, (F("completed_at").asc(nulls_first=True), F("due_on").asc(nulls_last=True), "-pk"),
                      ("id", "title", "notes", "assignee__username", "due_on", "completed_at", "repeat_frequency", "repeat_until")),
    "schedule": Section("Schedule", "Add event", EventForm, ("starts_at", "pk"),
                        ("id", "title", "category", "starts_at", "ends_at", "location", "notes", "repeat_frequency", "repeat_until")),
    "notes": Section("Notes", "Add note", NoteForm, ("-pinned", "-updated_at", "-pk"),
                     ("id", "title", "body", "pinned", "updated_at")),
    "expenses": Section("Expenses", "Record expense", ExpenseForm, ("-spent_on", "-pk"),
                        ("id", "title", "amount", "spent_on", "payer__username", "notes", "repeat_frequency", "repeat_until")),
    "inventory": Section("Household inventory", "Add item", ItemForm, ("name", "pk"),
                         ("id", "name", "quantity", "unit", "reorder_at", "location", "notes")),
}


def records_for(household, section):
    spec = SECTIONS[section]
    records = spec.form._meta.model.objects.filter(household=household).order_by(*spec.order)
    if section == "chores":
        return records.select_related("assignee")
    if section == "expenses":
        return records.select_related("payer")
    return records


def household_events(household, first_day, last_day, category=""):
    return expand_occurrences(
        HouseholdEvent.objects.filter(household=household), first_day, last_day, category,
    )
