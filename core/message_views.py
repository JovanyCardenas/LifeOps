from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Case, Count, F, Q, When, Window
from django.db.models.functions import RowNumber
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .connected_records import save_record
from .forms import MessageForm
from .models import Message


@login_required
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def messages_page(request):
    user = request.user
    selection = request.GET.get("with", "")
    partner = None
    if selection:
        partners = get_user_model().objects.exclude(pk=user.pk)
        if not selection.isascii() or not selection.isdecimal() or len(selection) > 18:
            raise Http404
        partner = get_object_or_404(partners, pk=selection)

    form = MessageForm(
        request.POST if request.method == "POST" else None,
        current_user=user,
        recipient=partner,
    )
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        save_record(user=user, section="messages", record=record, action="send")
        return redirect(f"{reverse('messages_page')}?with={record.recipient_id}")

    owned = Message.objects.filter(Q(sender=user) | Q(recipient=user))
    participants = owned.annotate(
        partner_id=Case(When(sender=user, then=F("recipient_id")), default=F("sender_id"))
    )
    thread_page = None
    if partner:
        thread = participants.filter(partner_id=partner.pk)
        thread_page = Paginator(thread.order_by("-created_at", "-pk"), 30).get_page(
            request.GET.get("page")
        )
        thread_page.object_list = list(reversed(thread_page.object_list))
        if request.method == "GET" and not getattr(request, "site_actor", None):
            seen_ids = [message.pk for message in thread_page.object_list if message.recipient_id == user.pk]
            now = timezone.now()
            owned.filter(pk__in=seen_ids, recipient=user, read_at__isnull=True).update(
                read_at=now, updated_at=now,
            )

    recent = participants.annotate(
        rank=Window(
            RowNumber(), partition_by=[F("partner_id")],
            order_by=[F("created_at").desc(), F("pk").desc()],
        ),
        unread=Window(
            Count("pk", filter=Q(recipient=user, read_at__isnull=True)),
            partition_by=[F("partner_id")],
        ),
    ).filter(rank=1).select_related("sender", "recipient").order_by("-created_at", "-pk")
    inbox = Paginator(recent, 30).get_page(request.GET.get("inbox"))
    for message in inbox:
        message.partner = message.recipient if message.sender_id == user.pk else message.sender

    return render(request, "core/messages.html", {
        "form": form, "partner": partner, "thread_page": thread_page, "inbox": inbox,
    })
