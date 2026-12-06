from django.core.exceptions import ValidationError
from django.http import HttpResponse
from datetime import timedelta

from django.utils.dateparse import parse_datetime
from .meal_planning import meal_week, requested_date
from .recurring_expenses import post_due_expenses
from .requirements_views import due_order, open_requirements
from .budget_views import monthly_expense_total
from .schedule_calendar import calendar_context
from .schedule_occurrences import schedule_occurrences
from .connected_records import RECORD_FORMS, RecordConflict, delete_record, record_data, save_record

from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth import login
from django.contrib.auth.forms import UserCreationForm
from django.utils import timezone
from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, UpdateView, DeleteView, ListView
from .forms import *
from .models import *

WIDGETS=[
 ('schedule','Schedule'),('requirements','Requirements'),('habits','Habits'),('budget','Budget'),('debt','Debt'),
 ('meals','Meals'),('career','Career'),('inventory','Personal inventory'),('messages','Messages'),('pantry','Pantry')
]
MODULES={
 'schedule':(ScheduleEvent,ScheduleEventForm,'Schedule','starts_at'),
 'requirements':(Requirement,RequirementForm,'Requirements','due_at'),
 'habits':(Habit,HabitForm,'Habits','name'),
 'budget':(BudgetCategory,BudgetCategoryForm,'Budget','name'),
 'debt':(Debt,DebtForm,'Debt','name'),
 'meals':(MealPlan,MealPlanForm,'Meals','meal_date'),
 'career':(JobApplication,JobApplicationForm,'Career','company'),
 'inventory':(InventoryItem,InventoryItemForm,'Personal inventory','name'),
 'pantry':(InventoryItem,InventoryItemForm,'Pantry','name'),
}

def landing(request):
    return render(request,'core/landing.html')


