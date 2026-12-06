from datetime import timedelta
from io import StringIO
from urllib.parse import urlencode
from time import time

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.core.management import CommandError, call_command
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseBadRequest
from django.middleware.csrf import rotate_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .household_access import credential_digest, make_credential
from .site_controls import FEATURES, PREVIEW_EDIT_SECONDS, preview_can_edit
from .site_models import SiteAdminLog, SiteControl, SiteInvite
from .views import ensure_widgets


def audit(request, action, details=""):
    SiteAdminLog.objects.create(actor=request.user, action=action, details=str(details)[:200])


def admin_only(request, *, superuser=False):
    if not request.user.is_active or not request.user.is_staff or (superuser and not request.user.is_superuser):
        raise Http404


class SiteForm(forms.ModelForm):
    disabled_features = forms.MultipleChoiceField(
        label="Disabled features", choices=list(FEATURES.items()), widget=forms.CheckboxSelectMultiple, required=False,
    )

    class Meta:
        model = SiteControl
        fields = ["maintenance", "maintenance_message", "disabled_features", "banner", "banner_level", "login_notice"]
        widgets = {"login_notice": forms.Textarea(attrs={"rows": 3})}


class SiteInviteForm(forms.Form):
    email = forms.EmailField(required=False, help_text="If supplied, the registration uses this email.")
    role = forms.ChoiceField(choices=SiteInvite._meta.get_field("role").choices)


class PreviewForm(forms.Form):
    username = forms.CharField(max_length=150)


ADMIN_TABS = {
    "overview": "Overview",
    "availability": "Availability",
    "announcements": "Announcements",
    "accounts": "Accounts",
    "commands": "Maintenance commands",
    "audit": "Audit log",
}

WEB_COMMANDS = {
    "check": {"label": "Run Django checks", "description": "Check installed apps, settings, and URL configuration."},
    "sync_defaults": {"label": "Sync default widgets", "description": "Add missing dashboard widgets for active accounts."},
    "post_recurring_expenses": {
        "label": "Post due recurring entries",
        "description": "Process due personal expenses, household expenses, and chores.",
    },
}


def admin_url(tab, **params):
    return reverse("site_admin") + "?" + urlencode({"tab": tab, **params})


