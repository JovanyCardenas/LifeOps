from datetime import datetime, time, timedelta
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .addon_models import PersonalProject, ProjectStep, ProjectTemplate
from .models import Requirement


STARTERS = {
    "trip": ("Trip planning", [
        ("Book lodging", "task", "start", -30), ("Check travel documents", "task", "start", -21),
        ("Pack bags", "task", "start", -1), ("Departure", "milestone", "start", 0),
    ]),
    "move": ("Moving home", [
        ("Book movers", "task", "deadline", -30), ("Transfer utilities", "task", "deadline", -14),
        ("Pick up keys", "milestone", "deadline", -1), ("Move-in day", "milestone", "deadline", 0),
    ]),
    "semester": ("Semester planning", [
        ("Review syllabi", "task", "start", 0), ("Add major due dates", "task", "start", 2),
        ("Review progress", "milestone", "start", 45), ("Final review", "task", "deadline", -14),
    ]),
}


class TemplateForm(forms.ModelForm):
    class Meta:
        model = ProjectTemplate
        fields = ["title", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class StepForm(forms.Form):
    title = forms.CharField(max_length=160)
    kind = forms.ChoiceField(choices=ProjectStep._meta.get_field("kind").choices, initial="task")
    basis = forms.ChoiceField(label="Relative to", choices=[("start", "Project start"), ("deadline", "Project deadline")], initial="start")
    offset = forms.IntegerField(label="Days before or after", min_value=-730, max_value=730, initial=0)


TemplateSteps = forms.formset_factory(StepForm, extra=1, min_num=1, validate_min=True,
                                     max_num=40, absolute_max=45, validate_max=True, can_delete=True)


class LaunchForm(forms.Form):
    title = forms.CharField(max_length=140, label="Project name")
    starts_on = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    deadline = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, template, **kwargs):
        super().__init__(*args, **kwargs)
        self.template = template
        self.fields["deadline"].required = any(step["basis"] == "deadline" for step in template.steps)

    def clean(self):
        data = super().clean()
        start, deadline = data.get("starts_on"), data.get("deadline")
        for field in ("starts_on", "deadline"):
            if data.get(field) and not 1902 <= data[field].year <= 9996:
                self.add_error(field, "Choose a date between 1902 and 9996.")
        if start and deadline and deadline < start:
            self.add_error("deadline", "Choose a deadline on or after the project start.")
        return data


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def projects(request):
    if request.method == "POST":
        starter = STARTERS.get(request.POST.get("starter"))
        if not starter:
            raise Http404
        title, steps = starter
        template = ProjectTemplate.objects.create(user=request.user, title=title, steps=[
            {"title": name, "kind": kind, "basis": basis, "offset": offset} for name, kind, basis, offset in steps
        ])
        return redirect("project_template", pk=template.pk)
    archived = request.GET.get("view") == "archived"
    return render(request, "core/projects.html", {
        "projects": PersonalProject.objects.filter(user=request.user, archived=archived).prefetch_related("steps__requirement").order_by("-created_at")[:60],
        "templates": ProjectTemplate.objects.filter(user=request.user).order_by("title", "pk"),
        "archived": archived, "starters": [{"key": key, "title": item[0]} for key, item in STARTERS.items()],
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def project_template(request, pk=None):
    template = get_object_or_404(ProjectTemplate.objects.filter(user=request.user), pk=pk) if pk else None
    action = request.POST.get("action")
    if action == "delete":
        if not template:
            raise Http404
        template.delete()
        return redirect("projects")
    if action == "copy":
        if not template:
            raise Http404
        duplicate = ProjectTemplate.objects.create(user=request.user, title=("Copy of " + template.title)[:140],
                                                   description=template.description, steps=template.steps)
        return redirect("project_template", pk=duplicate.pk)
    data = request.POST if action == "save" else None
    form = TemplateForm(data, instance=template)
    steps = TemplateSteps(data, initial=template.steps if template else [], prefix="steps")
    valid = form.is_valid() if action == "save" else False
    if action == "save" and steps.is_valid() and valid:
        record = form.save(commit=False)
        record.user = request.user
        record.steps = [
            {key: row[key] for key in ("title", "kind", "basis", "offset")}
            for row in steps.cleaned_data if row and row.get("title") and not row.get("DELETE")
        ]
        record.save()
        messages.success(request, "Template saved.")
        return redirect("project_template", pk=record.pk)
    return render(request, "core/project_template.html", {"template": template, "form": form, "steps": steps})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def project_launch(request, pk):
    template = get_object_or_404(ProjectTemplate.objects.filter(user=request.user), pk=pk)
    form = LaunchForm(request.POST if request.method == "POST" else None, template=template,
                      initial={"title": template.title, "starts_on": timezone.localdate()})
    rows, token = [], ""
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        anchor = {"start": data["starts_on"], "deadline": data["deadline"]}
        rows = [{**step, "date": anchor[step["basis"]] + timedelta(days=step["offset"])} for step in template.steps]
        inputs = [request.user.pk, template.pk, template.updated_at.isoformat(), data["title"],
                  data["starts_on"].isoformat(), data["deadline"].isoformat() if data["deadline"] else None]
        if request.POST.get("action") == "create":
            try:
                launch_id, preview = signing.loads(request.POST.get("preview", ""), salt="project-preview", max_age=1800)
                if preview != inputs:
                    raise signing.BadSignature
            except (signing.BadSignature, ValueError):
                form.add_error(None, "The template or dates changed. Check the new preview before starting.")
            else:
                project, created = PersonalProject.objects.get_or_create(
                    user=request.user, launch_id=launch_id,
                    defaults={"title": data["title"], "description": template.description,
                              "starts_on": data["starts_on"], "deadline": data["deadline"]},
                )
                if created:
                    requirements = Requirement.objects.bulk_create([
                        Requirement(user=request.user, title=row["title"], category="task",
                                    due_at=timezone.make_aware(datetime.combine(row["date"], time(23, 59))))
                        for row in rows
                    ])
                    ProjectStep.objects.bulk_create([
                        ProjectStep(project=project, requirement=requirement, title=row["title"],
                                    kind=row["kind"], due_on=row["date"], position=index)
                        for index, (row, requirement) in enumerate(zip(rows, requirements))
                    ])
                    messages.success(request, "Project started. Its tasks are also in Requirements and Today.")
                return redirect("project_detail", pk=project.pk)
        token = signing.dumps([str(uuid4()), inputs], salt="project-preview")
    return render(request, "core/project_launch.html", {"template": template, "form": form, "rows": rows, "preview": token})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def project_detail(request, pk):
    project = get_object_or_404(PersonalProject.objects.filter(user=request.user).select_for_update(), pk=pk)
    action = request.POST.get("action")
    if action in {"archive", "reopen"}:
        project.archived = action == "archive"
        project.save(update_fields=["archived"])
        return redirect("project_detail", pk=pk)
    if action in {"complete", "undo"}:
        raw = request.POST.get("step", "")
        row = get_object_or_404(project.steps, pk=raw if raw.isascii() and raw.isdecimal() and len(raw) <= 18 else None)
        done = action == "complete"
        if row.requirement_id:
            requirement = get_object_or_404(Requirement, user=request.user, pk=row.requirement_id)
            requirement.completed = done
            requirement.completed_at = timezone.now() if done else None
            requirement.save(update_fields=["completed", "completed_at", "updated_at"])
        row.completed = done
        row.save(update_fields=["completed"])
        return redirect("project_detail", pk=pk)
    if request.method == "POST":
        return HttpResponseBadRequest("Choose a project action.")
    rows = list(project.steps.select_related("requirement"))
    return render(request, "core/project_detail.html", {
        "project": project, "steps": rows, "total": len(rows),
        "done": sum(row.requirement.completed if row.requirement_id else row.completed for row in rows),
    })
