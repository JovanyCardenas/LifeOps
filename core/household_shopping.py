from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_UP
from fractions import Fraction

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .household_activity import log_household
from .household_access import household_for, members_for
from .household_models import HouseholdItem
from .household_views import page_context
from .models import InventoryItem, MealPlan
from .inventory_service import change_inventory
from .pantry_matching import amount_value, normalized, unit_key
from .workflow_models import ShoppingItem


class ShoppingForm(forms.ModelForm):
    class Meta:
        model = ShoppingItem
        fields = ["name", "quantity", "unit"]


def add_candidates(household, candidates, *, user=None):
    rows = household.shopping_items if household else user.personal_shopping_items
    open_keys = {(normalized(name), unit_key(unit)) for name, unit in rows
                 .filter(bought_at__isnull=True).values_list("name", "unit")}
    for name, unit, quantity in candidates:
        key = (normalized(name), unit_key(unit))
        if key not in open_keys and 0 < quantity < Decimal("10000000"):
            rows.create(name=name, unit=unit, quantity=quantity)
            open_keys.add(key)


def meal_candidates(household, user):
    today = timezone.localdate()
    start = today - timedelta(days=today.weekday())
    plans = MealPlan.objects.filter(
        user=user, meal_date__range=(start, start + timedelta(days=6)), recipe__user=user, recipe__archived=False,
    ).select_related("recipe").prefetch_related("recipe__ingredients")
    required = defaultdict(Fraction)
    labels = {}
    for meal in plans:
        factor = Fraction(meal.servings, meal.recipe.servings or 1)
        for ingredient in meal.recipe.ingredients.all():
            if ingredient.optional:
                continue
            amount = amount_value(ingredient.amount)
            key = (normalized(ingredient.name), unit_key(ingredient.unit) if amount else "count")
            labels[key] = ingredient.name
            required[key] += (amount or Fraction(1)) * factor
    stock = defaultdict(Fraction)
    for name, unit, quantity in HouseholdItem.objects.filter(household=household).values_list("name", "unit", "quantity"):
        stock[normalized(name), unit_key(unit)] += Fraction(quantity)
    for key, needed in required.items():
        missing = needed - stock[key]
        if missing > 0:
            yield labels[key], key[1], (Decimal(missing.numerator) / missing.denominator).quantize(
                Decimal("0.01"), rounding=ROUND_UP,
            )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def shopping(request, pk):
    household = household_for(request.user, pk, lock=request.method == "POST")
    action = request.POST.get("action")
    form = ShoppingForm(request.POST if request.method == "POST" and action == "add" else None)
    if request.method == "POST":
        if action == "add" and form.is_valid():
            item = form.save(commit=False)
            item.household = household
            item.save()
            return redirect("household_shopping", pk=pk)
        if action == "low":
            add_candidates(household, (
                (item.name, item.unit, max(Decimal("1"), item.reorder_at - item.quantity))
                for item in HouseholdItem.objects.filter(household=household, quantity__lte=F("reorder_at"))
            ))
            return redirect("household_shopping", pk=pk)
        if action == "meals":
            add_candidates(household, meal_candidates(household, request.user))
            return redirect("household_shopping", pk=pk)
    rows = household.shopping_items.select_related("claimed_by", "bought_by")
    return render(request, "core/household_shopping.html", {
        **page_context(request, household, "shopping"), "form": form,
        "open_items": rows.filter(bought_at__isnull=True).order_by("created_at", "pk"),
        "bought": rows.filter(bought_at__isnull=False).order_by("-bought_at", "-pk")[:35],
    })


@login_required
@require_POST
@transaction.atomic
def shopping_item(request, pk, item):
    household = household_for(request.user, pk, lock=True)
    row = get_object_or_404(household.shopping_items.select_for_update(), pk=item)
    action = request.POST.get("action")
    owner = household.owner_id == request.user.pk
    if action == "claim" and row.bought_at is None and row.claimed_by_id in (None, request.user.pk):
        row.claimed_by = request.user
        row.save(update_fields=["claimed_by"])
    elif action == "release" and row.bought_at is None and (owner or row.claimed_by_id == request.user.pk):
        row.claimed_by = None
        row.save(update_fields=["claimed_by"])
    elif action in {"buy", "stock"} and row.bought_at is None:
        try:
            mark_bought(row, request.user, action == "stock")
            log_household(household.pk, request.user, "shopping", "restock" if action == "stock" else "buy",
                          row, title=row.name, revision=row.bought_at)
        except ValidationError as error:
            messages.error(request, error.messages[0])
    elif action == "undo" and row.bought_at and (owner or row.bought_by_id == request.user.pk):
        try:
            undo_purchase(row, request.user)
            log_household(household.pk, request.user, "shopping", "undo", row, title=row.name)
        except ValidationError as error:
            messages.error(request, error.messages[0])
    elif action == "remove" and row.bought_at is None and (owner or row.claimed_by_id in (None, request.user.pk)):
        row.delete()
    else:
        return HttpResponseBadRequest("This shopping item changed. Reload the list.")
    return redirect("household_shopping", pk=pk)


