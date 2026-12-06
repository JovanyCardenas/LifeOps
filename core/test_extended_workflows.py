from datetime import time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from .household_models import Household, HouseholdExpense, HouseholdItem, HouseholdMembership, HouseholdTask
from .maintenance_models import MaintenancePlan, PrivateDocument
from .models import CookedMeal, InventoryItem, MealPlan, Recipe, RecipeIngredient, Requirement
from .reminder_delivery import deliver_notifications, during_quiet_hours
from .workflow_models import HouseholdSettlement, ReminderPreferences, ShoppingItem


pytestmark = pytest.mark.django_db


def user(name):
    return get_user_model().objects.create_user(name, f"{name}@example.test")


def url(name, *args):
    return reverse(name, args=args)


def pdf():
    return SimpleUploadedFile("receipt.pdf", b"%PDF-1.7\nreceipt", content_type="application/pdf")


def test_meal_preview_stock_purchase_undo_and_cooked_meal(client):
    owner, other = user("owner"), user("other")
    recipe = Recipe.objects.create(user=owner, title="Soup", servings=2)
    RecipeIngredient.objects.create(recipe=recipe, position=1, name="Carrot", amount="2", unit="count")
    meal = MealPlan.objects.create(user=owner, recipe=recipe, recipe_name="Soup", meal_type="dinner",
                                   meal_date=timezone.localdate(), servings=2)
    stock = InventoryItem.objects.create(user=owner, name="Carrot", quantity=1, is_food=True)
    InventoryItem.objects.create(user=other, name="Carrot", quantity=100, is_food=True)
    client.force_login(owner)
    review = url("meal_shopping_review")
    page = client.get(review)
    assert page.status_code == 200
    assert page.context["rows"][0]["missing"] == 1
    assert client.post(review, {"preview": page.context["preview"], "ingredients": ["0"]}).status_code == 302
    pending = ShoppingItem.objects.get(user=owner)
    assert pending.quantity == 1
    shopping = url("personal_shopping")
    assert client.get(shopping).status_code == 200
    assert client.post(shopping, {"action": "stock", "item": pending.pk}).status_code == 302
    stock.refresh_from_db()
    assert stock.quantity == 2
    assert client.post(shopping, {"action": "undo", "item": pending.pk}).status_code == 302
    stock.refresh_from_db()
    assert stock.quantity == 1
    assert client.post(shopping, {"action": "stock", "item": pending.pk}).status_code == 302
    cook = url("meal_cook", meal.pk)
    page = client.get(cook)
    assert page.context["rows"][0]["available"] == 2
    payload = {"preview": page.context["preview"], "ingredients": ["0"]}
    assert client.post(cook, payload).status_code == 302
    assert client.post(cook, payload).status_code == 200
    stock.refresh_from_db()
    assert stock.quantity == 0
    assert CookedMeal.objects.filter(meal=meal).count() == 1
    client.force_login(other)
    assert client.get(cook).status_code == 404
    assert client.post(shopping, {"action": "undo", "item": pending.pk}).status_code == 404


def test_household_review_receipts_and_settlement_confirmation(client):
    owner, member, outside = user("owner"), user("member"), user("outside")
    home = Household.objects.create(owner=owner, name="Home")
    HouseholdMembership.objects.create(household=home, user=member)
    today = timezone.localdate()
    HouseholdTask.objects.create(household=home, title="Clean windows", due_on=today)
    item = HouseholdItem.objects.create(household=home, name="Filters", quantity=0)
    bill = HouseholdExpense.objects.create(household=home, author=owner, payer=owner, title="Internet",
                                           spent_on=today, amount=30, repeat_frequency="monthly")
    HouseholdExpense.objects.create(household=home, author=owner, payer=owner, title="Next Wednesday",
                                    spent_on=today - timedelta(days=7), amount=10, repeat_frequency="weekly")
    payment = HouseholdSettlement.objects.create(household=home, sender=owner, recipient=member,
                                                amount=5, request_id=uuid4())
    client.force_login(member)
    week = client.get(url("household_week", home.pk))
    assert b"Clean windows" in week.content and b"Filters" in week.content
    month = client.get(url("household_reconciliation", home.pk))
    assert b"Internet" in month.content and month.context["expected_total"] >= 10
    assert client.post(url("household_expense_documents", home.pk, bill.pk),
                       {"action": "upload", "kind": "receipt", "file": pdf()}).status_code == 302
    doc = PrivateDocument.objects.get(expense=bill)
    download = url("household_expense_document", home.pk, bill.pk, doc.pk)
    assert client.get(download)["Content-Disposition"].startswith("attachment;")
    assert client.get(url("household_item_care_document", home.pk, item.pk, doc.pk)).status_code == 404
    balances = url("household_balances", home.pk)
    assert client.post(balances, {"action": "confirm", "payment": payment.pk}).status_code == 302
    assert payment.confirmation.confirmed_at
    client.force_login(owner)
    assert client.post(balances, {"action": "confirm", "payment": payment.pk}).status_code == 404
    client.force_login(outside)
    for route in (download, url("household_week", home.pk), url("household_reconciliation", home.pk)):
        assert client.get(route).status_code == 404


