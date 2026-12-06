from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import ActivityEntry, BudgetCategory, DashboardWidget, Profile, RecurringExpense, Requirement
from .recurring_expenses import post_due_expenses


pytestmark = pytest.mark.django_db


def test_dashboard_theme_and_widget_preferences_are_account_specific(client):
    users = get_user_model()
    user = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    client.force_login(user)
    settings = reverse("dashboard_settings")
    assert client.get(settings).status_code == 200
    widget = DashboardWidget.objects.get(user=user, key="requirements")
    response = client.post(settings, {"theme": "dark", f"visible_{widget.pk}": "on",
                                      f"position_{widget.pk}": "1"})
    assert response.status_code == 302
    assert Profile.objects.get(user=user).theme == "dark"
    assert b'data-theme="dark"' in client.get(reverse("messages_page")).content
    client.force_login(other)
    assert b'data-theme="system"' in client.get(reverse("dashboard")).content


def test_requirement_quick_complete_reopen_and_filters(client):
    users = get_user_model()
    user = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    requirement = Requirement.objects.create(user=user, title="Submit assignment", priority=4,
                                             notes="Course portal", due_at=timezone.now())
    hidden = Requirement.objects.create(user=other, title="Private assignment", priority=4)
    client.force_login(user)
    url = reverse("module_list", args=["requirements"])
    response = client.get(url, {"priority": "4", "q": "portal"})
    assert b"Submit assignment" in response.content
    assert b"Private assignment" not in response.content
    assert client.post(reverse("requirement_status", args=[hidden.pk]), {"status": "complete"}).status_code == 404
    status_url = reverse("requirement_status", args=[requirement.pk])
    assert client.post(status_url, {"status": "complete", "return_to": "dashboard"}).url == reverse("dashboard")
    requirement.refresh_from_db()
    assert requirement.completed and requirement.completed_at
    assert b"Submit assignment" in client.get(url, {"filter": "completed"}).content
    client.post(status_url, {"status": "reopen"})
    requirement.refresh_from_db()
    assert not requirement.completed and requirement.completed_at is None


def test_month_end_recurring_expenses_post_once_and_stay_private(client):
    users = get_user_model()
    user = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    category = BudgetCategory.objects.create(user=user, name="Rent", monthly_limit=1000)
    private = BudgetCategory.objects.create(user=other, name="Private")
    client.force_login(user)
    add_url = reverse("recurring_expense_add")
    form = {"name": "Rent", "amount": "600.00", "frequency": "monthly",
            "next_due": "2026-01-31", "active": "on"}
    assert "category" in client.post(add_url, {**form, "category": private.pk}).context["form"].errors
    assert client.post(add_url, {**form, "category": category.pk}).status_code == 302
    rule = RecurringExpense.objects.get()
    client.force_login(other)
    assert client.get(reverse("recurring_expense_edit", args=[rule.pk])).status_code == 404
    assert post_due_expenses(other, date(2026, 3, 31)) == 0
    assert post_due_expenses(user, date(2026, 3, 31)) == 3
    assert post_due_expenses(user, date(2026, 3, 31)) == 0
    assert set(ActivityEntry.objects.filter(user=user, section="budget", action="expense")
               .values_list("after__event__date", flat=True)) == {"2026-01-31", "2026-02-28", "2026-03-31"}
    category.refresh_from_db()
    rule.refresh_from_db()
    assert category.current_spend == Decimal("1800.00")
    assert rule.next_due == date(2026, 4, 30)