def admin_page(request, form=None, *, tab=None, invite_url=None):
    tab = tab or request.GET.get("tab", "overview")
    if tab not in ADMIN_TABS:
        raise Http404
    control = getattr(request, "site_control", None) or SiteControl(pk=1)
    accounts = get_user_model().objects.all()
    invites = SiteInvite.objects.order_by("-created_at", "-pk")
    context = {"tab": tab, "tabs": ADMIN_TABS, "control": control, "feature_count": len(FEATURES)}
    if tab in {"overview", "availability", "announcements"}:
        context.update({"form": form if form is not None else SiteForm(instance=control),
                        "enabled_count": len(FEATURES.keys() - set(control.disabled_features))})
    if tab == "overview":
        context.update({
            "active_count": accounts.filter(is_active=True).count(),
            "pending_count": invites.filter(claimed_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now()).count(),
            "recent_logs": SiteAdminLog.objects.select_related("actor").order_by("-created_at", "-pk")[:5],
        })
    if tab == "accounts":
        target_id = request.session.get("site_view_as")
        q = request.GET.get("q", "").strip()[:120]
        role = request.GET.get("role", "")
        state = request.GET.get("state", "")
        if q:
            query = Q(username__icontains=q)
            if request.user.is_superuser:
                query |= Q(email__icontains=q)
            accounts = accounts.filter(query)
        roles = {"member": Q(is_staff=False, is_superuser=False), "staff": Q(is_staff=True, is_superuser=False),
                 "superuser": Q(is_superuser=True)}
        if role in roles:
            accounts = accounts.filter(roles[role])
        if state in {"active", "suspended"}:
            accounts = accounts.filter(is_active=state == "active")
        context.update({
            "directory": Paginator(accounts.order_by("username", "pk"), 20).get_page(request.GET.get("page")),
            "q": q, "role": role, "state": state, "invite_form": SiteInviteForm(),
            "preview_form": PreviewForm(), "invite_url": invite_url, "now": timezone.now(),
            "invites": invites[:20],
            "preview_target": get_user_model().objects.filter(pk=target_id).first(),
            "preview_editing": preview_can_edit(request, target_id),
        })
    if tab == "commands":
        context.update({"commands": WEB_COMMANDS, "command_result": request.session.pop("site_command_result", None)})
    if tab == "audit":
        q = request.GET.get("q", "").strip()[:120]
        action = request.GET.get("action", "").strip()[:40]
        logs = SiteAdminLog.objects.select_related("actor")
        if q:
            logs = logs.filter(Q(actor__username__icontains=q) | Q(details__icontains=q) | Q(action__icontains=q))
        if action:
            logs = logs.filter(action=action)
        period = request.GET.get("period", "")
        if period in {"7", "30"}:
            logs = logs.filter(created_at__gte=timezone.now() - timedelta(days=int(period)))
        choices = SiteAdminLog.objects.order_by("action").values_list("action", flat=True).distinct()
        context.update({
            "audit_page": Paginator(logs.order_by("-created_at", "-pk"), 25).get_page(request.GET.get("page")),
            "audit_actions": choices, "audit_action": action, "q": q, "period": period,
        })
    return render(request, "core/site_admin.html", context)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def site_admin(request):
    admin_only(request)
    if request.method == "POST":
        control, _ = SiteControl.objects.get_or_create(pk=1)
        tab = request.POST.get("settings_tab", "overview")
        if tab not in {"overview", "availability", "announcements"}:
            return HttpResponseBadRequest("Choose a valid settings panel.")
        data = request.POST.copy()
        fields = None
        if tab in {"availability", "announcements"}:
            fields = {"maintenance", "maintenance_message", "disabled_features"} if tab == "availability" else {
                "banner", "banner_level", "login_notice",
            }
            initial = SiteForm(instance=control).initial
            for field in SiteForm.base_fields.keys() - fields:
                value = initial.get(field)
                if isinstance(value, list):
                    data.setlist(field, value)
                elif isinstance(value, bool):
                    if value:
                        data[field] = "on"
                    else:
                        data.pop(field, None)
                elif value is not None:
                    data[field] = value
        form = SiteForm(data, instance=control)
        if form.is_valid():
            settings = form.save(commit=False)
            settings.save(update_fields=fields)
            audit(request, "Site settings updated", tab)
            messages.success(request, "Site settings saved.")
            return redirect(admin_url(tab) if tab in ADMIN_TABS else "site_admin")
        return admin_page(request, form, tab=tab)
    return admin_page(request)


@login_required
@require_POST
@transaction.atomic
def site_account_status(request, pk):
    admin_only(request, superuser=True)
    account = get_object_or_404(
        get_user_model().objects.select_for_update().filter(is_staff=False, is_superuser=False), pk=pk,
    )
    action = request.POST.get("action")
    if action not in {"suspend", "restore"}:
        return HttpResponseBadRequest("Choose Suspend or Restore.")
    active = action == "restore"
    if account.is_active != active:
        account.is_active = active
        account.save(update_fields=["is_active"])
        audit(request, "Account restored" if active else "Account suspended", account.username)
        messages.success(request, f"{account.username} {'restored' if active else 'suspended'}.")
    return redirect(admin_url("accounts"))


