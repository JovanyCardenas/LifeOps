from django import forms
from django.contrib.auth import get_user_model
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
    class Meta:
        model=Requirement; exclude=['user']; widgets={'due_at':DateTimeInput(format=DT)}
    def __init__(self,*a,**kw): super().__init__(*a,**kw); self.fields['due_at'].input_formats=[DT]

class HabitForm(StyledModelForm):
    class Meta: model=Habit; exclude=['user']
class BudgetCategoryForm(StyledModelForm):
    class Meta: model=BudgetCategory; exclude=['user']
class DebtForm(StyledModelForm):
    class Meta: model=Debt; exclude=['user']
class MealPlanForm(StyledModelForm):
    class Meta: model=MealPlan; exclude=['user']; widgets={'meal_date':DateInput()}
class JobApplicationForm(StyledModelForm):
    class Meta: model=JobApplication; exclude=['user']; widgets={'deadline':DateInput()}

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
    class Meta: model=Message; fields=['recipient','body']; widgets={'body':forms.Textarea(attrs={'rows':4,'class':'form-control'})}
    def __init__(self,*a,current_user=None,**kw):
        super().__init__(*a,**kw)
        self.fields['recipient'].queryset=get_user_model().objects.exclude(pk=getattr(current_user,'pk',None)).order_by('username')
        self.fields['recipient'].widget.attrs['class']='form-control'
