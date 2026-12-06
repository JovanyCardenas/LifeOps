from uuid import uuid4

from django.conf import settings
from django.db import models

from .household_models import Household, HouseholdTask


USER = settings.AUTH_USER_MODEL


class AwayPeriod(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="away_periods")
    member = models.ForeignKey(USER, on_delete=models.CASCADE)
    starts_on = models.DateField()
    ends_on = models.DateField()
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["starts_on", "pk"]
        constraints = [models.CheckConstraint(condition=models.Q(ends_on__gte=models.F("starts_on")),
                                              name="away_period_dates_ordered")]


class AwayCoverage(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    chore = models.ForeignKey(HouseholdTask, on_delete=models.CASCADE, related_name="coverage_requests")
    generated_chore = models.ForeignKey(HouseholdTask, null=True, on_delete=models.SET_NULL, related_name="+")
    planned = models.BooleanField(default=False)
    due_on = models.DateField()
    requester = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    original_assignee = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    recipient = models.ForeignKey(USER, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=12, default="pending", choices=[
        ("pending", "Pending"), ("accepted", "Accepted"), ("declined", "Declined"),
        ("cancelled", "Cancelled"), ("expired", "Expired"),
    ])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["chore", "due_on", "planned"], condition=models.Q(status__in=["pending", "accepted"]),
            name="unique_active_away_coverage",
        )]


class HandbookEntry(models.Model):
    CATEGORIES = [
        ("appliances", "Appliances"), ("emergency", "Emergency contacts"), ("routines", "Trash and routines"),
        ("move_in", "Move-in"), ("pets", "Pet care"), ("other", "Other"),
    ]
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="handbook_entries")
    author = models.ForeignKey(USER, null=True, on_delete=models.SET_NULL)
    title = models.CharField(max_length=120)
    category = models.CharField(max_length=14, choices=CATEGORIES)
    body = models.TextField(max_length=8000)
    checklist = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.title


class HandbookGuestLink(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="handbook_guest_links")
    label = models.CharField(max_length=80)
    digest = models.CharField(max_length=64, unique=True)
    pages = models.JSONField()
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)


class PersonalRenewal(models.Model):
    KINDS = [
        ("id", "Passport or ID"), ("license", "License or permit"),
        ("subscription", "Subscription"), ("trial", "Free trial"),
        ("insurance", "Insurance"), ("other", "Other"),
    ]
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    title = models.CharField(max_length=150)
    kind = models.CharField(max_length=16, choices=KINDS)
    due_on = models.DateField()
    cancel_by = models.DateField(null=True, blank=True)
    lead_days = models.PositiveSmallIntegerField(default=30)
    repeat = models.CharField(max_length=8, default="none", choices=[
        ("none", "One time"), ("monthly", "Monthly"), ("yearly", "Yearly"),
    ])
    repeat_anchor = models.DateField(null=True)
    notes = models.TextField(max_length=3000, blank=True)
    steps = models.JSONField(default=list, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.title


class RenewalHistory(models.Model):
    renewal = models.ForeignKey(PersonalRenewal, on_delete=models.CASCADE, related_name="history")
    due_on = models.DateField()
    outcome = models.CharField(max_length=10, choices=[("renewed", "Renewed"), ("cancelled", "Cancelled")])
    notes = models.CharField(max_length=500, blank=True)
    recorded_at = models.DateTimeField(auto_now_add=True)


class RenewalDocument(models.Model):
    renewal = models.ForeignKey(PersonalRenewal, on_delete=models.CASCADE, related_name="documents")
    filename = models.CharField(max_length=150)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)


class ProjectTemplate(models.Model):
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    title = models.CharField(max_length=140)
    description = models.TextField(max_length=1500, blank=True)
    steps = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.title


class PersonalProject(models.Model):
    launch_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    user = models.ForeignKey(USER, on_delete=models.CASCADE)
    title = models.CharField(max_length=140)
    description = models.TextField(max_length=1500, blank=True)
    starts_on = models.DateField()
    deadline = models.DateField(null=True, blank=True)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class ProjectStep(models.Model):
    project = models.ForeignKey(PersonalProject, on_delete=models.CASCADE, related_name="steps")
    requirement = models.OneToOneField("core.Requirement", null=True, on_delete=models.SET_NULL)
    title = models.CharField(max_length=160)
    kind = models.CharField(max_length=12, choices=[("task", "Task"), ("milestone", "Milestone")])
    due_on = models.DateField()
    position = models.PositiveSmallIntegerField()
    completed = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "pk"]
