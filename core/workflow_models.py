from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from .household_models import Household, HouseholdExpense, HouseholdTask


USER = settings.AUTH_USER_MODEL


class ShoppingItem(models.Model):
    household = models.ForeignKey(Household, null=True, blank=True, on_delete=models.CASCADE, related_name="shopping_items")
    user = models.ForeignKey(USER, null=True, blank=True, on_delete=models.CASCADE, related_name="personal_shopping_items")
    name = models.CharField(max_length=160)
    quantity = models.DecimalField(max_digits=9, decimal_places=2, default=1,
                                   validators=[MinValueValidator(Decimal("0.01"))])
    unit = models.CharField(max_length=35, default="count")
    claimed_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, related_name="+")
    bought_by = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, related_name="+")
    bought_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    stock_change = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(household__isnull=False, user__isnull=True)
                       | models.Q(household__isnull=True, user__isnull=False)),
            name="shopping_has_one_owner",
        )]


class CookedMeal(models.Model):
    meal = models.OneToOneField("core.MealPlan", on_delete=models.CASCADE, related_name="cooked")
    cooked_at = models.DateTimeField(auto_now_add=True)
    deducted = models.JSONField(default=list)


class ExpenseShare(models.Model):
    expense = models.ForeignKey(HouseholdExpense, on_delete=models.CASCADE, related_name="shares")
    member = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["expense", "member"], name="unique_expense_share_member")]


class HouseholdSettlement(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="settlements")
    sender = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    recipient = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    request_id = models.UUIDField(unique=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)


class ChoreRotation(models.Model):
    task = models.ForeignKey(HouseholdTask, on_delete=models.CASCADE, related_name="rotation")
    member = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    position = models.PositiveIntegerField()
    class Meta:
        ordering = ["position", "pk"]
        constraints = [models.UniqueConstraint(fields=["task", "member"], name="unique_chore_rotation_member")]


class ChoreHandoff(models.Model):
    task = models.ForeignKey(HouseholdTask, on_delete=models.CASCADE, related_name="handoffs")
    requested_by = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    recipient = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="chore_handoffs")
    original_assignee = models.ForeignKey(USER, null=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=240, blank=True)
    status = models.CharField(max_length=10, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["task"], condition=models.Q(status="pending"),
                                               name="unique_pending_chore_handoff")]


class ReminderPreferences(models.Model):
    user = models.OneToOneField(USER, on_delete=models.CASCADE, related_name="reminder_settings")
    categories = models.JSONField(default=list)
    digest_categories = models.JSONField(default=list)
    lead_days = models.PositiveSmallIntegerField(default=2)
    muted_until = models.DateField(null=True, blank=True)
    in_app = models.BooleanField(default=True)
    email_delivery = models.BooleanField(default=False)
    push_delivery = models.BooleanField(default=False)
    quiet_start = models.TimeField(null=True, blank=True)
    quiet_end = models.TimeField(null=True, blank=True)
    digest_at = models.TimeField(default="08:00")


class ReminderSnooze(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    key = models.CharField(max_length=150)
    until = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="unique_reminder_snooze")]


class PushDevice(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    endpoint = models.CharField(max_length=500)
    keys = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "endpoint"], name="unique_reminder_push_device")]


class ReminderDelivery(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    key = models.CharField(max_length=150)
    channel = models.CharField(max_length=8)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key", "channel"], name="unique_reminder_delivery")]


class ReminderReceipt(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=150)
    read_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="unique_reminder_receipt")]


class PersonalNote(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    title = models.CharField(max_length=160)
    body = models.TextField(blank=True, max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)


class CalendarFeed(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    household = models.ForeignKey(Household, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=80)
    category = models.CharField(max_length=20, blank=True)
    digest = models.CharField(max_length=64, unique=True)
    nonce = models.CharField(max_length=64)
    include_location = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class RestorePreview(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    rows = models.JSONField()
    comparison = models.JSONField()
    expires_at = models.DateTimeField()


class RecoveryReceipt(models.Model):
    activity = models.OneToOneField("core.ActivityEntry", on_delete=models.CASCADE, related_name="recovery")
    restored_at = models.DateTimeField(auto_now_add=True)
    restored_id = models.PositiveBigIntegerField()
