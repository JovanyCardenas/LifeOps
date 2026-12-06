import hashlib
import secrets

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from .access_scopes import permission_rows, scopes_from_form

from .models import InventoryAccessToken
from .share_access import may_issue_credentials


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def inventory_tokens(request):
    if not may_issue_credentials(request.user):
        return render(request, "core/credentials_unavailable.html", {"feature": "Connected-tool tokens"})
    raw_token = None
    error = None
    selected_scopes = ["inventory:read"]

    if request.method == "POST":
        label = request.POST.get("label", "").strip()
        selected_scopes = scopes_from_form(request.POST)

        if not 1 <= len(label) <= 60:
            error = "Enter a token name up to 60 characters."
        elif not selected_scopes:
            error = "Select at least one permission to create a token."
        else:
            raw_token = secrets.token_urlsafe(32)
            InventoryAccessToken.objects.create(
                user=request.user,
                label=label,
                token_hash=hashlib.sha256(raw_token.encode("ascii")).hexdigest(),
                scopes=selected_scopes,
            )

    tokens = InventoryAccessToken.objects.filter(user=request.user)
    return render(
        request,
        "core/inventory_tokens.html",
        {
            "token_entries": [
                {"token": token, "rows": permission_rows(token.scopes)}
                for token in tokens
            ],
            "create_rows": permission_rows(selected_scopes),
            "raw_token": raw_token,
            "error": error,
            "api_url": request.build_absolute_uri(reverse("inventory_api_list")),
        },
        status=400 if error else 200,
    )

@login_required
@require_POST
def revoke_inventory_token(request, pk):
    if not may_issue_credentials(request.user):
        raise Http404
    updated = InventoryAccessToken.objects.filter(
        user=request.user,
        pk=pk,
        revoked_at__isnull=True,
    ).update(revoked_at=timezone.now())
    if not updated:
        raise Http404
    return redirect("inventory_tokens")

@login_required
@require_POST
def update_inventory_token_permissions(request, pk):
    if not may_issue_credentials(request.user):
        raise Http404

    updated = InventoryAccessToken.objects.filter(
        user=request.user,
        pk=pk,
        revoked_at__isnull=True,
    ).update(
        scopes=scopes_from_form(request.POST),
        updated_at=timezone.now(),
    )

    if not updated:
        raise Http404

    return redirect("inventory_tokens")