from collections import defaultdict
from fractions import Fraction
import re

from .models import InventoryItem


UNIT_ALIASES = {
    "": "count", "counts": "count", "each": "count",
    "cups": "cup", "grams": "g", "gram": "g", "kg": "kg",
    "ounces": "oz", "ounce": "oz", "lbs": "lb", "pounds": "lb",
    "tablespoons": "tbsp", "teaspoons": "tsp",
}


def normalized(value):
    return " ".join(value.casefold().split())


def unit_key(value):
    key = normalized(value).rstrip(".")
    return UNIT_ALIASES.get(key, key)


def amount_value(value):
    pieces = value.split()
    if not pieces or any(not re.fullmatch(r"[0-9]+(?:[./][0-9]+)?", part) for part in pieces):
        return None
    try:
        return sum((Fraction(part) for part in pieces), Fraction())
    except ZeroDivisionError:
        return None


def pantry_stock(user):
    stock = defaultdict(dict)
    items = InventoryItem.objects.filter(user=user, is_food=True, archived=False, quantity__gt=0)
    for name, unit, quantity in items.values_list("name", "unit", "quantity"):
        units = stock[normalized(name)]
        key = unit_key(unit)
        units[key] = units.get(key, Fraction()) + Fraction(quantity)
    return stock


def recipe_stock(recipe, stock):
    missing = {}
    check = {}
    needed = defaultdict(Fraction)
    for ingredient in recipe.ingredients.all():
        if ingredient.optional:
            continue
        name = normalized(ingredient.name)
        if not stock.get(name):
            missing[name] = ingredient.name
            continue
        unit = unit_key(ingredient.unit)
        amount = amount_value(ingredient.amount)
        if amount is None or amount <= 0 or unit not in stock[name]:
            check[name] = ingredient.name
            continue
        needed[name, unit] += amount
        if needed[name, unit] > stock[name][unit]:
            missing[name] = ingredient.name
    return {
        "missing": list(missing.values()),
        "check": [label for name, label in check.items() if name not in missing],
        "ready": not missing and not check and bool(needed),
    }
