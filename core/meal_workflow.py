from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_UP
from fractions import Fraction

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .household_access import household_for
from .household_shopping import stock_items, stock_key
from .inventory_service import change_inventory
from .meal_planning import requested_date
from .models import CookedMeal, MealPlan
from .pantry_matching import amount_value, normalized, unit_key
from .reminders import visible_households


class MealDestination(forms.Form):
    household = forms.ModelChoiceField(queryset=None, required=False, empty_label="Personal pantry and shopping")

    def __init__(self, request):
        super().__init__(request.POST if request.method == "POST" else request.GET)
        self.fields["household"].queryset = visible_households(request)


def recipe_requirements(meals, precision):
    totals = defaultdict(Fraction)
    labels = {}
    review = set()
    for meal in meals:
        if not meal.recipe_id or meal.recipe.archived or meal.recipe.user_id != meal.user_id:
            review.add(meal.recipe_name + " (no available recipe)")
            continue
        for ingredient in meal.recipe.ingredients.all():
            if ingredient.optional:
                continue
            amount = amount_value(ingredient.amount)
            if not amount or amount <= 0:
                review.add(ingredient.name)
                continue
            key = normalized(ingredient.name), unit_key(ingredient.unit)
            labels[key] = ingredient.name
            totals[key] += amount * Fraction(meal.servings, meal.recipe.servings or 1)
    return [
        (key, labels[key], str((Decimal(total.numerator) / total.denominator).quantize(precision, rounding=ROUND_UP)))
        for key, total in sorted(totals.items())
    ], sorted(review)


def review_ingredients(meals, items, shopping, precision):
    requirements, manual = recipe_requirements(meals, precision)
    inventory = defaultdict(list)
    open_rows = defaultdict(list)
    for item in items:
        inventory[stock_key(item)].append(item)
    for item in shopping:
        open_rows[stock_key(item)].append(item)
    rows = []
    for key, name, amount in requirements:
        available = sum((item.quantity for item in inventory[key]), Decimal(0))
        to_buy = sum((item.quantity for item in open_rows[key]), Decimal(0))
        missing = max(Decimal(0), Decimal(amount) - available - to_buy)
        rows.append({"index": len(rows), "name": name, "unit": key[1], "needed": amount,
                     "available": available, "listed": to_buy, "missing": missing,
                     "lots": inventory[key], "shopping": open_rows[key],
                     "deduct": str(min(Decimal(amount), available)), "step": str(precision)})
    return rows, manual


def review_signature(rows, manual, *, user, household, start, meal):
    return [user.pk, household.pk if household else None, start.isoformat(), meal.pk if meal else None,
            [[row["name"], row["unit"], row["needed"], str(row["available"]), str(row["listed"]),
              [[item.pk, item.updated_at.isoformat()] for item in row["lots"]]] for row in rows], manual]


def add_to_list(shopping, selected):
    for row in selected:
        amount = row["missing"]
        if amount > Decimal("9999999.99") or len(row["unit"]) > 32:
            raise ValidationError("One ingredient exceeds the supported quantity or unit length.")
        if row["shopping"]:
            item = row["shopping"][0]
            item.quantity += amount
            item.full_clean(exclude=["claimed_by", "bought_by", "bought_at"])
            item.save(update_fields=["quantity"])
        else:
            shopping.create(name=row["name"], unit=row["unit"], quantity=amount)


def deduct_from_stock(user, household, rows):
    deducted = []
    for row in rows:
        remaining = row["confirmed"]
        used = remaining
        for lot in row["lots"]:
            amount = min(remaining, lot.quantity)
            if not amount:
                continue
            if household:
                lot.quantity -= amount
                lot.save(update_fields=["quantity", "updated_at"])
            else:
                change_inventory(user=user, action="edit", item_id=lot.pk, expected_revision=lot.revision,
                                 values={"quantity": lot.quantity - amount}, source="meal cooked")
            remaining -= amount
            if not remaining:
                break
        if used:
            deducted.append({"name": row["name"], "unit": row["unit"], "quantity": str(used)})
    return deducted


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def meal_review(request, meal_id=None):
    user = request.user
    writing = request.method == "POST"
    dest = MealDestination(request)
    household = dest.cleaned_data["household"] if dest.is_valid() else None
    with transaction.atomic():
        if writing and dest.is_valid():
            get_user_model().objects.select_for_update().get(pk=user.pk)
            if household:
                household = household_for(user, household.pk, lock=True)
        day = requested_date(request.GET.get("start"))
        start = day - timedelta(days=day.weekday())
        plans = MealPlan.objects.filter(user=user).select_related("recipe", "cooked").prefetch_related("recipe__ingredients")
        meal = get_object_or_404(plans, pk=meal_id) if meal_id else None
        plan_url = reverse("module_list", args=["meals"])
        shopping = household.shopping_items if household else user.personal_shopping_items
        meals = [meal] if meal else list(plans.filter(meal_date__range=(start, start + timedelta(days=6)), cooked__isnull=True))
        items = stock_items(user, household).order_by("pk")
        if writing:
            items = items.select_for_update()
        rows, manual = review_ingredients(meals, items, [] if meal else shopping.filter(bought_at__isnull=True).order_by("pk"),
                                          Decimal("0.01") if household else Decimal("0.1"))
        stamp = review_signature(rows, manual, user=user, household=household, start=start, meal=meal)
        if writing and dest.is_valid():
            try:
                if signing.loads(request.POST.get("preview", ""), salt="meal-stock", max_age=1800) != stamp:
                    raise ValidationError("Ingredients or stock changed. Review the updated amounts.")
                chosen = set(request.POST.getlist("ingredients"))
                with transaction.atomic():
                    if meal:
                        if CookedMeal.objects.filter(meal=meal).exists():
                            raise ValidationError("This meal is already marked cooked.")
                        selected = [row for row in rows if str(row["index"]) in chosen]
                        for row in selected:
                            field = forms.DecimalField(
                                min_value=0, max_value=row["available"], max_digits=10,
                                decimal_places=2 if household else 1,
                            )
                            try:
                                row["confirmed"] = field.clean(request.POST.get(f"used_{row['index']}", row["deduct"]))
                            except ValidationError as error:
                                raise ValidationError(f"{row['name']}: {error.messages[0]}") from error
                        CookedMeal.objects.create(meal=meal, deducted=deduct_from_stock(user, household, selected))
                        messages.success(request, "Meal marked cooked.")
                        return redirect(plan_url)
                    selected = [row for row in rows if row["missing"] and str(row["index"]) in chosen]
                    if not selected:
                        raise ValidationError("Choose at least one missing ingredient.")
                    add_to_list(shopping, selected)
                messages.success(request, f"Added {len(selected)} ingredients to shopping.")
                return redirect("household_shopping", pk=household.pk) if household else redirect("personal_shopping")
            except (ValidationError, signing.BadSignature) as error:
                dest.add_error(None, error.messages[0] if isinstance(error, ValidationError) else
                               "The preview expired. Review the amounts and try again.")
        return render(request, "core/meal_workflow.html", {
            "destination": dest, "rows": rows, "manual": manual, "meal": meal,
            "start": start, "end": start + timedelta(days=6), "plan_url": plan_url,
            "preview": signing.dumps(stamp, salt="meal-stock"),
            "household_id": household.pk if household else "",
        })
