from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone

from .mobile import push_endpoint_allowed
from .reminders import reminder_entries
from .site_models import SiteControl
from .workflow_models import PushDevice, ReminderDelivery, ReminderPreferences


def during_quiet_hours(now, start, end):
    if start is None or end is None or start == end:
        return False
    return start <= now < end if start < end else now >= start or now < end


def push_reminders(user):
    from pywebpush import webpush, WebPushException

    from requests import Session

    sent = 0
    with Session() as session:
        session.max_redirects = 0
        for device in PushDevice.objects.filter(user=user):
            if not push_endpoint_allowed(device.endpoint):
                continue
            try:
                webpush(
                    subscription_info={"endpoint": device.endpoint, "keys": device.keys},
                    data='{"kind":"reminders"}', vapid_private_key=settings.LIFEOPS_VAPID_PRIVATE_KEY,
                    vapid_claims={"sub": settings.LIFEOPS_VAPID_SUBJECT}, timeout=10, ttl=300,
                    requests_session=session,
                )
                sent += 1
            except WebPushException as error:
                if error.response is not None and error.response.status_code in {404, 410}:
                    device.delete()
                    continue
                raise
    return sent


def deliver_notifications(*, now=None, on_error):
    now = timezone.localtime(now)
    site = SiteControl.objects.filter(pk=1).first()
    sent = 0
    preferences = ReminderPreferences.objects.select_related("user").filter(user__is_active=True)
    for prefs in preferences:
        if during_quiet_hours(now.time(), prefs.quiet_start, prefs.quiet_end):
            continue
        if prefs.muted_until and prefs.muted_until >= now.date():
            continue
        channels = []
        if prefs.email_delivery and prefs.user.email and settings.LIFEOPS_EMAIL_DELIVERY_ENABLED:
            channels.append("email")
        if (prefs.push_delivery and settings.LIFEOPS_VAPID_PRIVATE_KEY and settings.LIFEOPS_VAPID_SUBJECT
                and PushDevice.objects.filter(user=prefs.user).exists()):
            channels.append("push")
        if not channels:
            continue
        rows = [row for row in reminder_entries(SimpleNamespace(user=prefs.user, site_control=site), external=True) if not row["read"]]
        immediate = [(row["key"], [row], "LifeOps reminder") for row in rows if not row["digest"]]
        digest = [row for row in rows if row["digest"]]
        if digest and now.time() >= prefs.digest_at:
            immediate.append((f"digest:{now.date().isoformat()}", digest, "LifeOps daily digest"))
        for key, entries, subject in immediate:
            for channel in channels:
                record, created = ReminderDelivery.objects.get_or_create(user=prefs.user, key=key, channel=channel)
                if not created:
                    continue
                try:
                    if channel == "email":
                        link = settings.LIFEOPS_PUBLIC_URL + reverse("reminder_inbox")
                        count = send_mail(subject, f"You have {len(entries)} reminder(s). Open LifeOps to review them.\n{link}",
                                          settings.DEFAULT_FROM_EMAIL, [prefs.user.email])
                    else:
                        count = push_reminders(prefs.user)
                except Exception as error:
                    on_error(channel, prefs.user_id, type(error).__name__)
                    count = 0
                if count:
                    sent += count
                else:
                    record.delete()
    ReminderDelivery.objects.filter(key__startswith="digest:", sent_at__lt=now - timedelta(days=45)).delete()
    return sent
