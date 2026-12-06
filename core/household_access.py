import hashlib
import re
import secrets

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .household_models import Household, HouseholdMembership


def households_for(user):
    if not user.is_authenticated:
        return Household.objects.none()
    memberships = HouseholdMembership.objects.filter(user=user).values("household_id")
    return Household.objects.filter(Q(owner=user) | Q(pk__in=memberships))


def household_for(user, pk, *, owner=False, lock=False):
    records = Household.objects.filter(owner=user) if owner else households_for(user)
    if lock:
        records = records.select_for_update()
    return get_object_or_404(records, pk=pk)


def members_for(household, *, include_user=None):
    members = household.memberships.values("user_id")
    conditions = Q(pk=household.owner_id) | Q(pk__in=members)
    if include_user:
        conditions |= Q(pk=include_user)
    return get_user_model().objects.filter(conditions).order_by("username", "pk")


TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")


def make_credential():
    raw = secrets.token_urlsafe(32)
    return raw, credential_digest(raw)


def credential_digest(raw):
    if not raw or not TOKEN_FORMAT.fullmatch(raw):
        return ""
    return hashlib.sha256(raw.encode("ascii")).hexdigest()