def signup(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    form=UserCreationForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        user=form.save()
        Profile.objects.get_or_create(user=user,defaults={'display_name':user.username,'role':'LifeOps user'})
        login(request,user)
        return redirect("workspace_setup")
    return render(request,'registration/signup.html',{'form':form})

def demo_login(request):
    if not settings.LIFEOPS_ENABLE_DEMO:
        raise Http404
    user=get_object_or_404(User,username='demo')
    login(request,user,backend='django.contrib.auth.backends.ModelBackend')
    return redirect('dashboard')

def missing_dashboard_widgets(user, saved_widgets):
    existing = {widget.key for widget in saved_widgets}
    return [
        DashboardWidget(user=user, key=key, position=position)
        for position, (key, _) in enumerate(WIDGETS) if key not in existing
    ]


def ensure_widgets(user):
    saved = DashboardWidget.objects.filter(user=user).only("key")
    for widget in missing_dashboard_widgets(user, saved):
        DashboardWidget.objects.get_or_create(user=user, key=widget.key, defaults={"position": widget.position})


def dashboard_widgets(request):
    saved = list(DashboardWidget.objects.filter(user=request.user, key__in=dict(WIDGETS)))
    if getattr(request, "site_actor", None):
        saved.extend(missing_dashboard_widgets(request.user, saved))
        saved.sort(key=lambda widget: widget.position)
    return saved


@login_required
def dashboard(request):
    user = request.user
    now = timezone.now()
    today = timezone.localdate(now)
    if not getattr(request, "site_actor", None):
        if request.method == "GET":
            post_due_expenses(user, today)
        ensure_widgets(user)
    disabled = getattr(getattr(request, "site_control", None), "disabled_features", [])
    widgets = [widget for widget in dashboard_widgets(request) if widget.visible and widget.key not in disabled]
    labels = dict(WIDGETS)
    requirements = open_requirements(user)
    stock = InventoryItem.objects.filter(user=user, archived=False)
    pantry_low = stock.filter(is_food=True, quantity__lte=F("reorder_threshold"))
    upcoming = schedule_occurrences(user, today, today + timedelta(days=30))
    data = {
        "schedule": [event for event in upcoming if event.ends_at >= now][:5],
        "requirements": due_order(requirements)[:5],
        "habits": Habit.objects.filter(user=user).order_by("name", "pk")[:5],
        "budget": BudgetCategory.objects.filter(user=user).order_by("name", "pk")[:5],
        "debt": Debt.objects.filter(user=user).order_by("-balance", "pk")[:5],
        "meals": MealPlan.objects.filter(user=user, meal_date__gte=today).order_by("meal_date", "pk")[:5],
        "career": JobApplication.objects.filter(user=user)[:5],
        "inventory": stock.filter(is_food=False).order_by("quantity", "pk")[:5],
        "messages": Message.objects.filter(Q(sender=user) | Q(recipient=user))
        .select_related("sender", "recipient").order_by("-created_at", "-pk")[:5],
        "pantry": stock.filter(is_food=True).order_by("quantity", "pk")[:5],
    }
    first_day = today - timedelta(days=today.weekday())
    habit_counts = {
        row["habit_id"]: row["count"]
        for row in HabitCheckIn.objects.filter(habit__user=user, date__range=(first_day, today))
        .values("habit_id").annotate(count=Count("pk"))
    }
    today_events = [
        event for event in upcoming
        if timezone.localtime(event.starts_at).date() <= today
    ]
    payload = []
    for widget in widgets:
        items = list(data.get(widget.key, []))
        if widget.key == "habits":
            for item in items:
                item.week_count = habit_counts.get(item.pk, 0)
        payload.append({"key": widget.key, "label": labels.get(widget.key, widget.key.title()), "items": items})
    return render(request, "core/dashboard.html", {
        "widgets": payload, "now": now, "today": today,
        "open_requirements": requirements.count(),
        "overdue_requirements": requirements.filter(due_at__lt=now).count(),
        "today_event_count": len(today_events),
        "monthly_spend": monthly_expense_total(user, today),
        "total_debt": Debt.objects.filter(user=user).aggregate(total=Sum("balance"))["total"] or Decimal("0"),
        "low_stock": stock.filter(quantity__lte=F("reorder_threshold")).count(),
        "pantry_low": pantry_low.count(),
        "unread_messages": Message.objects.filter(recipient=user, read_at__isnull=True).count(),
    })


@login_required
def dashboard_settings(request):
    if getattr(request, "site_actor", None) and not getattr(request, "site_preview_editing", False):
        profile = getattr(request.user, "profile", Profile(user=request.user))
    else:
        ensure_widgets(request.user)
        profile, _ = Profile.objects.get_or_create(user=request.user)
    widgets = dashboard_widgets(request)
    if request.method == "POST":
        ordered = []
        for widget in widgets:
            widget.visible = request.POST.get(f"visible_{widget.id}") == "on"
            try:
                submitted = int(request.POST.get(f"position_{widget.id}", widget.position))
            except ValueError:
                submitted = widget.position
            widget.position = min(999, max(0, submitted))
            ordered.append(widget)
        theme = request.POST.get("theme")
        with transaction.atomic():
            updated_at = timezone.now()
            for widget in ordered:
                widget.updated_at = updated_at
            DashboardWidget.objects.bulk_update(ordered, ["visible", "position", "updated_at"])
            if theme in dict(Profile.THEME_CHOICES):
                Profile.objects.filter(user=request.user).update(theme=theme)
        return redirect("dashboard")
    labels = dict(WIDGETS)
    return render(request, "core/dashboard_settings.html", {
        "widgets": [{"widget": widget, "label": labels.get(widget.key, widget.key)} for widget in widgets],
        "theme": profile.theme, "themes": Profile.THEME_CHOICES,
    })


class OwnedQuerysetMixin(LoginRequiredMixin):
    def get_queryset(self):
        return self.model.objects.filter(user=self.request.user)

class OwnedCreateMixin(LoginRequiredMixin):
    def form_valid(self,form):
        form.instance.user=self.request.user
        return super().form_valid(form)

MODULE_ACTIONS = {
    "requirements": "Add requirement", "habits": "Add habit", "budget": "Add category",
    "debt": "Add debt", "meals": "Plan meal", "career": "Track application",
    "inventory": "Add item", "pantry": "Add food",
}


class ModuleListView(OwnedQuerysetMixin,ListView):
    def filter_options(self):
        return {
            "requirements": {
                "open": ("Open", Q(completed=False)),
                "overdue": ("Overdue", Q(completed=False, due_at__lt=timezone.now())),
                "completed": ("Completed", Q(completed=True)),
            },
            "budget": {"over": ("Over limit", Q(current_spend__gt=F("monthly_limit")))},
            "debt": {"active": ("With balance", Q(balance__gt=0)), "paid": ("Paid off", Q(balance=0))},
            "career": {key: (label, Q(status=key)) for key, label in JobApplication.STATUSES},
            "inventory": {"low": ("Low stock", Q(quantity__lte=F("reorder_threshold")))},
            "pantry": {
                "low": ("Low stock", Q(quantity__lte=F("reorder_threshold"))),
                "dated": ("Dated items", Q(printed_date__isnull=False)),
                "out": ("Out of stock", Q(quantity=0)),
            },
        }.get(self.kwargs["module"], {})

    def get_template_names(self):
        if self.kwargs["module"] == "schedule":
            return ["core/schedule_list.html"]
        if self.kwargs["module"] == "meals":
            return ["core/meal_planner.html"]
        return super().get_template_names()

    template_name='core/module_list.html'
    context_object_name='items'
    def get_queryset(self):
        queryset = super().get_queryset()
        section = self.kwargs["module"]
        if section in {"inventory", "pantry"}:
            queryset = queryset.filter(archived=False, is_food=(section == "pantry")).order_by("name", "pk")
        if section == "pantry":
            queryset = queryset.select_related("pantry_lot__product")
            query = self.request.GET.get("q", "").strip()[:120]
            if query:
                queryset = queryset.filter(Q(name__icontains=query) | Q(location__icontains=query))
            if self.request.GET.get("filter") == "dated":
                queryset = queryset.order_by("printed_date", "name", "pk")
        if self.kwargs["module"] == "meals":
            queryset = queryset.select_related("recipe", "cooked")
            day = timezone.localdate()
            if self.request.GET.get("range") == "week":
                queryset = queryset.filter(meal_date__range=(day, day + timedelta(days=6)))
            elif self.request.GET.get("range") == "upcoming":
                queryset = queryset.filter(meal_date__gte=day)
        filters = self.filter_options()
        self.selected_filter = self.request.GET.get("filter", "")
        if self.selected_filter in filters:
            queryset = queryset.filter(filters[self.selected_filter][1])
        else:
            self.selected_filter = ""
        if self.kwargs["module"] == "habits":
            queryset = queryset.order_by("-current_streak", "name", "pk")
        return queryset
    def get_context_data(self,**kwargs):
        ctx=super().get_context_data(**kwargs)
        ctx.update(module_key=self.kwargs['module'],module_title=MODULES[self.kwargs['module']][2])
        if self.kwargs["module"] == "schedule":
            ctx.update(calendar_context(self.request))
        section = self.kwargs["module"]
        ctx["module_action"] = MODULE_ACTIONS.get(section)
        ctx["module_filters"] = [(key, label) for key, (label, _) in self.filter_options().items()]
        ctx["selected_filter"] = self.selected_filter
        ctx["today"] = timezone.now()
        if section == "budget":
            ctx["totals"] = self.model.objects.filter(user=self.request.user).aggregate(limit=Sum("monthly_limit"), spent=Sum("current_spend"))
        elif section == "debt":
            ctx["totals"] = self.model.objects.filter(user=self.request.user).aggregate(balance=Sum("balance"), minimum=Sum("minimum_payment"))
        elif section == "pantry":
            ctx["pantry_query"] = self.request.GET.get("q", "").strip()[:120]
        elif section == "meals":
            ctx["current_day"] = timezone.localdate()
            if self.request.GET.get("range", "") not in {"week", "upcoming", "all"}:
                ctx.update(meal_week(self.object_list, requested_date(self.request.GET.get("start"))))
            requested_range = self.request.GET.get("range", "")
            ctx["meal_range"] = requested_range if requested_range in {"week", "upcoming", "all"} else ""
        return ctx
    def dispatch(self,request,*args,**kwargs):
        key=kwargs['module']
        if key not in MODULES: raise Http404
        self.model=MODULES[key][0]
        return super().dispatch(request,*args,**kwargs)

def save_module_form(view, form, section, before=None):
    try:
        save_record(user=view.request.user, section=section,
                    record=form.save(commit=False), before=before)
    except (ValidationError, RecordConflict) as error:
        for message in getattr(error, "messages", [str(error)]):
            form.add_error(None, message)
        return view.form_invalid(form)
    if section == "meals":
        return redirect(f"{view.get_success_url()}?start={form.instance.meal_date.isoformat()}")
    if section == "career":
        return redirect("career_detail", pk=form.instance.pk)
    return redirect(view.get_success_url())


class MealFormContextMixin:
    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if self.kwargs["module"] == "meals":
            kwargs["current_user"] = self.request.user
        return kwargs


class CareerFormTemplateMixin:
    def get_template_names(self):
        if self.kwargs["module"] == "career":
            return ["core/career_form.html"]
        return super().get_template_names()


class ModuleCreateView(CareerFormTemplateMixin, MealFormContextMixin, OwnedCreateMixin, CreateView):
    def get_initial(self):
        initial = super().get_initial()
        if self.kwargs["module"] == "meals":
            initial["meal_date"] = requested_date(self.request.GET.get("date"))
            recipe = self.request.GET.get("recipe", "")
            if recipe.isascii() and recipe.isdecimal() and len(recipe) <= 18:
                initial["recipe"] = Recipe.objects.filter(
                    user=self.request.user, archived=False, pk=recipe,
                ).values_list("pk", flat=True).first()
        return initial

    def form_valid(self, form):
        section = self.kwargs["module"]
        if section not in RECORD_FORMS:
            return super().form_valid(form)
        return save_module_form(self, form, section)

    template_name='core/item_form.html'
    def dispatch(self,request,*args,**kwargs):
        key=kwargs['module']
        if key not in MODULES: raise Http404
        self.model,self.form_class,self.module_title,_=MODULES[key]
        return super().dispatch(request,*args,**kwargs)
    def get_success_url(self): return reverse('module_list',kwargs={'module':self.kwargs['module']})
    def get_context_data(self,**kwargs):
        ctx=super().get_context_data(**kwargs); ctx.update(module_title=self.module_title,action='Add'); return ctx

class ModuleUpdateView(CareerFormTemplateMixin, MealFormContextMixin, OwnedQuerysetMixin, UpdateView):

    def post(self, request, *args, **kwargs):
        section = self.kwargs["module"]
        if section in RECORD_FORMS:
            self.original_record = record_data(section, self.get_object())
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        section = self.kwargs["module"]
        if section not in RECORD_FORMS:
            return super().form_valid(form)
        before = self.original_record
        revision = self.request.POST.get("record_revision")
        if revision is not None and revision != before["revision"]:
            form.add_error(None, "The record changed. Reload it before editing.")
            return self.form_invalid(form)
        return save_module_form(self, form, section, before=before)

    template_name='core/item_form.html'
    def dispatch(self,request,*args,**kwargs):
        key=kwargs['module']
        if key not in MODULES: raise Http404
        self.model,self.form_class,self.module_title,_=MODULES[key]
        return super().dispatch(request,*args,**kwargs)
    def get_success_url(self): return reverse('module_list',kwargs={'module':self.kwargs['module']})
    def get_context_data(self,**kwargs):
        ctx=super().get_context_data(**kwargs); ctx.update(module_title=self.module_title,action='Edit'); return ctx

class ModuleDeleteView(OwnedQuerysetMixin,DeleteView):

    def form_valid(self, form):
        section = self.kwargs["module"]
        if section not in RECORD_FORMS:
            return super().form_valid(form)
        revision = self.request.POST.get("record_revision", self.object.updated_at.isoformat())
        try:
            expected = parse_datetime(revision)
            if expected is None or timezone.is_naive(expected):
                raise ValueError
            delete_record(user=self.request.user, section=section, record=self.object,
                          expected_revision=expected)
        except (RecordConflict, ValueError, OverflowError):
            return HttpResponse("The record changed. Reload the page before deleting.", status=409)
        return redirect(self.get_success_url())

    template_name='core/confirm_delete.html'
    def dispatch(self, request, *args, **kwargs):
        key = kwargs["module"]
        if key not in MODULES:
            raise Http404
        self.model, _, self.module_title, _ = MODULES[key]
        return super().dispatch(request, *args, **kwargs)
    def get_success_url(self): return reverse('module_list',kwargs={'module':self.kwargs['module']})
    def get_context_data(self,**kwargs):
        ctx=super().get_context_data(**kwargs); ctx['module_title']=self.module_title; return ctx
