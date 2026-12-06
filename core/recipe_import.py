import json
import re
from html.parser import HTMLParser

from django.core.exceptions import ValidationError


class RecipeScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and (dict(attrs).get("type") or "").lower() == "application/ld+json":
            self.active = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.scripts.append(data)


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def clean_text(value):
    if not isinstance(value, str):
        return ""
    parser = PlainText()
    parser.feed(value)
    return " ".join(" ".join(parser.parts).split())


def nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from nodes(item)
    elif isinstance(value, dict):
        yield value
        yield from nodes(value.get("@graph"))


def kind(node, name):
    types = node.get("@type", [])
    return name in (types if isinstance(types, list) else [types])


def instruction_lines(value):
    if isinstance(value, list):
        for item in value:
            yield from instruction_lines(item)
    elif isinstance(value, dict):
        yield from instruction_lines(value.get("itemListElement") or value.get("text"))
    elif isinstance(value, str):
        for line in value.splitlines():
            text = clean_text(line)
            if text:
                yield f"{text} |" if "|" in text else text


def minutes(value):
    match = re.fullmatch(r"PT(?:(\d{1,4})H)?(?:(\d{1,4})M)?", str(value))
    if match:
        return int(match[1] or 0) * 60 + int(match[2] or 0)
    return None


def nutrition_value(value, units):
    match = re.fullmatch(r"(\d{1,9})(?:\.(\d{1,3}))?\s*([a-zA-Z]*)", str(value).strip())
    if match and match[3].lower() in units:
        return int(match[1]) + int(bool(match[2]) and int(match[2][0]) >= 5)
    return None


def ingredient_line(value):
    text = clean_text(value).replace("|", "/")
    fractions = {"¼": "1/4", "½": "1/2", "¾": "3/4", "⅓": "1/3", "⅔": "2/3",
                 "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}
    for symbol, fraction in fractions.items():
        text = text.replace(symbol, f" {fraction}")
    text = " ".join(text.split())
    match = re.fullmatch(
        r"(\d+(?:\.\d+|/\d+)?(?:\s+\d+/\d+)?)\s+"
        r"(?:(cups?|tbsp\.?|tsp\.?|tablespoons?|teaspoons?|g|kg|oz\.?|lbs?\.?)\s+)?(.+)",
        text, re.IGNORECASE,
    )
    if match:
        return f"{match[3]} | {match[1]} | {match[2] or ''}".rstrip(" |")
    return text


def imported_recipe(text):
    if text.lstrip().startswith("<"):
        parser = RecipeScripts()
        parser.feed(text)
        sources = parser.scripts
    else:
        sources = [text]
    for source in sources:
        try:
            data = json.loads(source)
            recipe = next((item for item in nodes(data) if kind(item, "Recipe")), None)
        except (ValueError, RecursionError):
            continue
        if recipe:
            break
    else:
        raise ValidationError("No Schema.org Recipe data found. Paste recipe JSON-LD or page HTML containing it.")

    nutrition = recipe.get("nutrition")
    nutrition = nutrition if isinstance(nutrition, dict) else {}
    raw_ingredients = recipe.get("recipeIngredient")
    ingredients = [ingredient_line(row) for row in raw_ingredients] if isinstance(raw_ingredients, list) else []
    try:
        steps = list(instruction_lines(recipe.get("recipeInstructions")))
    except RecursionError:
        raise ValidationError("The instruction data is nested too deeply.")
    servings = recipe.get("recipeYield")
    if isinstance(servings, list):
        servings = servings[0] if servings else ""
    serving_match = re.fullmatch(r"(\d{1,4})(?:\s+servings?)?", str(servings).strip(), re.IGNORECASE)
    return {
        "title": clean_text(recipe.get("name")),
        "description": clean_text(recipe.get("description")),
        "servings": int(serving_match[1]) if serving_match else None,
        "prep_minutes": minutes(recipe.get("prepTime")),
        "cook_minutes": minutes(recipe.get("cookTime")),
        "ingredient_lines": "\n".join(filter(None, ingredients)),
        "step_lines": "\n".join(steps),
        "calories": nutrition_value(nutrition.get("calories"), {"kcal", "calories", ""}),
        "protein_grams": nutrition_value(nutrition.get("proteinContent"), {"g", "grams", ""}),
        "carbohydrate_grams": nutrition_value(nutrition.get("carbohydrateContent"), {"g", "grams", ""}),
        "fat_grams": nutrition_value(nutrition.get("fatContent"), {"g", "grams", ""}),
    }
