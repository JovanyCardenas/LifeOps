from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator

User = get_user_model()

class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    display_name = models.CharField(max_length=120, blank=True)
    role = models.CharField(max_length=120, blank=True)
    THEME_CHOICES = [("system", "Use device setting"), ("light", "Light"), ("dark", "Dark")]
    theme = models.CharField(max_length=6, choices=THEME_CHOICES, default="system")
    sidebar_preferences = models.JSONField(default=dict, blank=True)
    def __str__(self): return self.display_name or self.user.username

class DashboardWidget(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    key = models.CharField(max_length=40)
    visible = models.BooleanField(default=True)
    position = models.PositiveIntegerField(default=0)
    class Meta:
        unique_together = ('user','key')
        ordering = ['position','id']

class OwnedModel(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        abstract = True

class SharedDisplay(OwnedModel):
    MODES = [("tv", "TV · read only"), ("tablet", "Tablet · interactive")]
    VIEWS = [("list", "Schedule list"), ("week", "Week"), ("month", "Month")]
    name = models.CharField(max_length=80)
    household = models.ForeignKey("Household", on_delete=models.CASCADE, null=True, blank=True,
                                  related_name="displays", editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token_nonce = models.CharField(max_length=64, blank=True, editable=False)
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)
    expires_on = models.DateField(null=True, blank=True)
    mode = models.CharField(max_length=6, choices=MODES, default="tv")
    calendar_view = models.CharField(max_length=5, choices=VIEWS, default="week")
    category = models.CharField(max_length=20, blank=True)
    time_zone = models.CharField(max_length=80, default="America/Los_Angeles")
    show_calendar = models.BooleanField(default=True)
    show_clock = models.BooleanField(default=True)
    show_meals = models.BooleanField(default=False)
    show_weather = models.BooleanField(default=False)
    show_alerts = models.BooleanField(default=False)
    show_household_chores = models.BooleanField(default=False)
    show_household_notes = models.BooleanField(default=False)
    show_household_stock = models.BooleanField(default=False)
    announcement = models.CharField(max_length=200, blank=True)
    weather_place = models.CharField(max_length=80, blank=True)
    latitude = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    longitude = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class ScheduleEvent(OwnedModel):
    CATEGORIES=[('school','School'),('work','Work'),('personal','Personal')]
    title=models.CharField(max_length=180)
    category=models.CharField(max_length=20,choices=CATEGORIES,default='personal')
    starts_at=models.DateTimeField()
    ends_at=models.DateTimeField()
    location=models.CharField(max_length=180,blank=True)
    REPEAT_CHOICES = [
        ("none", "Does not repeat"), ("daily", "Daily"),
        ("weekdays", "Weekdays"), ("weekly", "Weekly"),
    ]
    repeat_frequency = models.CharField(
        max_length=12, choices=REPEAT_CHOICES, default="none",
    )
    repeat_until = models.DateField(null=True, blank=True)
    class Meta: ordering=['starts_at']
    def __str__(self): return self.title

class Requirement(OwnedModel):
    CATEGORIES=[('assignment','Assignment'),('bill','Bill'),('task','Task'),('other','Other')]
    title=models.CharField(max_length=180)
    category=models.CharField(max_length=20,choices=CATEGORIES,default='task')
    due_at=models.DateTimeField(null=True,blank=True)
    completed=models.BooleanField(default=False)
    notes=models.TextField(blank=True)
    PRIORITIES = [(1, "Low"), (2, "Normal"), (3, "High"), (4, "Urgent")]
    priority = models.PositiveSmallIntegerField(choices=PRIORITIES, default=2)
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    class Meta: ordering=['completed','due_at','title']
    def __str__(self): return self.title

class Habit(OwnedModel):
    name=models.CharField(max_length=140)
    target_per_week=models.PositiveSmallIntegerField(default=3)
    current_streak=models.PositiveIntegerField(default=0)
    def __str__(self): return self.name

class HabitCheckIn(models.Model):
    habit = models.ForeignKey(Habit, on_delete=models.CASCADE, related_name="check_ins")
    date = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["habit", "date"], name="unique_habit_checkin_date"),
        ]


class BudgetCategory(OwnedModel):
    name=models.CharField(max_length=120)
    monthly_limit=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    current_spend=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    @property
    def remaining(self): return self.monthly_limit-self.current_spend

    @property
    def over_limit(self):
        return max(self.current_spend - self.monthly_limit, 0)
    def __str__(self): return self.name

