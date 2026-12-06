from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .household_access import credential_digest, household_for, make_credential
from .household_models import HouseholdAccessToken
from .household_records import SECTIONS, records_for
from .household_views import page_context
from .share_access import may_issue_credentials


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def household_tokens(request, pk):
    household = household_for(request.user, pk, owner=True)
    raw = error = None
    if request.method == "POST":
        if not may_issue_credentials(request.user):
            raise Http404
        label = request.POST.get("label", "").strip()
        scopes = [key for key in SECTIONS if key in request.POST.getlist("scopes")]
        if 1 <= len(label) <= 60 and scopes:
            raw, digest = make_credential()
            household.access_tokens.create(label=label, digest=digest, scopes=scopes)
        else:
            error = "Enter a name up to 60 characters and select at least one section."
    return render(request, "core/household_tokens.html", {
        **page_context(request, household, "tokens"), "tokens": household.access_tokens.all(),
        "raw_token": raw, "error": error, "can_issue": may_issue_credentials(request.user),
    })


@login_required
@require_POST
def household_token_revoke(request, pk, token_id):
    household = household_for(request.user, pk, owner=True)
    if not household.access_tokens.filter(pk=token_id, revoked_at__isnull=True).update(revoked_at=timezone.now()):
        raise Http404
    return redirect("household_tokens", pk=pk)


@never_cache
@require_safe
def household_api(request, pk, section):
    scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
    digest = credential_digest(raw) if scheme.lower() == "bearer" else ""
    access = HouseholdAccessToken.objects.select_related("household__owner").filter(
        digest=digest, revoked_at__isnull=True, household_id=pk, household__owner__is_active=True,
    ).first()
    if not access or not may_issue_credentials(access.household.owner):
        return JsonResponse({"error": "Unauthorized."}, status=401, headers={"WWW-Authenticate": "Bearer"})
    if section not in SECTIONS:
        return JsonResponse({"error": "Unknown household section."}, status=404)
    if section not in access.scopes:
        return JsonResponse({"error": "This token cannot read that section."}, status=403)
    queryset = records_for(access.household, section)
    query = request.GET.get("q", "").strip()[:160]
    if query:
        field = "name" if section == "inventory" else "title"
        queryset = queryset.filter(**{f"{field}__icontains": query})
    try:
        page_size = int(request.GET.get("page_size", 50))
        if not 1 <= page_size <= 100:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({"error": "Use page_size from 1 to 100."}, status=400)
    page = Paginator(queryset.values(*SECTIONS[section].api_fields), page_size).get_page(request.GET.get("page"))
    now = timezone.now()
    cutoff = now - timedelta(minutes=5)
    if access.last_used_at is None or access.last_used_at < cutoff:
        HouseholdAccessToken.objects.filter(pk=access.pk, revoked_at__isnull=True).filter(
            Q(last_used_at__isnull=True) | Q(last_used_at__lt=cutoff)
        ).update(last_used_at=now)
    return JsonResponse({
        "household": access.household.name, "section": section, "records": list(page),
        "next_page": page.next_page_number() if page.has_next() else None,
    })
