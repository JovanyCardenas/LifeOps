from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator

User = get_user_model()

class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    display_name = models.CharField(max_length=120, blank=True)
    role = models.CharField(max_length=120, blank=True)
    def __str__(self): return self.display_name or self.user.username

class DashboardWidget(models.Model):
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
    class Meta: ordering=['completed','due_at','title']
    def __str__(self): return self.title

class Habit(OwnedModel):
    name=models.CharField(max_length=140)
    target_per_week=models.PositiveSmallIntegerField(default=3)
    current_streak=models.PositiveIntegerField(default=0)
    def __str__(self): return self.name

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

class Debt(OwnedModel):
    name=models.CharField(max_length=120)
    balance=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    minimum_payment=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    apr=models.DecimalField(max_digits=6,decimal_places=2,default=0)
    def __str__(self): return self.name

class MealPlan(OwnedModel):
    MEAL_TYPES=[('breakfast','Breakfast'),('lunch','Lunch'),('dinner','Dinner'),('snack','Snack')]
    meal_date=models.DateField()
    meal_type=models.CharField(max_length=20,choices=MEAL_TYPES)
    recipe_name=models.CharField(max_length=180)
    protein_grams=models.PositiveIntegerField(default=0)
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
    STATUSES=[('saved','Saved'),('applied','Applied'),('interviewing','Interviewing'),('offer','Offer'),('rejected','Rejected')]
    company=models.CharField(max_length=160)
    role=models.CharField(max_length=180)
    status=models.CharField(max_length=20,choices=STATUSES,default='saved')
    deadline=models.DateField(null=True,blank=True)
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
    sender=models.ForeignKey(User,on_delete=models.CASCADE,related_name='sent_messages')
    recipient=models.ForeignKey(User,on_delete=models.CASCADE,related_name='received_messages')
    body=models.TextField()
    created_at=models.DateTimeField(auto_now_add=True)
    read_at=models.DateTimeField(null=True,blank=True)
    class Meta: ordering=['-created_at']
    def mark_read(self):
        if not self.read_at:
            self.read_at=timezone.now(); self.save(update_fields=['read_at'])