def test_maintenance_history_mobile_capture_and_document_privacy(client):
    owner, other = user("owner"), user("other")
    item = InventoryItem.objects.create(user=owner, name="Purifier")
    client.force_login(owner)
    care = url("inventory_care", item.pk)
    today = timezone.localdate()
    assert client.get(care).status_code == 200
    assert client.post(care, {"action": "plan", "title": "Change filter", "due_on": today,
                              "interval_days": 90}).status_code == 302
    plan = MaintenancePlan.objects.get(personal_item=item)
    assert client.post(care, {"action": "complete", "plan": plan.pk, "due": today,
                              "notes": "New filter"}).status_code == 302
    plan.refresh_from_db()
    assert plan.due_on == today + timedelta(days=90)
    assert plan.services.get().performed_by == owner
    assert client.post(care, {"action": "warranty", "expires_on": today, "provider": "Shop"}).status_code == 302
    assert client.post(care, {"action": "upload", "kind": "manual", "file": pdf()}).status_code == 302
    doc = url("inventory_care_document", item.pk, PrivateDocument.objects.get(personal_item=item).pk)
    quick = url("today_page")
    assert client.post(quick, {"kind": "receipt", "title": "Store", "receipt": pdf()}).status_code == 302
    assert client.post(quick, {"kind": "grocery", "title": "Apples", "quantity": "3"}).status_code == 302
    assert client.post(quick, {"kind": "recipe", "title": "Soup", "recipe_url": "https://example.test/soup"}).status_code == 302
    assert b"Captured receipts" in client.get(quick).content
    from .maintenance_models import CapturedReceipt
    receipt = url("quick_receipt", CapturedReceipt.objects.get(user=owner).pk)
    assert client.get(receipt).status_code == 200
    client.force_login(other)
    assert client.get(doc).status_code == 404
    assert client.get(receipt).status_code == 404
    assert client.get(url("mobile_manifest")).json()["start_url"] == quick
    assert client.get(url("mobile_worker")).status_code == 200


