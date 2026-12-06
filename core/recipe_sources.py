from http.client import HTTPSConnection, HTTPException
from io import BytesIO
import re
from time import monotonic
from urllib.parse import urljoin, urlsplit, urlunsplit

from django.core.exceptions import ValidationError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .recipe_import import ingredient_line


SUPPORTED_HOSTS = {
    "allrecipes.com", "www.allrecipes.com",
    "simplyrecipes.com", "www.simplyrecipes.com",
    "eatingwell.com", "www.eatingwell.com",
    "foodnetwork.com", "www.foodnetwork.com",
}
MAX_HTML_BYTES = 4 * 1024 * 1024


def trusted_recipe_url(url):
    try:
        parts = urlsplit(url)
        authority = parts.netloc.lower()
    except ValueError:
        authority = ""
    if authority not in SUPPORTED_HOSTS or parts.scheme != "https":
        raise ValidationError("Use an HTTPS recipe link from Allrecipes, Simply Recipes, EatingWell, or Food Network.")
    return parts


def fetch_recipe_page(url):
    deadline = monotonic() + 12
    for _ in range(4):
        parts = trusted_recipe_url(url)
        path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
        connection = HTTPSConnection(parts.netloc, timeout=4)
        try:
            connection.request("GET", path, headers={
                "User-Agent": "LifeOps recipe importer",
                "Accept": "*/*",
            })
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308} and response.getheader("Location"):
                url = urljoin(url, response.getheader("Location"))
                continue
            if response.status != 200:
                raise ValidationError("The recipe site did not return a page. Try uploading the saved HTML or a recipe PDF.")
            mime_type = response.headers.get_content_type()
            if mime_type not in {"text/html", "application/xhtml+xml"}:
                raise ValidationError("The recipe link must open an HTML page.")
            chunks = bytearray()
            while monotonic() < deadline and len(chunks) <= MAX_HTML_BYTES:
                chunk = response.read1(65536)
                if not chunk:
                    encoding = response.headers.get_content_charset() or "utf-8"
                    return chunks.decode(encoding, errors="replace"), parts.geturl()
                chunks.extend(chunk)
            raise ValidationError("The recipe page took too long or was too large to import.")
        except (OSError, HTTPException, LookupError) as error:
            raise ValidationError("Could not load the recipe page. Try uploading the saved HTML or a recipe PDF.") from error
        finally:
            connection.close()
    raise ValidationError("The recipe link redirected too many times.")


def pdf_recipe_text(data):
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted or len(reader.pages) > 12:
            raise ValidationError("Upload an unlocked recipe PDF with at most 12 pages.")
        return "\n".join(page.extract_text() for page in reader.pages)
    except (PyPdfError, ValueError, OverflowError, RecursionError, TypeError) as error:
        raise ValidationError("This PDF could not be read.") from error


def printed_recipe(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValidationError("This PDF has no selectable text. Use a text PDF, page link, or saved HTML.")
    ingredients = []
    steps = []
    heading = re.compile(r"^(ingredients|directions|instructions|method|steps|notes|nutrition(?: facts)?(?: per serving)?)\s*:?$", re.I)
    section = ""
    for line in lines[1:]:
        match = heading.fullmatch(line)
        if match:
            name = match[1].lower()
            section = "ingredients" if name == "ingredients" else (
                "steps" if name in {"directions", "instructions", "method", "steps"} else ""
            )
        elif section == "ingredients":
            ingredients.append(ingredient_line(line.lstrip("•- ")))
        elif section == "steps":
            step = re.sub(r"^(?:step\s+)?\d{1,3}[.):]\s*", "", line, flags=re.I)
            steps.append(f"{step} |" if "|" in step else step)
    if not ingredients or not steps:
        raise ValidationError("Look for a printable recipe with Ingredients and Directions headings.")
    return {
        "title": lines[0],
        "ingredient_lines": "\n".join(ingredients),
        "step_lines": "\n".join(steps),
    }