@login_required
@require_POST
def site_preview(request):
    admin_only(request, superuser=True)
    action = request.POST.get("action", "start")
    target_id = request.session.get("site_view_as")
    if action == "stop":
        if target_id is not None:
            audit(request, "User preview ended", target_id)
        request.session.pop("site_view_as", None)
        request.session.pop("site_view_edit_until", None)
        rotate_token(request)
        return redirect(admin_url("accounts"))
    if action in {"edit", "read"}:
        if target_id is None or request.POST.get("target") != str(target_id):
            return HttpResponseBadRequest("Reopen the preview before switching modes.")
        if action == "edit":
            if request.POST.get("confirm_edit") != "yes":
                return HttpResponseBadRequest("Confirm that edits affect the member’s real account.")
            request.session["site_view_edit_until"] = int(time()) + PREVIEW_EDIT_SECONDS
            audit(request, "User preview editing enabled", target_id)
        else:
            request.session.pop("site_view_edit_until", None)
            audit(request, "User preview editing disabled", target_id)
        rotate_token(request)
        return redirect("dashboard")
    if action != "start":
        return HttpResponseBadRequest("Choose a valid preview action.")
    form = PreviewForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Enter a username.")
    account = get_object_or_404(
        get_user_model().objects.filter(is_active=True, is_staff=False, is_superuser=False),
        username=form.cleaned_data["username"],
    )
    request.session["site_view_as"] = account.pk
    request.session.pop("site_view_edit_until", None)
    rotate_token(request)
    audit(request, "User preview started", account.pk)
    return redirect("dashboard")


@login_required
@require_POST
def site_command(request):
    admin_only(request)
    command = request.POST.get("command")
    if command not in WEB_COMMANDS:
        return HttpResponseBadRequest("Unknown maintenance command.")
    output = StringIO()
    success = True
    try:
        if command == "sync_defaults":
            count = 0
            for account in get_user_model().objects.filter(is_active=True).iterator():
                ensure_widgets(account)
                count += 1
            output.write(f"Checked default widgets for {count} active accounts.")
        elif command == "check":
            call_command("check", stdout=output, stderr=output, no_color=True)
        else:
            call_command("post_recurring_expenses", stdout=output, stderr=output, no_color=True)
            call_command("post_household_entries", stdout=output, stderr=output, no_color=True)
    except CommandError as exc:
        output.write(str(exc))
        success = False
    text = output.getvalue().strip() or "Completed with no output."
    audit(request, "Command completed" if success else "Command failed", f"{WEB_COMMANDS[command]['label']} · {text}")
    request.session["site_command_result"] = {"success": success, "label": WEB_COMMANDS[command]["label"], "output": text[:2400]}
    return redirect(admin_url("commands"))


@login_required
@never_cache
@require_POST
def site_invite(request):
    admin_only(request)
    form = SiteInviteForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a valid role and email.")
    role = form.cleaned_data["role"]
    if role == "staff" and not request.user.is_superuser:
        raise Http404
    raw, digest = make_credential()
    invitation = SiteInvite.objects.create(
        issuer=request.user, digest=digest, expires_at=timezone.now() + timedelta(days=7), **form.cleaned_data,
    )
    audit(request, "Account invite issued", f"{invitation.pk}: {role}")
    return admin_page(request, tab="accounts", invite_url=request.build_absolute_uri(reverse("site_join", args=[raw])))


@login_required
@require_POST
def site_invite_revoke(request, pk):
    admin_only(request)
    invites = SiteInvite.objects.filter(pk=pk, claimed_at__isnull=True, revoked_at__isnull=True)
    if not request.user.is_superuser:
        invites = invites.filter(role="member")
    if not invites.update(revoked_at=timezone.now()):
        raise Http404
    audit(request, "Account invite revoked", pk)
    return redirect(admin_url("accounts"))


@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def site_join(request, token):
    now = timezone.now()
    eligible = SiteInvite.objects.filter(
        digest=credential_digest(token), claimed_at__isnull=True, revoked_at__isnull=True, expires_at__gt=now,
    )
    invitation = get_object_or_404(eligible)
    form = UserCreationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and request.user.is_authenticated:
        return HttpResponseBadRequest("Sign out before registering with an account invitation.")
    if request.method == "POST" and form.is_valid():
        if not eligible.update(claimed_at=now):
            raise Http404
        user = form.save(commit=False)
        user.email = invitation.email
        user.is_staff = invitation.role == "staff"
        user.save()
        login(request, user)
        return redirect("workspace_setup")
    return render(request, "core/site_join.html", {"invitation": invitation, "form": form})
