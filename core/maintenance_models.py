from django.conf import settings
from django.db import models

from .household_models import HouseholdExpense, HouseholdItem


class MaintenancePlan(models.Model):
    personal_item = models.ForeignKey("core.InventoryItem", null=True, blank=True, on_delete=models.CASCADE)
    shared_item = models.ForeignKey(HouseholdItem, null=True, blank=True, on_delete=models.CASCADE)
    title = models.CharField(max_length=120)
    due_on = models.DateField(null=True, blank=True)
    interval_days = models.PositiveSmallIntegerField(default=0)
    notes = models.TextField(max_length=1000, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(personal_item__isnull=False, shared_item__isnull=True)
                       | models.Q(personal_item__isnull=True, shared_item__isnull=False)),
            name="maintenance_has_one_inventory_item",
        )]


class MaintenanceService(models.Model):
    plan = models.ForeignKey(MaintenancePlan, on_delete=models.CASCADE, related_name="services")
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    performed_on = models.DateField()
    notes = models.TextField(max_length=1000, blank=True)


class InventoryWarranty(models.Model):
    personal_item = models.OneToOneField("core.InventoryItem", null=True, blank=True, on_delete=models.CASCADE)
    shared_item = models.OneToOneField(HouseholdItem, null=True, blank=True, on_delete=models.CASCADE)
    expires_on = models.DateField()
    provider = models.CharField(max_length=120, blank=True)
    notes = models.TextField(max_length=1000, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(personal_item__isnull=False, shared_item__isnull=True)
                       | models.Q(personal_item__isnull=True, shared_item__isnull=False)),
            name="warranty_has_one_inventory_item",
        )]


class PrivateDocument(models.Model):
    uploader = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    personal_item = models.ForeignKey("core.InventoryItem", null=True, blank=True, on_delete=models.CASCADE)
    shared_item = models.ForeignKey(HouseholdItem, null=True, blank=True, on_delete=models.CASCADE)
    expense = models.ForeignKey(HouseholdExpense, null=True, blank=True, on_delete=models.CASCADE)
    kind = models.CharField(max_length=12, choices=[("receipt", "Receipt"), ("manual", "Manual"), ("warranty", "Warranty")])
    filename = models.CharField(max_length=150)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(personal_item__isnull=False, shared_item__isnull=True, expense__isnull=True)
                       | models.Q(personal_item__isnull=True, shared_item__isnull=False, expense__isnull=True)
                       | models.Q(personal_item__isnull=True, shared_item__isnull=True, expense__isnull=False)),
            name="document_has_one_parent",
        )]


class SettlementConfirmation(models.Model):
    settlement = models.OneToOneField("core.HouseholdSettlement", on_delete=models.CASCADE, related_name="confirmation")
    confirmed_at = models.DateTimeField(auto_now_add=True)


class CapturedReceipt(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField(max_length=160)
    filename = models.CharField(max_length=150)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)
