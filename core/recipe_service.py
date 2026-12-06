from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import ActivityEntry, NUTRITION_FIELDS, Recipe, RecipeIngredient, RecipeStep


RECIPE_FIELDS = (
    "title", "description", "servings", "prep_minutes", "cook_minutes",
    "equipment", "notes", "source_url", *NUTRITION_FIELDS,
)
INGREDIENT_FIELDS = ("name", "amount", "unit", "preparation", "optional")
STEP_FIELDS = ("instruction", "timer_minutes")
MAX_ROWS = 80


def recipe_snapshot(recipe):
    return {
        "id": recipe.pk,
        "revision": recipe.revision,
        **{field: getattr(recipe, field) for field in RECIPE_FIELDS},
        "ingredients": list(recipe.ingredients.values(*INGREDIENT_FIELDS)),
        "steps": list(recipe.steps.values(*STEP_FIELDS)),
    }


def recipe_rows(model, rows, fields):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValidationError(f"Provide between 1 and {MAX_ROWS} {model._meta.verbose_name_plural}.")
    result = []
    for position, data in enumerate(rows, start=1):
        if not isinstance(data, dict) or set(data) - set(fields):
            raise ValidationError(f"Invalid fields in {model._meta.verbose_name} {position}.")
        for key, value in data.items():
            if key == "optional":
                valid = type(value) is bool
            elif key == "timer_minutes":
                valid = value is None or type(value) is int
            else:
                valid = isinstance(value, str) and len(value.splitlines()) <= 1
                if model is RecipeIngredient and valid:
                    valid = "|" not in value
            if not valid:
                raise ValidationError(f"Invalid {key} in {model._meta.verbose_name} {position}.")
        row = model(position=position, **data)
        row.full_clean(exclude=["recipe"], validate_constraints=False)
        result.append(row)
    return result


@transaction.atomic
def save_recipe(*, user, values, ingredients, steps, recipe_id=None,
                expected_revision=None, source="LifeOps", request_id=None,
                request_fingerprint=""):
    if not isinstance(values, dict) or set(values) - set(RECIPE_FIELDS):
        raise ValidationError("Invalid recipe fields.")
    for field, value in values.items():
        if field in ("servings", "prep_minutes", "cook_minutes", *NUTRITION_FIELDS):
            valid = value is None or type(value) is int
        else:
            valid = isinstance(value, str)
        if not valid:
            raise ValidationError(f"Invalid value for {field}.")
    ingredient_rows = recipe_rows(RecipeIngredient, ingredients, INGREDIENT_FIELDS)
    step_rows = recipe_rows(RecipeStep, steps, STEP_FIELDS)

    if recipe_id is None:
        recipe = Recipe(user=user)
        before = {}
    else:
        recipe = Recipe.objects.filter(user=user, pk=recipe_id, archived=False).first()
        if recipe is None or recipe.revision != expected_revision:
            raise ValidationError("This recipe changed or is unavailable. Reload it before editing.")
        before = recipe_snapshot(recipe)

    for field, value in values.items():
        setattr(recipe, field, value)
    recipe.full_clean()

    if recipe_id is None:
        recipe.save()
    else:
        recipe.revision += 1
        updated = Recipe.objects.filter(
            user=user, pk=recipe_id, revision=expected_revision, archived=False
        ).update(
            **{field: getattr(recipe, field) for field in RECIPE_FIELDS},
            revision=recipe.revision,
            updated_at=timezone.now(),
        )
        if not updated:
            raise ValidationError("This recipe changed. Reload it before editing.")
        recipe.ingredients.all().delete()
        recipe.steps.all().delete()

    for row in [*ingredient_rows, *step_rows]:
        row.recipe = recipe
    RecipeIngredient.objects.bulk_create(ingredient_rows)
    RecipeStep.objects.bulk_create(step_rows)

    return ActivityEntry.objects.create(
        user=user, section="recipes", action="add" if recipe_id is None else "edit",
        record_id=recipe.pk, record_label=recipe.title, source=source,
        before=before, after=recipe_snapshot(recipe), request_id=request_id,
        request_fingerprint=request_fingerprint,
    )