class RecurringExpense(models.Model):
    FREQUENCIES = [("weekly", "Weekly"), ("biweekly", "Every two weeks"),
                   ("monthly", "Monthly"), ("yearly", "Yearly")]
    category = models.ForeignKey(BudgetCategory, on_delete=models.CASCADE, related_name="recurring_expenses")
    name = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    frequency = models.CharField(max_length=10, choices=FREQUENCIES, default="monthly")
    next_due = models.DateField()
    anchor_day = models.PositiveSmallIntegerField(editable=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["next_due", "pk"]
        indexes = [models.Index(fields=["active", "next_due"])]


class Debt(OwnedModel):
    name=models.CharField(max_length=120)
    balance=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    minimum_payment=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    apr=models.DecimalField(max_digits=6,decimal_places=2,default=0)
    def __str__(self): return self.name

NUTRITION_FIELDS = ("calories", "protein_grams", "carbohydrate_grams", "fat_grams")


class MealPlan(OwnedModel):
    MEAL_TYPES=[('breakfast','Breakfast'),('lunch','Lunch'),('dinner','Dinner'),('snack','Snack')]
    meal_date=models.DateField()
    meal_type=models.CharField(max_length=20,choices=MEAL_TYPES)
    recipe_name=models.CharField(max_length=180)
    recipe = models.ForeignKey("Recipe", null=True, blank=True, on_delete=models.SET_NULL)
    servings = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    calories = models.PositiveIntegerField(null=True, blank=True)
    protein_grams = models.PositiveIntegerField(null=True, blank=True)
    carbohydrate_grams = models.PositiveIntegerField(null=True, blank=True)
    fat_grams = models.PositiveIntegerField(null=True, blank=True)
    class Meta: ordering=['meal_date','meal_type']
    def __str__(self): return self.recipe_name

class Recipe(OwnedModel):
    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    servings = models.PositiveSmallIntegerField(null=True, blank=True)
    prep_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    cook_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    equipment = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    source_url = models.URLField(blank=True)
    calories = models.PositiveIntegerField("Calories per serving", null=True, blank=True)
    protein_grams = models.PositiveIntegerField("Protein per serving (g)", null=True, blank=True)
    carbohydrate_grams = models.PositiveIntegerField("Carbs per serving (g)", null=True, blank=True)
    fat_grams = models.PositiveIntegerField("Fat per serving (g)", null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)
    archived = models.BooleanField(default=False)

    class Meta:
        ordering = ["title", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(servings__isnull=True) | models.Q(servings__gte=1),
                name="recipe_servings_positive_or_unknown",
            ),
        ]

    def __str__(self):
        return self.title


class RecipeIngredient(models.Model):
    recipe = models.ForeignKey(
        Recipe,
        on_delete=models.CASCADE,
        related_name="ingredients",
    )
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=160)
    amount = models.CharField(max_length=32, blank=True)
    unit = models.CharField(max_length=32, blank=True)
    preparation = models.CharField(max_length=160, blank=True)
    optional = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "position"],
                name="recipe_ingredient_unique_position",
            ),
        ]

    def __str__(self):
        return self.name


class RecipeStep(models.Model):
    recipe = models.ForeignKey(
        Recipe,
        on_delete=models.CASCADE,
        related_name="steps",
    )
    position = models.PositiveIntegerField()
    instruction = models.TextField()
    timer_minutes = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "position"],
                name="recipe_step_unique_position",
            ),
        ]

    def __str__(self):
        return f"{self.recipe.title} - step {self.position}"


class ActivityEntry(OwnedModel):
    section = models.CharField(max_length=32)
    action = models.CharField(max_length=32)
    record_id = models.PositiveBigIntegerField()
    record_label = models.CharField(max_length=180)
    source = models.CharField(max_length=120)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    request_id = models.UUIDField(null=True, blank=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(
                fields=["user", "section", "-created_at"],
                name="activity_user_section_date",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "section", "request_id"],
                name="activity_unique_account_request",
            ),
        ]

    def __str__(self):
        return f"{self.section}: {self.action} {self.record_label}"

class JobApplication(OwnedModel):
    STATUSES = [
        ("saved", "Saved"), ("applied", "Applied"), ("interviewing", "Interviewing"),
        ("offer", "Offer"), ("accepted", "Accepted"), ("rejected", "Rejected"), ("withdrawn", "Withdrawn"),
    ]
    CLOSED_STATUSES = ("accepted", "rejected", "withdrawn")
    company=models.CharField(max_length=160)
    role=models.CharField(max_length=180)
    status=models.CharField(max_length=20,choices=STATUSES,default='saved')
    deadline=models.DateField(null=True,blank=True)
    follow_up_on = models.DateField("Follow-up date", null=True, blank=True)
    applied_on = models.DateField("Date applied", null=True, blank=True)
    posting_url = models.URLField("Job posting link", max_length=500, blank=True)
    location = models.CharField(max_length=160, blank=True)
    contact_name = models.CharField(max_length=140, blank=True)
    contact_email = models.EmailField(blank=True)
    notes=models.TextField(blank=True)
    class Meta: ordering=['-updated_at']
    def __str__(self): return f'{self.company} — {self.role}'

