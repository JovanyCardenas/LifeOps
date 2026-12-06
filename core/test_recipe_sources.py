from io import BytesIO
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from .recipe_sources import fetch_recipe_page


def test_external_recipe_link_uses_existing_review_flow(client, db):
    client.force_login(get_user_model().objects.create_user("cook"))
    link = "https://www.allrecipes.com/recipe/123/rice/"
    html = """<script type="application/ld+json">
      {"@type":"Recipe","name":"Rice","recipeIngredient":["1 cup rice"],
       "recipeInstructions":["Simmer."]}
    </script>"""
    with patch("core.recipe_views.fetch_recipe_page", return_value=(html, link)) as fetch:
        response = client.post(reverse("recipe_import"), {"source_url": link})
    fetch.assert_called_once_with(link)
    assert response.context["form"].initial["title"] == "Rice"
    assert response.context["form"].initial["source_url"] == link


def test_recipe_fetch_ignores_redirects_outside_supported_sites():
    with patch("core.recipe_sources.HTTPSConnection") as connection:
        response = connection.return_value.getresponse.return_value
        response.status = 302
        response.getheader.return_value = "https://example.com/private"
        with pytest.raises(ValidationError, match="HTTPS recipe link"):
            fetch_recipe_page("https://www.allrecipes.com/recipe/123/")
        assert connection.call_count == 1


def test_printable_pdf_enters_recipe_review(client, db):
    client.force_login(get_user_model().objects.create_user("cook"))
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 14 TL 25 750 Td (Rice bowl) Tj T* "
                     b"(Ingredients) Tj T* (1 cup rice) Tj T* "
                     b"(Directions) Tj T* (1. Simmer.) Tj ET")
    page[NameObject("/Contents")] = content
    buffer = BytesIO()
    writer.write(buffer)
    upload = SimpleUploadedFile("rice.pdf", buffer.getvalue(), content_type="application/pdf")
    response = client.post(reverse("recipe_import"), {"source_file": upload})
    assert response.context["import_review"]
    assert response.context["form"].initial["ingredient_lines"] == "rice | 1 | cup"
    assert response.context["form"].initial["step_lines"] == "Simmer."
