from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Household(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="owned_households")
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class HouseholdMembership(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="household_memberships")
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["household", "user"], name="unique_household_member")]


class HouseholdInvite(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="invites")
    label = models.CharField(max_length=100, blank=True)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class HouseholdAccessToken(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="access_tokens")
    label = models.CharField(max_length=60)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    scopes = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class HouseholdRecord(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                               related_name="%(class)s_authored")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class HouseholdRepeatingRecord(HouseholdRecord):
    FREQUENCIES = [("none", "Does not repeat"), ("daily", "Daily"), ("weekly", "Weekly"),
                   ("biweekly", "Every two weeks"), ("monthly", "Monthly"), ("yearly", "Yearly")]
    repeat_frequency = models.CharField(max_length=9, choices=FREQUENCIES, default="none", blank=True)
    repeat_until = models.DateField(null=True, blank=True)
    recurrence_cursor = models.DateField(null=True, blank=True, editable=False)
    generated = models.BooleanField(default=False, editable=False)

    class Meta:
        abstract = True


class HouseholdTask(HouseholdRepeatingRecord):
    title = models.CharField(max_length=160)
    notes = models.TextField(blank=True, max_length=2000)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="assigned_household_tasks")
    due_on = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    rotation_cursor = models.PositiveIntegerField(default=0, editable=False)

    def __str__(self):
        return self.title


class HouseholdEvent(HouseholdRecord):
    FREQUENCIES = [("none", "Does not repeat"), ("daily", "Daily"), ("weekdays", "Weekdays"), ("weekly", "Weekly")]
    repeat_frequency = models.CharField(max_length=9, choices=FREQUENCIES, default="none", blank=True)
    repeat_until = models.DateField(null=True, blank=True)
    CATEGORIES = [("general", "General"), ("laundry", "Laundry"), ("maintenance", "Maintenance")]
    title = models.CharField(max_length=160)
    category = models.CharField(max_length=20, choices=CATEGORIES, default="general")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    location = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True, max_length=2000)

    def __str__(self):
        return self.title


class HouseholdNote(HouseholdRecord):
    title = models.CharField(max_length=160)
    body = models.TextField(max_length=4000)
    pinned = models.BooleanField(default=False)

    def __str__(self):
        return self.title


class HouseholdExpense(HouseholdRepeatingRecord):
    title = models.CharField(max_length=160)
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    spent_on = models.DateField()
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                              related_name="paid_household_expenses")
    notes = models.TextField(blank=True, max_length=1000)

    def __str__(self):
        return self.title


class HouseholdItem(HouseholdRecord):
    name = models.CharField(max_length=160)
    quantity = models.DecimalField(max_digits=9, decimal_places=2, default=1, validators=[MinValueValidator(0)])
    unit = models.CharField(max_length=35, default="count")
    location = models.CharField(max_length=120, blank=True)
    reorder_at = models.DecimalField(max_digits=9, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    notes = models.TextField(blank=True, max_length=1000)

    @property
    def low_stock(self):
        return self.quantity <= self.reorder_at

    def __str__(self):
        return self.name


class HouseholdMessage(HouseholdRecord):
    body = models.TextField(max_length=2000)


class HouseholdSidebarPreference(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="sidebar_preferences")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    layout = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["household", "user"], name="unique_household_sidebar_member")]


class HouseholdActivity(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="activity")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    section = models.CharField(max_length=20)
    action = models.CharField(max_length=32)
    record_id = models.PositiveBigIntegerField()
    title = models.CharField(max_length=180)
    revision = models.CharField(max_length=50, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["household", "-created_at"], name="home_activity_recent")]