def stock_items(user, household=None):
    if household:
        return HouseholdItem.objects.filter(household=household)
    return InventoryItem.objects.filter(user=user, is_food=True, archived=False)


def stock_key(item):
    return normalized(item.name), unit_key(item.unit)


def mark_bought(row, user, restock):
    if restock:
        target = next((item for item in stock_items(user, row.household).select_for_update().order_by("pk") if stock_key(item) == stock_key(row)), None)
        amount = row.quantity if row.household_id else row.quantity.quantize(Decimal("0.1"), rounding=ROUND_UP)
        previous = target.quantity if target else Decimal(0)
        if row.household_id:
            if previous + amount >= Decimal("10000000"):
                raise ValidationError("The resulting stock quantity is too large.")
            if target:
                target.quantity += amount
                target.save(update_fields=["quantity", "updated_at"])
            else:
                target = HouseholdItem.objects.create(household=row.household, author=user, name=row.name,
                                                      unit=row.unit, quantity=amount)
            revision = target.updated_at.isoformat()
        else:
            target = change_inventory(
                user=user, action="edit" if target else "add",
                item_id=target.pk if target else None, expected_revision=target.revision if target else None,
                values={"quantity": previous + amount} if target else
                       {"quantity": amount, "name": row.name, "unit": row.unit[:32], "is_food": True},
                source="shopping",
            )
            revision = target.revision
        row.stock_change = {"id": target.pk, "revision": revision, "before": str(previous)}
    row.bought_at, row.bought_by = timezone.now(), user
    row.save(update_fields=["bought_at", "bought_by", "stock_change"])


def undo_purchase(row, user):
    change = row.stock_change
    if change:
        item = stock_items(user, row.household).select_for_update().filter(pk=change["id"]).first()
        revision = (item.updated_at.isoformat() if row.household_id else item.revision) if item else None
        if revision != change["revision"]:
            raise ValidationError("Stock changed since this purchase. Adjust the inventory directly.")
        if row.household_id:
            item.quantity = Decimal(change["before"])
            item.save(update_fields=["quantity", "updated_at"])
        else:
            change_inventory(user=user, action="edit", item_id=item.pk, expected_revision=item.revision,
                             values={"quantity": Decimal(change["before"])}, source="shopping undo")
    row.bought_at = row.bought_by = None
    row.stock_change = {}
    row.save(update_fields=["bought_at", "bought_by", "stock_change"])


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def personal_shopping(request):
    rows = request.user.personal_shopping_items
    action = request.POST.get("action")
    form = ShoppingForm(request.POST if action == "add" else None)
    form.fields["unit"].max_length = 32
    if request.method == "POST":
        if action == "add" and form.is_valid():
            row = form.save(commit=False)
            row.user = request.user
            row.save()
            return redirect("personal_shopping")
        if action in {"buy", "stock", "undo", "remove"}:
            raw = request.POST.get("item", "")
            row = get_object_or_404(rows.select_for_update(), pk=raw if raw.isascii() and raw.isdecimal() and len(raw) <= 18 else None)
            try:
                if action == "undo" and row.bought_at:
                    undo_purchase(row, request.user)
                elif action in {"buy", "stock"} and not row.bought_at:
                    mark_bought(row, request.user, action == "stock")
                elif action == "remove" and not row.bought_at:
                    row.delete()
                else:
                    raise ValidationError("This shopping item changed. Reload the list.")
            except ValidationError as error:
                messages.error(request, error.messages[0])
            return redirect("personal_shopping")
    return render(request, "core/household_shopping.html", {
        "form": form, "open_items": rows.filter(bought_at__isnull=True).order_by("created_at", "pk"),
        "bought": rows.filter(bought_at__isnull=False).order_by("-bought_at", "-pk")[:35],
    })
