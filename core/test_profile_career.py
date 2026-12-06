from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import ActivityEntry, JobApplication, Profile


pytestmark = pytest.mark.django_db


def test_profile_validates_details_and_saves_shared_theme(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other", email="other@example.com")
    client.force_login(owner)
    url = reverse("profile_settings")
    assert client.get(url).status_code == 200
    details = {"display_name": "River", "role": "Developer", "theme": "dark"}
    invalid = client.post(url, {**details, "email": "invalid"})
    assert "email" in invalid.context["form"].errors
    assert Profile.objects.get(user=owner).theme == "system"

    assert client.post(url, {**details, "email": "owner@example.com", "user": other.pk}).status_code == 302
    owner.refresh_from_db()
    other.refresh_from_db()
    assert owner.email == "owner@example.com"
    assert other.email == "other@example.com"
    assert Profile.objects.get(user=owner).display_name == "River"
    assert b'data-theme="dark"' in client.get(reverse("dashboard_settings")).content


def test_profile_password_change_keeps_session_authenticated(client):
    user = get_user_model().objects.create_user("owner", password="original-password-123")
    client.force_login(user)
    url = reverse("profile_password_change")
    assert client.get(url).status_code == 200
    response = client.post(url, {
        "old_password": "original-password-123",
        "new_password1": "updated-password-456", "new_password2": "updated-password-456",
    }, follow=True)
    assert response.status_code == 200
    assert b"Password changed" in response.content
    user.refresh_from_db()
    assert user.check_password("updated-password-456")


def test_career_board_search_and_stage_history_are_private(client):
    users = get_user_model()
    owner = users.objects.create_user("owner")
    other = users.objects.create_user("other")
    hidden = JobApplication.objects.create(user=other, company="Private Employer", role="Private Engineer")
    client.force_login(owner)
    follow_up = timezone.localdate() + timedelta(days=3)
    response = client.post(reverse("module_add", args=["career"]), {
        "company": "Cascade", "role": "Engineer", "status": "saved",
        "follow_up_on": follow_up.isoformat(), "location": "Seattle",
        "posting_url": "https://example.com/job", "contact_name": "Jordan",
    })
    application = JobApplication.objects.get(user=owner)
    assert response.url == reverse("career_detail", args=[application.pk])
    board = client.get(reverse("module_list", args=["career"]))
    assert b"Cascade" in board.content
    assert b"Private Employer" not in board.content
    filtered = client.get(reverse("module_list", args=["career"]), {"view": "list", "q": "Seattle", "attention": "1"})
    assert list(filtered.context["page"]) == [application]
    assert client.get(reverse("career_detail", args=[hidden.pk])).status_code == 404
    assert client.post(reverse("career_stage", args=[hidden.pk]), {"status": "applied"}).status_code == 404

    change = client.post(reverse("career_stage", args=[application.pk]), {
        "status": "applied", "revision": application.updated_at.isoformat(),
    }, follow=True)
    assert change.status_code == 200
    assert b"Stage history" in change.content
    assert b"Jordan" in change.content
    application.refresh_from_db()
    assert application.applied_on == timezone.localdate()
    assert ActivityEntry.objects.filter(
        user=owner, section="career", record_id=application.pk, after__status="applied",
    ).exists()