class InventoryItem(OwnedModel):
    name = models.CharField(max_length=160)
    location = models.CharField(max_length=160, blank=True)
    quantity = models.DecimalField(
        max_digits=10,
        decimal_places=1,
        default=1,
        validators=[MinValueValidator(0)],
    )
    reorder_threshold = models.PositiveIntegerField(default=0)

    is_food = models.BooleanField("Food item", default=False)
    unit = models.CharField(max_length=32, default="count")
    printed_date = models.DateField(blank=True, null=True)
    opened_on = models.DateField(blank=True, null=True)
    cooked_on = models.DateField(blank=True, null=True)
    frozen_on = models.DateField(blank=True, null=True)

    revision = models.PositiveIntegerField(default=0)
    archived = models.BooleanField(default=False)

    @property
    def low_stock(self):
        return self.quantity <= self.reorder_threshold

    def __str__(self):
        return self.name

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0),
                name="inventory_quantity_nonnegative",
            ),
        ]


class PantryProduct(OwnedModel):
    barcode = models.CharField(max_length=14)
    name = models.CharField(max_length=160)
    brand = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=80, blank=True)
    package_size = models.CharField(max_length=60, blank=True)
    allergens = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "barcode"], name="unique_pantry_barcode_per_user")]


class PantryLot(models.Model):
    item = models.OneToOneField(InventoryItem, on_delete=models.CASCADE, related_name="pantry_lot")
    product = models.ForeignKey(PantryProduct, null=True, blank=True, on_delete=models.SET_NULL, related_name="lots")
    lot_code = models.CharField(max_length=80, blank=True)
    notes = models.CharField(max_length=500, blank=True)


class PantryIntake(OwnedModel):
    request_id = models.UUIDField(unique=True)


class InventoryChange(OwnedModel):
    item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name="changes",
    )
    source = models.CharField(max_length=32)
    action = models.CharField(max_length=16)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    item_revision = models.PositiveIntegerField()
    request_id = models.UUIDField(null=True, blank=True, unique=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)
    undoes = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversal",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]

class InventoryAccessToken(OwnedModel):
    label = models.CharField(max_length=60)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    scopes = models.JSONField(default=list, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def allows(self, scope):
        return scope in self.scopes

    def __str__(self):
        return self.label

class Message(models.Model):
    updated_at = models.DateTimeField(auto_now=True)
    sender=models.ForeignKey(User,on_delete=models.CASCADE,related_name='sent_messages')
    recipient=models.ForeignKey(User,on_delete=models.CASCADE,related_name='received_messages')
    body=models.TextField()
    created_at=models.DateTimeField(auto_now_add=True)
    read_at=models.DateTimeField(null=True,blank=True)
    class Meta: ordering=['-created_at']
    def mark_read(self):
        if not self.read_at:
            self.read_at=timezone.now(); self.save(update_fields=['read_at', 'updated_at'])


from .household_models import (  # noqa: E402, F401
    Household, HouseholdAccessToken, HouseholdActivity, HouseholdEvent, HouseholdExpense, HouseholdInvite,
    HouseholdItem, HouseholdMembership, HouseholdMessage, HouseholdNote, HouseholdSidebarPreference, HouseholdTask,
)


from .site_models import SiteAdminLog, SiteControl, SiteInvite  # noqa: E402, F401


from .workflow_models import (  # noqa: E402, F401
    CalendarFeed, ChoreHandoff, ChoreRotation, CookedMeal, ExpenseShare, HouseholdSettlement, PersonalNote,
    PushDevice, RecoveryReceipt, RestorePreview, ReminderDelivery, ReminderPreferences, ReminderReceipt, ReminderSnooze, ShoppingItem,
)

from .maintenance_models import (  # noqa: E402, F401
    CapturedReceipt, InventoryWarranty, MaintenancePlan, MaintenanceService, PrivateDocument, SettlementConfirmation,
)

from .addon_models import (  # noqa: E402, F401
    AwayCoverage, AwayPeriod, HandbookEntry, HandbookGuestLink, PersonalProject, PersonalRenewal,
    ProjectStep, ProjectTemplate, RenewalDocument, RenewalHistory,
)


class AccountSession(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    key = models.CharField(max_length=40, unique=True)
    device = models.CharField(max_length=250, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
