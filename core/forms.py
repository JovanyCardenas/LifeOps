from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone
from .models import *

DT='%Y-%m-%dT%H:%M'
class DateTimeInput(forms.DateTimeInput): input_type='datetime-local'
class DateInput(forms.DateInput): input_type='date'

class StyledModelForm(forms.ModelForm):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        for f in self.fields.values():
            f.widget.attrs.setdefault('class','form-control')

class ScheduleEventForm(StyledModelForm):
    class Meta:
        model=ScheduleEvent; exclude=['user']; widgets={'starts_at':DateTimeInput(format=DT),'ends_at':DateTimeInput(format=DT)}
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ("starts_at", "ends_at"):
            self.fields[field].input_formats = [DT]
        self.fields["repeat_until"].widget = DateInput(format="%Y-%m-%d")
        self.fields["repeat_until"].help_text = "Last day the event can repeat. Required for repeating events."

    def clean(self):
        data = super().clean()
        start = data.get("starts_at")
        end = data.get("ends_at")
        if start and end and end < start:
            self.add_error("ends_at", "The end must be at or after the start.")
        if data.get("repeat_frequency", "none") == "none":
            data["repeat_until"] = None
        elif start:
            if end and (timezone.localtime(end).date() - timezone.localtime(start).date()).days > 1:
                self.add_error("ends_at", "A repeating event can run into the following day only.")
            until = data.get("repeat_until")
            first_day = timezone.localtime(start).date()
            if not until or not 0 <= (until - first_day).days <= 730:
                self.add_error("repeat_until", "Choose an end date within two years of the first event.")
        return data

class RequirementForm(StyledModelForm):
    priority = forms.TypedChoiceField(
        choices=Requirement.PRIORITIES, coerce=int, required=False, initial=2,
    )

    class Meta:
        model = Requirement
        fields = ["title", "category", "priority", "due_at", "notes", "completed"]
        widgets = {"due_at": DateTimeInput(format=DT), "notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["due_at"].input_formats = [DT]

    def clean_priority(self):
        return self.cleaned_data["priority"] or self.instance.priority

class HabitForm(StyledModelForm):
    class Meta: model=Habit; exclude=['user']
class BudgetCategoryForm(StyledModelForm):
    class Meta: model=BudgetCategory; exclude=['user']
class DebtForm(StyledModelForm):
    class Meta: model=Debt; exclude=['user']
class MealPlanForm(StyledModelForm):
    class Meta:
        model = MealPlan
        fields = ("meal_date", "meal_type", "recipe", "recipe_name", "servings", *NUTRITION_FIELDS)
        labels = {
            "recipe_name": "Meal name", "recipe": "Saved recipe",
            "protein_grams": "Protein (g)", "carbohydrate_grams": "Carbs (g)",
            "fat_grams": "Fat (g)",
        }
        widgets = {"meal_date": DateInput(format="%Y-%m-%d")}

    servings = forms.IntegerField(min_value=1, max_value=32767, required=False, initial=1)

    def __init__(self, *args, current_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["recipe"].queryset = Recipe.objects.none()
        if current_user is not None:
            choices = Q(archived=False)
            if self.instance.recipe_id:
                choices |= Q(pk=self.instance.recipe_id)
            self.fields["recipe"].queryset = Recipe.objects.filter(user=current_user).filter(choices)
        self.fields["recipe_name"].required = False
        self.fields["recipe_name"].help_text = "Leave blank to use the saved recipe title."
        for field in NUTRITION_FIELDS:
            self.fields[field].help_text = "Total for this meal. Leave blank to use the saved recipe value, if available."

    def clean(self):
        cleaned = super().clean()
        servings = cleaned["servings"] = cleaned.get("servings") or 1
        recipe = cleaned.get("recipe")
        if not cleaned.get("recipe_name"):
            if recipe:
                cleaned["recipe_name"] = recipe.title
            else:
                self.add_error("recipe_name", "Enter a meal name or choose a saved recipe.")
        if recipe:
            for field in NUTRITION_FIELDS:
                value = getattr(recipe, field)
                if cleaned.get(field) is None and value is not None:
                    total = value * servings
                    if total <= 2147483647:
                        cleaned[field] = total
                    else:
                        self.add_error(field, "The calculated amount is too large.")
        return cleaned

class JobApplicationForm(StyledModelForm):
    posting_url = forms.URLField(label="Job posting link", required=False, max_length=500, assume_scheme="https")

    class Meta:
        model = JobApplication
        fields = (
            "company", "role", "location", "posting_url", "status", "deadline", "applied_on",
            "follow_up_on", "contact_name", "contact_email", "notes",
        )
        widgets = {
            "deadline": DateInput(format="%Y-%m-%d"),
            "applied_on": DateInput(format="%Y-%m-%d"),
            "follow_up_on": DateInput(format="%Y-%m-%d"),
            "notes": forms.Textarea(attrs={"rows": 5}),
        }

    def clean_posting_url(self):
        url = self.cleaned_data["posting_url"]
        if url and not url.lower().startswith(("https://", "http://")):
            raise forms.ValidationError("Use an HTTP or HTTPS job posting link.")
        return url

class InventoryItemForm(StyledModelForm):
    revision = forms.IntegerField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = InventoryItem
        fields = [
            "name",
            "location",
            "quantity",
            "reorder_threshold",
            "is_food",
            "unit",
            "printed_date",
            "opened_on",
            "cooked_on",
            "frozen_on",
        ]
        widgets = {
            field: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
            for field in ("printed_date", "opened_on", "cooked_on", "frozen_on")
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["revision"].required = True
            self.initial["revision"] = self.instance.revision

    def clean_quantity(self):
        quantity = self.cleaned_data["quantity"]
        if quantity < 0:
            raise forms.ValidationError("Quantity must be zero or more.")
        return quantity

class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["recipient", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 4, "class": "form-control"})}

    def __init__(self, *args, current_user, recipient=None, **kwargs):
        super().__init__(*args, **kwargs)
        recipients = get_user_model().objects.filter(is_active=True).exclude(pk=current_user.pk)
        field = self.fields["recipient"]
        field.queryset = recipients.order_by("username")
        field.widget.attrs["class"] = "form-control"
        if recipient is not None:
            field.initial = recipient.pk
            field.disabled = True
            field.widget = forms.HiddenInput()
