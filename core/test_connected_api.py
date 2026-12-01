from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import ActivityEntry
from .test_recipes import token_headers


pytestmark = pytest.mark.django_db

CASES = [
    ("schedule", {"title": "Lab", "starts_at": "2026-11-20T10:00:00-08:00",
                  "ends_at": "2026-11-20T11:00:00-08:00"}, {"location": "Room 2"}),
    ("requirements", {"title": "Study"}, {"completed": True}),
    ("habits", {"name": "Walk"}, {"current_streak": 2}),
    ("budget", {"name": "Groceries"}, {"monthly_limit": "200.00"}),
    ("debt", {"name": "Demo card", "balance": "100.00"}, {"minimum_payment": "10.00"}),
    ("meals", {"meal_date": "2026-11-20", "meal_type": "dinner", "recipe_name": "Tostadas"},
     {"protein_grams": 20}),
    ("career", {"company": "Demo company", "role": "Developer"}, {"status": "applied"}),
]


def post_record(client, section, headers, operation, values, **extra):
    request_id = extra.pop("request_id", str(uuid4()))
    return client.post(
        reverse("connected_write", args=[section]),
        {"request_id": request_id, "operation": operation, "values": values, **extra},
        content_type="application/json", **headers,
    )


@pytest.mark.parametrize("section, create, edit", CASES)
def test_section_scopes_audit_and_conflicts(client, section, create, edit):
    User = get_user_model()
    owner = User.objects.create_user("owner")
    other = User.objects.create_user("other")
    writer = token_headers(owner, [f"{section}:read", f"{section}:write"])
    reader = token_headers(owner, [f"{section}:read"])
    stranger = token_headers(other, [f"{section}:read", f"{section}:write"])
    unrelated = token_headers(owner, ["inventory:read"])
    listing = reverse("connected_list", args=[section])
    assert client.get(listing, **unrelated).status_code == 403
    assert post_record(client, section, reader, "add", create).status_code == 403
    request_id = str(uuid4())
    created = post_record(client, section, writer, "add", create, request_id=request_id)
    assert created.status_code == 201, created.content
    original = created.json()["record"]
    second = post_record(client, section, writer, "add", create, request_id=request_id)
    assert second.json()["replayed"] is True
    assert second.json()["change_id"] == created.json()["change_id"]
    detail = reverse("connected_detail", args=[section, original["id"]])
    assert client.get(detail, **reader).json()["record"] == original
    assert client.get(detail, **stranger).status_code == 404
    assert client.get(listing, **stranger).json()["records"] == []
    kwargs = dict(id=original["id"], expected_revision=original["revision"])
    assert post_record(client, section, stranger, "edit", edit, **kwargs).status_code == 404
    assert post_record(client, section, writer, "edit", edit, **kwargs).status_code == 200
    assert post_record(client, section, writer, "edit", edit, **kwargs).status_code == 409
    assert ActivityEntry.objects.filter(user=owner, section=section).count() == 2
    history = reverse("connected_history", args=[section, original["id"]])
    assert len(client.get(history, **reader).json()["changes"]) == 2
    assert client.get(history, **stranger).status_code == 404
    assert client.get(listing, {"q": "impossible-match"}, **reader).json()["records"] == []


def test_expenses_and_payment_events(client):
    owner = get_user_model().objects.create_user("owner")
    headers = token_headers(owner, ["budget:write", "debt:write"])
    budget = post_record(client, "budget", headers, "add", {"name": "Food"}).json()["record"]
    card = post_record(client, "debt", headers, "add", {"name": "Card", "balance": "100.00"}).json()["record"]
    data = {"amount": "12.34", "date": "2026-11-20", "note": "Grocery run"}
    details = dict(id=budget["id"], expected_revision=budget["revision"], request_id=str(uuid4()))
    first = post_record(client, "budget", headers, "expense", data, **details)
    assert first.status_code == 200, first.content
    assert first.json()["record"]["current_spend"] == "12.34"
    assert post_record(client, "budget", headers, "expense", data, **details).json()["replayed"]
    payment = post_record(
        client, "debt", headers, "payment", {"amount": "10.00", "date": "2026-11-20"},
        id=card["id"], expected_revision=card["revision"],
    )
    assert payment.status_code == 200, payment.content
    assert payment.json()["record"]["balance"] == "100.00"
    assert payment.json()["record"]["event"]["amount"] == "10.00"


def test_message_participants_and_activity_privacy(client):
    User = get_user_model()
    sender = User.objects.create_user("sender")
    recipient = User.objects.create_user("recipient")
    other = User.objects.create_user("other")
    headers = token_headers(sender, ["messages:write", "messages:read"])
    reader = token_headers(recipient, ["messages:read"])
    stranger = token_headers(other, ["messages:read"])
    values = {"recipient": recipient.pk, "body": "Private demo message"}
    request_id = str(uuid4())
    sent = post_record(client, "messages", headers, "send", values, request_id=request_id)
    assert sent.status_code == 201, sent.content
    assert post_record(client, "messages", headers, "send", values, request_id=request_id).json()["replayed"]
    url = reverse("connected_detail", args=["messages", sent.json()["record"]["id"]])
    assert client.get(url, **reader).json()["record"]["body"] == values["body"]
    assert client.get(url, **stranger).status_code == 404
    client.force_login(other)
    response = client.get(reverse("connected_activity"))
    assert response.status_code == 200
    assert b"Private demo message" not in response.content
    client.force_login(sender)
    assert b"Private demo message" in client.get(reverse("connected_activity")).content

