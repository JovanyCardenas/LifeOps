from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import ActivityEntry, Recipe
from .recipe_service import RECIPE_FIELDS, save_recipe


class RecipeEditorForm(forms.ModelForm):
    source_url = forms.URLField(required=False, assume_scheme="https")
    ingredient_lines = forms.CharField(
        label="Ingredients", widget=forms.Textarea(attrs={"rows": 7}),
        help_text="One per line: name | amount | unit | preparation | optional. Only the name is required.",
        max_length=20000,
    )
    step_lines = forms.CharField(
        label="Instructions", widget=forms.Textarea(attrs={"rows": 7}),
        help_text="One step per line. Add | followed by minutes to record a timer.",
        max_length=20000,
    )
    revision = forms.IntegerField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Recipe
        fields = RECIPE_FIELDS
        widgets = {
            field: forms.Textarea(attrs={"rows": 2})
            for field in ("description", "equipment", "notes")
        }

    def clean_ingredient_lines(self):
        rows = []
        for line in self.cleaned_data["ingredient_lines"].splitlines():
            if not line.strip():
                continue
            parts = [part.strip() for part in line.split("|")]
            if len(parts) > 5 or not parts[0]:
                raise forms.ValidationError("Each ingredient needs a name and at most five fields.")
            name, amount, unit, preparation, optional = parts + [""] * (5 - len(parts))
            if optional.lower() not in ("", "optional"):
                raise forms.ValidationError("Use the word optional in the fifth field.")
            rows.append(dict(name=name, amount=amount, unit=unit,
                             preparation=preparation, optional=bool(optional)))
        return rows

    def clean_step_lines(self):
        rows = []
        for line in self.cleaned_data["step_lines"].splitlines():
            if not line.strip():
                continue
            instruction, separator, minutes = line.rpartition("|")
            if not separator:
                instruction = minutes
                minutes = ""
            try:
                timer = int(minutes.strip()) if minutes.strip() else None
            except ValueError:
                raise forms.ValidationError("Step timers must be whole minutes.")
            rows.append(dict(instruction=instruction.strip(), timer_minutes=timer))
        return rows


@login_required
@never_cache
def recipe_list(request):
    query = request.GET.get("q", "").strip()[:180]
    recipes = Recipe.objects.filter(user=request.user, archived=False)
    if query:
        recipes = recipes.filter(title__icontains=query)
    return render(request, "core/recipe_list.html", {"recipes": recipes, "query": query})


@login_required
@never_cache
def recipe_detail(request, pk):
    recipe = get_object_or_404(Recipe.objects.prefetch_related("ingredients", "steps"),
                               user=request.user, pk=pk, archived=False)
    activity = ActivityEntry.objects.filter(
        user=request.user, section="recipes", record_id=recipe.pk,
    )[:20]
    return render(request, "core/recipe_detail.html", {"recipe": recipe, "activity": activity})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def recipe_editor(request, pk=None):
    recipe = None
    initial = {}
    if pk is not None:
        recipe = get_object_or_404(Recipe, user=request.user, pk=pk, archived=False)
        initial = {
            "revision": recipe.revision,
            "ingredient_lines": "\n".join(
                " | ".join((row.name, row.amount, row.unit, row.preparation,
                            "optional" if row.optional else "")).rstrip(" |")
                for row in recipe.ingredients.all()
            ),
            "step_lines": "\n".join(
                f"{row.instruction} |" if row.timer_minutes is None and "|" in row.instruction
                else row.instruction if row.timer_minutes is None
                else f"{row.instruction} | {row.timer_minutes}"
                for row in recipe.steps.all()
            ),
        }

    form = RecipeEditorForm(
        request.POST if request.method == "POST" else None,
        instance=recipe, initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        try:
            change = save_recipe(
                user=request.user,
                values={field: form.cleaned_data[field] for field in RECIPE_FIELDS},
                ingredients=form.cleaned_data["ingredient_lines"],
                steps=form.cleaned_data["step_lines"],
                recipe_id=pk, expected_revision=form.cleaned_data["revision"],
            )
        except ValidationError as error:
            for message in error.messages:
                form.add_error(None, message)
        else:
            return redirect("recipe_detail", pk=change.record_id)
    return render(request, "core/recipe_editor.html", {"form": form, "recipe": recipe})
