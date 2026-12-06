from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import BudgetCategory, Habit, HabitCheckIn


pytestmark = pytest.mark.django_db


def test_budget_only_counts_expenses_in_the_selected_month(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    category = BudgetCategory.objects.create(user=owner, name="Food", monthly_limit=100, current_spend=20)
    BudgetCategory.objects.create(user=other, name="Other budget", monthly_limit=400)
    client.force_login(owner)
    for day, amount in [("2026-12-31", "12.50"), ("2027-01-01", "30.00")]:
        url = reverse("finance_event", args=["budget", category.pk])
        response = client.post(url, {
            "amount": amount, "date": day, "revision": category.updated_at.isoformat(),
            "request_id": str(uuid4()),
        })
        assert response.status_code == 302
        category.refresh_from_db()
    page = client.get(reverse("module_list", args=["budget"]), {"month": "2027-01-01"})
    assert page.context["spent_total"] == Decimal("30.00")
    assert page.context["rows"][0]["adjustment"] == Decimal("20.00")
    assert page.context["limit_total"] == Decimal("100")
    assert [row["date"] for row in page.context["expenses"]] == ["2027-01-01"]
    assert b"Other budget" not in page.content


def test_habit_checkin_is_private_idempotent_and_undoable(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    habit = Habit.objects.create(user=owner, name="Read", target_per_week=2)
    other_habit = Habit.objects.create(user=other, name="Private habit")
    date_value = timezone.localdate()
    payload = {"date": date_value.isoformat(), "status": "done"}
    client.force_login(owner)
    assert client.post(reverse("habit_check_in", args=[other_habit.pk]), payload).status_code == 404
    target = reverse("habit_check_in", args=[habit.pk])
    for _ in range(2):
        response = client.post(target, payload)
        assert response.status_code == 302
    assert HabitCheckIn.objects.filter(habit=habit).count() == 1
    page = client.get(response.url)
    assert page.context["rows"][0]["streak"] == 1
    assert b"Private habit" not in page.content
    assert client.post(target, {**payload, "date": (date_value + timedelta(days=1)).isoformat()}).status_code == 400
    assert client.post(target, {**payload, "status": "undo"}).status_code == 302
    assert not HabitCheckIn.objects.filter(habit=habit).exists()
