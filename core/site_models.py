from django.conf import settings
from django.db import models


class SiteControl(models.Model):
    LEVELS = [("blue", "Information"), ("green", "Success"), ("yellow", "Warning"), ("red", "Critical")]
    maintenance = models.BooleanField(default=False)
    maintenance_message = models.CharField(max_length=240, blank=True)
    disabled_features = models.JSONField(default=list, blank=True)
    banner = models.CharField(max_length=240, blank=True)
    banner_level = models.CharField(max_length=6, choices=LEVELS, default="blue")
    login_notice = models.TextField(max_length=1000, blank=True)


class SiteInvite(models.Model):
    issuer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    role = models.CharField(max_length=8, choices=[("member", "Member"), ("staff", "Staff")], default="member")
    email = models.EmailField(blank=True)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    expires_at = models.DateTimeField()
    claimed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class SiteAdminLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=40)
    details = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
