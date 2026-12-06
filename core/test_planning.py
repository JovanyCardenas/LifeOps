from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import ActivityEntry, BudgetCategory, Debt, MealPlan, ScheduleEvent
from .schedule_occurrences import schedule_occurrences
from .test_recipes import token_headers


pytestmark = pytest.mark.django_db


def test_repeating_schedule_local_time_scope_and_api(client):
    User = get_user_model()
    owner = User.objects.create_user("owner")
    other = User.objects.create_user("other")
    headers = token_headers(owner, ["schedule:read", "schedule:write"])
    zone = ZoneInfo("America/Los_Angeles")
    first = datetime(2026, 10, 26, 10, tzinfo=zone)
    ScheduleEvent.objects.create(user=other, title="Other account only event", starts_at=first, ends_at=first)
    response = client.post(reverse("connected_write", args=["schedule"]), {
        "request_id": str(uuid4()), "operation": "add", "values": {
            "title": "Lab", "starts_at": first.isoformat(),
            "ends_at": (first + timedelta(hours=1)).isoformat(),
            "repeat_frequency": "weekly", "repeat_until": "2026-11-09",
        },
    }, content_type="application/json", **headers)
    assert response.status_code == 201, response.content
    items = schedule_occurrences(owner, date(2026, 10, 26), date(2026, 11, 9))
    assert [item.starts_at.hour for item in items] == [10, 10, 10]
    assert items[0].starts_at.utcoffset() != items[1].starts_at.utcoffset()
    listing = reverse("connected_list", args=["schedule"])
    result = client.get(listing, {"start": "2026-10-26", "days": 15}, **headers).json()
    assert [row["title"] for row in result["records"]] == ["Lab", "Lab", "Lab"]
    assert len({row["id"] for row in result["records"]}) == 1
    client.force_login(owner)
    page = client.get(reverse("module_list", args=["schedule"]), {"start": "2026-10-26", "days": 30})
    assert page.status_code == 200
    assert b"Edit series" in page.content
    assert b"Other account only event" not in page.content


def test_finance_website_records_expense_and_payment(client):
    owner = get_user_model().objects.create_user("owner")
    other = get_user_model().objects.create_user("other")
    client.force_login(owner)
    category = BudgetCategory.objects.create(user=owner, name="Groceries", monthly_limit=100)
    debt = Debt.objects.create(user=owner, name="Card", balance=100)
    foreign = BudgetCategory.objects.create(user=other, name="Private")
    assert client.get(reverse("finance_event", args=["budget", foreign.pk])).status_code == 404
    for section, record in [("budget", category), ("debt", debt)]:
        url = reverse("finance_event", args=[section, record.pk])
        data = {
            "amount": "0.01", "date": "2026-11-20", "note": "Test",
            "revision": record.updated_at.isoformat(), "request_id": str(uuid4()),
        }
        assert client.get(url).status_code == 200
        result = client.post(url, data)
        assert result.status_code == 302, result.context["form"].errors if result.context else result.content
        assert client.post(url, data).status_code == 302
        event = ActivityEntry.objects.get(user=owner, section=section)
        assert event.after["event"]["amount"] == "0.01"
        assert client.get(reverse("module_list", args=[section])).status_code == 200
    category.refresh_from_db()
    debt.refresh_from_db()
    assert category.current_spend == Decimal("0.01")
    assert debt.balance == Decimal("100")


def test_meal_week_and_recipe_link(client):
    owner = get_user_model().objects.create_user("owner")
    client.force_login(owner)
    from django.utils import timezone

    today = timezone.localdate()
    MealPlan.objects.create(user=owner, meal_date=today, meal_type="dinner", recipe_name="Tostadas")
    MealPlan.objects.create(user=owner, meal_date=today + timedelta(days=7),
                            meal_type="lunch", recipe_name="Outside range")
    response = client.get(reverse("module_list", args=["meals"]), {"range": "week"})
    assert response.status_code == 200
    assert b"Find recipe" in response.content
    assert b"q=Tostadas" in response.content
    assert b"Outside range" not in response.content




def test_finance_summary_formats_money_and_explains_overspending(client):
    user = get_user_model().objects.create_user("owner")
    client.force_login(user)
    BudgetCategory.objects.create(
        user=user, name="Groceries", monthly_limit=Decimal("300"), current_spend=Decimal("383.59"),
    )
    Debt.objects.create(
        user=user, name="Card", balance=Decimal("1900.4"),
        minimum_payment=Decimal("62"), apr=Decimal("27.5"),
    )
    budget = client.get(reverse("module_list", args=["budget"]))
    assert budget.status_code == 200
    assert b"$383.59" in budget.content
    assert b"383.590000" not in budget.content
    assert b"Over limit by $83.59" in budget.content
    debt = client.get(reverse("module_list", args=["debt"]))
    assert debt.status_code == 200
    assert b"$1900.40" in debt.content
    assert b"$62.00 minimum" in debt.content
    assert b"27.50% APR" in debt.content


def test_dashboard_excludes_archived_stock_and_past_meals(client):
    from django.utils import timezone
    from .models import InventoryItem

    user = get_user_model().objects.create_user("owner")
    client.force_login(user)
    InventoryItem.objects.create(user=user, name="Archived", quantity=0, archived=True)
    MealPlan.objects.create(
        user=user, meal_date=timezone.localdate() - timedelta(days=1),
        meal_type="dinner", recipe_name="Past meal sentinel",
    )
    MealPlan.objects.create(
        user=user, meal_date=timezone.localdate(), meal_type="dinner", recipe_name="Tonight sentinel",
    )
    page = client.get(reverse("dashboard"))
    assert page.status_code == 200
    assert page.context["low_stock"] == 0
    assert b"Tonight sentinel" in page.content
    assert b"Past meal sentinel" not in page.content
