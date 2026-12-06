from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .addon_models import HandbookEntry, HandbookGuestLink
from .household_access import credential_digest, household_for, make_credential
from .household_views import page_context


def checklist_from_text(value, previous):
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if len(lines) > 40 or any(len(line) > 160 for line in lines):
        raise forms.ValidationError("Use up to 40 lines of 160 characters each.")
    if len({line.casefold() for line in lines}) != len(lines):
        raise forms.ValidationError("Each checklist line must be distinct.")
    done = {line["text"].casefold(): line["done"] for line in previous}
    return [{"text": text, "done": done.get(text.casefold(), False)} for text in lines]


class HandbookForm(forms.ModelForm):
    checklist_lines = forms.CharField(label="Checklist", required=False, max_length=6500,
                                      help_text="One step per line.", widget=forms.Textarea(attrs={"rows": 4}))

    class Meta:
        model = HandbookEntry
        fields = ["title", "category", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 7})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["checklist_lines"] = "\n".join(line["text"] for line in self.instance.checklist)

    def clean_checklist_lines(self):
        return checklist_from_text(self.cleaned_data["checklist_lines"], self.instance.checklist)


class GuestLinkForm(forms.Form):
    label = forms.CharField(max_length=80)
    days = forms.IntegerField(label="Expires after (days)", min_value=1, max_value=30, initial=7)
    entries = forms.ModelMultipleChoiceField(queryset=HandbookEntry.objects.none(), widget=forms.CheckboxSelectMultiple)

    def clean_entries(self):
        entries = self.cleaned_data["entries"]
        if len(entries) > 20:
            raise forms.ValidationError("Choose up to 20 pages per link.")
        return entries


@login_required
@never_cache
@require_safe
def handbook(request, pk):
    household = household_for(request.user, pk)
    query = request.GET.get("q", "").strip()[:120]
    category = request.GET.get("category", "")
    entries = household.handbook_entries.order_by("category", "title", "pk")
    if category in dict(HandbookEntry.CATEGORIES):
        entries = entries.filter(category=category)
    else:
        category = ""
    for term in query.split():
        entries = entries.filter(Q(title__icontains=term) | Q(body__icontains=term) | Q(checklist__icontains=term))
    return render(request, "core/handbook.html", {
        **page_context(request, household, "handbook"), "query": query, "category": category,
        "categories": HandbookEntry.CATEGORIES, "entries": Paginator(entries, 24).get_page(request.GET.get("page")),
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def handbook_entry(request, pk, entry_id=None):
    household = household_for(request.user, pk, lock=request.method == "POST")
    records = household.handbook_entries
    entry = get_object_or_404(records, pk=entry_id) if entry_id else None
    action = request.POST.get("action")
    can_remove = bool(entry and request.user.pk in {household.owner_id, entry.author_id})
    if action == "delete":
        if not can_remove:
            raise Http404
        entry.delete()
        return redirect("household_handbook", pk=pk)
    if action == "toggle":
        if not entry:
            raise Http404
        index = request.POST.get("index", "")
        expected = request.POST.get("step")
        if not index.isascii() or not index.isdecimal() or len(index) > 2 or int(index) >= len(entry.checklist):
            return HttpResponseBadRequest("The checklist changed. Reload the page.")
        step = entry.checklist[int(index)]
        if step["text"] != expected:
            return HttpResponseBadRequest("The checklist changed. Reload the page.")
        step["done"] = request.POST.get("done") == "yes"
        entry.save(update_fields=["checklist", "updated_at"])
        return redirect("household_handbook_entry", pk=pk, entry_id=entry_id)
    form = HandbookForm(request.POST if action == "save" else None, instance=entry)
    if action == "save" and form.is_valid():
        record = form.save(commit=False)
        record.household = household
        if entry is None:
            record.author = request.user
        record.checklist = form.cleaned_data["checklist_lines"]
        record.save()
        messages.success(request, "Handbook page saved.")
        return redirect("household_handbook_entry", pk=pk, entry_id=record.pk)
    return render(request, "core/handbook_entry.html", {
        **page_context(request, household, "handbook"), "entry": entry, "form": form, "can_remove": can_remove,
        "editing": action == "save" or request.GET.get("edit") == "1" or not entry,
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def handbook_links(request, pk):
    household = household_for(request.user, pk, owner=True, lock=request.method == "POST")
    links = household.handbook_guest_links.order_by("-created_at")
    action = request.POST.get("action")
    if action == "revoke":
        link_id = request.POST.get("link", "")
        link = get_object_or_404(links, pk=link_id if link_id.isascii() and link_id.isdecimal() and len(link_id) <= 18 else None)
        if not link.revoked_at:
            link.revoked_at = timezone.now()
            link.save(update_fields=["revoked_at"])
        return redirect("household_handbook_links", pk=pk)
    form = GuestLinkForm(request.POST if action == "create" else None)
    form.fields["entries"].queryset = household.handbook_entries.order_by("title", "pk")
    share_url = None
    if action == "create" and form.is_valid():
        now = timezone.now()
        if links.filter(revoked_at__isnull=True, expires_at__gt=now).count() >= 25:
            form.add_error(None, "Revoke an active guest link before creating another.")
        else:
            raw, digest = make_credential()
            pages = [{"title": entry.title, "category": entry.get_category_display(),
                      "body": entry.body, "checklist": entry.checklist} for entry in form.cleaned_data["entries"]]
            links.create(household=household, label=form.cleaned_data["label"], digest=digest, pages=pages,
                         expires_at=now + timedelta(days=form.cleaned_data["days"]))
            share_url = request.build_absolute_uri(reverse("handbook_guest", args=[raw]))
            form = GuestLinkForm()
            form.fields["entries"].queryset = household.handbook_entries.order_by("title", "pk")
    response = render(request, "core/handbook_links.html", {
        **page_context(request, household, "handbook"), "form": form, "share_url": share_url,
        "links": links[:50], "now": timezone.now(),
    })
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_safe
def handbook_guest(request, token):
    digest = credential_digest(token)
    if not digest:
        raise Http404
    link = get_object_or_404(HandbookGuestLink, digest=digest, revoked_at__isnull=True, expires_at__gt=timezone.now())
    response = render(request, "core/handbook_guest.html", {"label": link.label, "pages": link.pages})
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response
