import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import InventoryItem, PantryLot, PantryProduct


@pytest.mark.django_db
def test_batch_barcode_duplicates_products_and_private_details(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    route = reverse("pantry_scan")
    code = "036000291452"
    client.force_login(owner)
    invalid = client.post(route, {"action": "review", "codes": "036000291453"})
    assert invalid.context["queue"].errors
    page = client.post(route, {"action": "review", "codes": code + chr(10) + code})
    assert page.context["rows"].forms[0]["quantity"].value() == 2
    batch = {"action": "save", "batch": page.context["batch"], "items-TOTAL_FORMS": 1, "items-INITIAL_FORMS": 1,
             "items-0-barcode": code, "items-0-name": "Oats", "items-0-quantity": 2, "items-0-brand": "Sample",
             "items-0-category": "Grains", "items-0-package_size": "500 g", "items-0-lot_code": "A1",
             "items-0-printed_date": "2027-01-15"}
    client.force_login(other)
    assert client.post(route, batch).status_code == 200
    assert not InventoryItem.objects.exists()
    client.force_login(owner)
    assert client.post(route, batch).status_code == 302
    assert client.post(route, batch).status_code == 302
    lot = PantryLot.objects.get(item__user=owner)
    assert lot.item.quantity == 2 and lot.item.is_food and lot.lot_code == "A1"
    assert PantryProduct.objects.get(user=owner).package_size == "500 g"
    repeat = client.post(route, {"action": "review", "codes": code})
    assert repeat.context["rows"].forms[0]["name"].value() == "Oats"
    details = reverse("pantry_details", args=[lot.item_id])
    assert client.get(details).status_code == 200
    client.force_login(other)
    assert client.get(details).status_code == 404
    assert client.post(details, {"barcode": code}).status_code == 404
    page = client.post(route, {"action": "review", "codes": code})
    assert not page.context["rows"].forms[0]["name"].value()
