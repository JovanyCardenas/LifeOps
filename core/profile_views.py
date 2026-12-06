from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import InventoryAccessToken, Profile


class ProfileSettingsForm(forms.ModelForm):
    email = forms.EmailField(required=False, max_length=254, widget=forms.EmailInput(
        attrs={"autocomplete": "email"},
    ))
    theme = forms.ChoiceField(choices=Profile.THEME_CHOICES, widget=forms.RadioSelect, required=False)

    class Meta:
        model = Profile
        fields = ["display_name", "role", "email", "theme"]
        widgets = {
            "display_name": forms.TextInput(attrs={"autocomplete": "nickname"}),
            "role": forms.TextInput(attrs={"placeholder": "Student, technician, project manager…"}),
        }

    def clean_theme(self):
        return self.cleaned_data["theme"] or self.instance.theme


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def profile_settings(request):
    user = request.user
    if getattr(request, "site_actor", None):
        profile = getattr(user, "profile", Profile(user=user, display_name=user.username))
    else:
        profile, _ = Profile.objects.get_or_create(user=user, defaults={"display_name": user.username})
    form = ProfileSettingsForm(
        request.POST if request.method == "POST" else None,
        instance=profile, initial={"email": user.email},
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            user.email = form.cleaned_data["email"]
            user.save(update_fields=["email"])
        messages.success(request, "Profile settings saved.")
        return redirect("profile_settings")

    tokens = InventoryAccessToken.objects.filter(user=user, revoked_at__isnull=True).count()
    theme_choices = dict(Profile.THEME_CHOICES)
    return render(request, "core/profile_settings.html", {
        "form": form, "profile": profile, "active_tokens": tokens,
        "theme_label": theme_choices[profile.theme],
    })


class ProfilePasswordChangeView(PasswordChangeView):
    template_name = "registration/lifeops_password_change.html"
    success_url = reverse_lazy("profile_settings")

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Password changed. You’re still signed in.")
        return response