def test_snooze_quiet_hours_and_deduplicated_email(client, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.LIFEOPS_EMAIL_DELIVERY_ENABLED = True
    account = user("owner")
    now = timezone.localtime()
    Requirement.objects.create(user=account, title="Due", due_at=now, category="task")
    prefs = ReminderPreferences.objects.create(user=account, categories=["requirements"], email_delivery=True)
    client.force_login(account)
    inbox = url("reminder_inbox")
    key = client.get(inbox).context["entries"][0]["key"]
    assert client.post(inbox, {"action": "snooze_hour", "key": key}).status_code == 302
    assert client.get(inbox).context["unread"] == 0
    assert client.get(inbox, {"view": "snoozed"}).context["entries"][0]["key"] == key
    failures = []
    assert deliver_notifications(now=now, on_error=lambda *event: failures.append(event)) == 0
    client.post(inbox, {"action": "unsnooze", "key": key})
    assert during_quiet_hours(time(23), time(22), time(7))
    prefs.quiet_start = (now - timedelta(minutes=1)).time()
    prefs.quiet_end = (now + timedelta(minutes=1)).time()
    prefs.save()
    assert deliver_notifications(now=now, on_error=lambda *event: failures.append(event)) == 0
    prefs.quiet_start = prefs.quiet_end = None
    prefs.save()
    assert deliver_notifications(now=now, on_error=lambda *event: failures.append(event)) == 1
    assert deliver_notifications(now=now, on_error=lambda *event: failures.append(event)) == 0
    assert mail.outbox[0].to == [account.email] and not failures


def test_backup_replacement_recovery_and_cross_account_access(client):
    owner, outsider = user("owner"), user("outsider")
    item = InventoryItem.objects.create(user=owner, name="Spare cables", quantity=3)
    req = Requirement.objects.create(user=owner, title="Renew", category="task", notes="Backup notes")
    Requirement.objects.create(user=outsider, title="Hidden", category="task")
    client.force_login(owner)
    backup = client.get(url("backup_export"))
    assert b"Backup notes" in backup.content and b"Hidden" not in backup.content
    req.notes = "Updated"
    req.save()
    item.quantity = 1
    item.save()
    transfer = url("data_transfer")
    form = {"kind": "backup", "file": SimpleUploadedFile("lifeops.json", backup.content)}
    page = client.post(transfer, form)
    assert page.context["preview"], page.context["form"].errors
    pk = page.context["preview"].pk
    req.refresh_from_db()
    assert req.notes == "Updated"
    client.force_login(outsider)
    payload = {"action": "restore", "preview": pk, "replace": "yes"}
    assert client.post(transfer, payload).status_code == 404
    client.force_login(owner)
    assert client.post(transfer, payload).status_code == 302
    req.refresh_from_db()
    item.refresh_from_db()
    assert req.notes == "Backup notes" and item.quantity == Decimal("3")
    assert client.post(url("module_delete", "requirements", req.pk)).status_code == 302
    recover = url("recovery")
    page = client.get(recover)
    activity = page.context["deleted"][0]
    assert client.post(recover, {"activity": activity.pk}).status_code == 302
    assert Requirement.objects.filter(user=owner, title="Renew").exists()
    assert client.post(recover, {"activity": activity.pk}).status_code == 404


def test_browser_push_device_and_delivery_are_scoped_and_private(client, settings, monkeypatch):
    import pywebpush
    from .workflow_models import PushDevice

    settings.LIFEOPS_VAPID_PUBLIC_KEY = "test-public"
    settings.LIFEOPS_VAPID_PRIVATE_KEY = "test-private"
    settings.LIFEOPS_VAPID_SUBJECT = "mailto:lifeops@example.test"
    owner, other = user("owner"), user("other")
    now = timezone.localtime()
    Requirement.objects.create(user=owner, title="Personal reminder", due_at=now)
    ReminderPreferences.objects.create(user=owner, categories=["requirements"], push_delivery=True)
    endpoint = "https://fcm.googleapis.com/fcm/send/example-subscription"
    payload = {"endpoint": endpoint, "keys": {"auth": "a" * 22, "p256dh": "b" * 87}}
    client.force_login(owner)
    route = url("push_device")
    assert client.post(route, {**payload, "endpoint": "https://127.0.0.1/notify"},
                       content_type="application/json").status_code == 400
    assert client.post(route, payload, content_type="application/json").status_code == 200
    client.force_login(other)
    assert client.post(route, {"endpoint": endpoint, "remove": True},
                       content_type="application/json").status_code == 200
    assert PushDevice.objects.filter(user=owner, endpoint=endpoint).exists()
    calls = []
    monkeypatch.setattr(pywebpush, "webpush", lambda **kwargs: calls.append(kwargs))
    assert deliver_notifications(now=now, on_error=lambda *error: pytest.fail(str(error))) == 1
    assert deliver_notifications(now=now, on_error=lambda *error: pytest.fail(str(error))) == 0
    assert calls[0]["subscription_info"]["endpoint"] == endpoint
    assert "Personal reminder" not in calls[0]["data"]
    assert calls[0]["requests_session"].max_redirects == 0


def test_pwa_brand_assets_and_public_offline_shell(client):
    from pathlib import Path
    from struct import unpack

    from django.contrib.staticfiles import finders
    from .site_models import SiteControl

    SiteControl.objects.create(pk=1, maintenance=True)
    response = client.get(url("mobile_manifest"))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/manifest+json"
    manifest = response.json()
    assert manifest["id"] == "/" and manifest["display"] == "standalone"
    assert manifest["start_url"] == url("today_page")
    assert {icon["purpose"] for icon in manifest["icons"]} == {"any", "maskable"}
    for icon in manifest["icons"]:
        asset = Path(finders.find(icon["src"].split("/static/", 1)[1])).read_bytes()
        assert asset.startswith(bytes.fromhex("89504e470d0a1a0a"))
        dimensions = "x".join(str(size) for size in unpack(">II", asset[16:24]))
        assert dimensions == icon["sizes"]
    worker = client.get(url("mobile_worker"))
    assert worker["Content-Type"] == "application/javascript"
    assert b'credentials: "omit"' in worker.content
    offline = client.get(url("mobile_offline"))
    assert offline.status_code == 200 and b"Reconnect to open LifeOps" in offline.content
    login = client.get(url("login"))
    assert b"lifeops-mark-v2-32.png" in login.content
    assert b"lifeops-mark-v2-touch.png" in login.content
