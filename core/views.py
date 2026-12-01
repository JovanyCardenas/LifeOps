from django.core.exceptions import ValidationError
from django.http import HttpResponse
from datetime import timedelta

from django.utils.dateparse import parse_date, parse_datetime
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
from django.db.models import Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, UpdateView, DeleteView, ListView
from .forms import *
from .models import *

WIDGETS=[
 ('schedule','Schedule'),('requirements','Requirements'),('habits','Habits'),('budget','Budget'),('debt','Debt'),
 ('meals','Meals'),('career','Career'),('inventory','Inventory'),('messages','Messages')
]
MODULES={
 'schedule':(ScheduleEvent,ScheduleEventForm,'Schedule','starts_at'),
 'requirements':(Requirement,RequirementForm,'Requirements','due_at'),
 'habits':(Habit,HabitForm,'Habits','name'),
 'budget':(BudgetCategory,BudgetCategoryForm,'Budget','name'),
 'debt':(Debt,DebtForm,'Debt','name'),
 'meals':(MealPlan,MealPlanForm,'Meals','meal_date'),
 'career':(JobApplication,JobApplicationForm,'Career','company'),
 'inventory':(InventoryItem,InventoryItemForm,'Inventory','name'),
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
        return redirect('dashboard')
    return render(request,'registration/signup.html',{'form':form})

@login_required
def profile_settings(request):
    profile,_=Profile.objects.get_or_create(user=request.user,defaults={'display_name':request.user.username})
    if request.method=='POST':
        profile.display_name=request.POST.get('display_name','').strip()[:120]
        profile.role=request.POST.get('role','').strip()[:120]
        request.user.email=request.POST.get('email','').strip()[:254]
        request.user.save(update_fields=['email'])
        profile.save()
        return redirect('profile_settings')
    return render(request,'core/profile_settings.html',{'profile':profile})

def demo_login(request):
    if not settings.LIFEOPS_ENABLE_DEMO:
        raise Http404
    user=get_object_or_404(User,username='demo')
    login(request,user,backend='django.contrib.auth.backends.ModelBackend')
    return redirect('dashboard')

def ensure_widgets(user):
    existing={w.key for w in DashboardWidget.objects.filter(user=user)}
    for pos,(key,_) in enumerate(WIDGETS):
        if key not in existing:
            DashboardWidget.objects.create(user=user,key=key,position=pos,visible=True)

@login_required
def dashboard(request):
    ensure_widgets(request.user)
    widgets=DashboardWidget.objects.filter(user=request.user,visible=True)
    labels=dict(WIDGETS)
    data={
      'schedule': [
          event for event in schedule_occurrences(
              request.user, timezone.localdate(), timezone.localdate() + timedelta(days=30),
          ) if event.ends_at >= timezone.now()
      ][:5],
      'requirements': Requirement.objects.filter(user=request.user,completed=False).order_by('due_at')[:5],
      'habits': Habit.objects.filter(user=request.user)[:5],
      'budget': BudgetCategory.objects.filter(user=request.user)[:5],
      'debt': Debt.objects.filter(user=request.user).order_by('-balance')[:5],
      'meals': MealPlan.objects.filter(user=request.user, meal_date__gte=timezone.localdate()).order_by('meal_date')[:5],
      'career': JobApplication.objects.filter(user=request.user)[:5],
      'inventory': InventoryItem.objects.filter(user=request.user, archived=False).order_by('quantity')[:5],
      'messages': Message.objects.filter(Q(sender=request.user)|Q(recipient=request.user))[:5],
    }
    widget_payload=[{'key':w.key,'label':labels.get(w.key,w.key.title()),'items':data.get(w.key,[])} for w in widgets]
    budget_total=BudgetCategory.objects.filter(user=request.user).aggregate(v=Sum('current_spend'))['v'] or Decimal('0')
    debt_total=Debt.objects.filter(user=request.user).aggregate(v=Sum('balance'))['v'] or Decimal('0')
    context={
      'widgets':widget_payload,
      'open_requirements':Requirement.objects.filter(user=request.user,completed=False).count(),
      'monthly_spend':budget_total,
      'total_debt':debt_total,
      'low_stock':sum(1 for i in InventoryItem.objects.filter(user=request.user, archived=False) if i.low_stock),
      'unread_messages':Message.objects.filter(recipient=request.user,read_at__isnull=True).count(),
    }
    return render(request,'core/dashboard.html',context)

@login_required
def dashboard_settings(request):
    ensure_widgets(request.user)
    qs=DashboardWidget.objects.filter(user=request.user).order_by('position','id')
    if request.method=='POST':
        ordered=[]
        for w in qs:
            w.visible=request.POST.get(f'visible_{w.id}')=='on'
            try: w.position=int(request.POST.get(f'position_{w.id}',w.position))
            except ValueError: pass
            ordered.append(w)
        DashboardWidget.objects.bulk_update(ordered,['visible','position'])
        return redirect('dashboard')
    return render(request,'core/dashboard_settings.html',{'widgets':qs,'labels':dict(WIDGETS)})

class OwnedQuerysetMixin(LoginRequiredMixin):
    def get_queryset(self):
        return self.model.objects.filter(user=self.request.user)

class OwnedCreateMixin(LoginRequiredMixin):
    def form_valid(self,form):
        form.instance.user=self.request.user
        return super().form_valid(form)

class ModuleListView(OwnedQuerysetMixin,ListView):
    def get_template_names(self):
        if self.kwargs["module"] == "schedule":
            return ["core/schedule_list.html"]
        return super().get_template_names()

    def schedule_context(self):
        try:
            start = parse_date(self.request.GET.get("start", "")) or timezone.localdate()
        except ValueError:
            start = timezone.localdate()
        if not 1900 <= start.year <= 9998:
            start = timezone.localdate()
        days = 30 if self.request.GET.get("days") == "30" else 7
        end = start + timedelta(days=days - 1)
        category = self.request.GET.get("category", "")
        if category not in dict(ScheduleEvent.CATEGORIES):
            category = ""
        return {
            "occurrences": schedule_occurrences(self.request.user, start, end, category),
            "schedule_start": start, "schedule_end": end, "schedule_days": days,
            "schedule_previous": start - timedelta(days=days),
            "schedule_next": start + timedelta(days=days),
            "schedule_categories": ScheduleEvent.CATEGORIES, "schedule_category": category,
        }

    template_name='core/module_list.html'
    context_object_name='items'
    def get_queryset(self):
        queryset = super().get_queryset()
        if self.kwargs["module"] == "inventory":
            queryset = queryset.filter(archived=False)
        if self.kwargs["module"] == "meals":
            day = timezone.localdate()
            if self.request.GET.get("range") == "week":
                queryset = queryset.filter(meal_date__range=(day, day + timedelta(days=6)))
            elif self.request.GET.get("range") == "upcoming":
                queryset = queryset.filter(meal_date__gte=day)
        return queryset
    def get_context_data(self,**kwargs):
        ctx=super().get_context_data(**kwargs)
        ctx.update(module_key=self.kwargs['module'],module_title=MODULES[self.kwargs['module']][2])
        if self.kwargs["module"] == "schedule":
            ctx.update(self.schedule_context())
        section = self.kwargs["module"]
        if section == "budget":
            ctx["totals"] = self.object_list.aggregate(limit=Sum("monthly_limit"), spent=Sum("current_spend"))
        elif section == "debt":
            ctx["totals"] = self.object_list.aggregate(balance=Sum("balance"), minimum=Sum("minimum_payment"))
        elif section == "meals":
            ctx["meal_range"] = self.request.GET.get("range", "")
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
    return redirect(view.get_success_url())


class ModuleCreateView(OwnedCreateMixin,CreateView):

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

class ModuleUpdateView(OwnedQuerysetMixin,UpdateView):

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

@login_required
def messages_page(request):
    if request.method=='POST':
        form=MessageForm(request.POST,current_user=request.user)
        if form.is_valid():
            save_record(user=request.user, section="messages", record=form.save(commit=False),
                        action="send")
            return redirect("messages_page")
    else: form=MessageForm(current_user=request.user)
    received=Message.objects.filter(recipient=request.user).select_related('sender')
    sent=Message.objects.filter(sender=request.user).select_related('recipient')
    Message.objects.filter(recipient=request.user,read_at__isnull=True).update(read_at=timezone.now())
    return render(request,'core/messages.html',{'form':form,'received':received,'sent':sent})
