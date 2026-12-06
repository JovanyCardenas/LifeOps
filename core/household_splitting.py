from collections import defaultdict
from decimal import Decimal
from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .household_activity import log_household
from .household_access import household_for, members_for
from .household_models import HouseholdExpense
from .household_views import page_context
from .workflow_models import ExpenseShare
from .maintenance_models import SettlementConfirmation


class SplitForm(forms.Form):
    mode = forms.ChoiceField(choices=[("equal", "Equal split"), ("custom", "Custom amounts"), ("clear", "Remove split")])
    participants = forms.ModelMultipleChoiceField(queryset=None, widget=forms.CheckboxSelectMultiple, required=False)

    def __init__(self, *args, household, expense, **kwargs):
        super().__init__(*args, **kwargs)
        self.expense = expense
        self.members = list(members_for(household))
        self.fields["participants"].queryset = members_for(household)
        current = dict(expense.shares.values_list("member_id", "amount"))
        if not self.is_bound:
            self.initial["participants"] = list(current) or [member.pk for member in self.members]
            self.initial["mode"] = "custom" if current else "equal"
        for member in self.members:
            self.fields[f"amount_{member.pk}"] = forms.DecimalField(
                label=f"{member.username} share", required=False, min_value=0, max_digits=12, decimal_places=2,
                initial=current.get(member.pk),
            )

    def clean(self):
        data = super().clean()
        mode = data.get("mode")
        if not mode:
            return data
        if mode == "clear":
            data["shares"] = []
            return data
        if self.expense.payer_id is None:
            raise forms.ValidationError("This expense needs a payer before it can be split.")
        if mode == "equal":
            ids = sorted(member.pk for member in data.get("participants", []))
            if not ids:
                raise forms.ValidationError("Select at least one participant.")
            cents, remainder = divmod(int(self.expense.amount * 100), len(ids))
            shares = [(pk, Decimal(cents + (index < remainder)) / 100) for index, pk in enumerate(ids)]
        else:
            shares = [(member.pk, data[f"amount_{member.pk}"]) for member in self.members
                      if data.get(f"amount_{member.pk}")]
            if sum((amount for _, amount in shares), Decimal(0)) != self.expense.amount:
                raise forms.ValidationError("The custom shares must add up to the expense total.")
        data["shares"] = [(pk, amount) for pk, amount in shares if amount]
        return data


def household_balances(household):
    net = defaultdict(Decimal)
    shares = ExpenseShare.objects.filter(expense__household=household, expense__payer_id__isnull=False)
    for payer, member, amount in shares.values_list("expense__payer_id", "member_id", "amount"):
        net[payer] += amount
        net[member] -= amount
    for sender, recipient, amount in household.settlements.values_list("sender_id", "recipient_id", "amount"):
        net[sender] += amount
        net[recipient] -= amount
    return net


def suggested_transfers(net):
    debtors = [[pk, -amount] for pk, amount in sorted(net.items()) if amount < 0]
    creditors = [[pk, amount] for pk, amount in sorted(net.items()) if amount > 0]
    transfers = []
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        sender, debt = debtors[i]
        recipient, credit = creditors[j]
        amount = min(debt, credit)
        transfers.append((sender, recipient, amount))
        debtors[i][1] -= amount
        creditors[j][1] -= amount
        i += not debtors[i][1]
        j += not creditors[j][1]
    return transfers


class SettlementForm(forms.Form):
    request_id = forms.UUIDField()
    amount = forms.DecimalField(min_value=Decimal("0.01"), max_digits=12, decimal_places=2)


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def expense_split(request, pk, record_id):
    household = household_for(request.user, pk, lock=request.method == "POST")
    expense = get_object_or_404(HouseholdExpense, household=household, pk=record_id)
    if request.user.pk not in {household.owner_id, expense.author_id, expense.payer_id}:
        raise Http404
    form = SplitForm(request.POST if request.method == "POST" else None, expense=expense, household=household)
    if request.method == "POST" and form.is_valid():
        expense.shares.all().delete()
        ExpenseShare.objects.bulk_create(
            ExpenseShare(expense=expense, member_id=member, amount=amount)
            for member, amount in form.cleaned_data["shares"]
        )
        log_household(household.pk, request.user, "expenses", "split", expense)
        return redirect("household_balances", pk=pk)
    return render(request, "core/household_split.html", {
        **page_context(request, household, "expenses"), "expense": expense, "form": form,
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def balances(request, pk):
    household = household_for(request.user, pk, lock=request.method == "POST")
    if request.method == "POST" and request.POST.get("action") == "confirm":
        payment_id = request.POST.get("payment", "")
        payment = get_object_or_404(household.settlements, recipient=request.user,
                                    pk=payment_id if payment_id.isdecimal() else None)
        _, created = SettlementConfirmation.objects.get_or_create(settlement=payment)
        if created:
            log_household(household.pk, request.user, "expenses", "confirm", payment,
                          title=f"{payment.amount:.2f} USD · {payment.sender.username} → {payment.recipient.username}")
        return redirect("household_balances", pk=pk)
    net = household_balances(household)
    transfers = suggested_transfers(net)
    error = ""
    if request.method == "POST":
        form = SettlementForm(request.POST)
        if form.is_valid() and household.settlements.filter(request_id=form.cleaned_data["request_id"]).exists():
            return redirect("household_balances", pk=pk)
        by_pair = {(str(sender), str(recipient)): amount for sender, recipient, amount in transfers}
        sender, recipient = request.POST.get("sender", ""), request.POST.get("recipient", "")
        maximum = by_pair.get((sender, recipient))
        if maximum is None or (request.user.pk != household.owner_id and str(request.user.pk) not in {sender, recipient}):
            raise Http404
        if form.is_valid() and form.cleaned_data["amount"] <= maximum:
            payment = household.settlements.create(sender_id=sender, recipient_id=recipient, amount=form.cleaned_data["amount"],
                                                    request_id=form.cleaned_data["request_id"])
            log_household(household.pk, request.user, "expenses", "settle", payment,
                          title=f"{payment.amount:.2f} USD · {payment.sender.username} → {payment.recipient.username}")
            return redirect("household_balances", pk=pk)
        error = "Enter a positive amount no greater than the suggested payment."
    from django.contrib.auth import get_user_model
    names = dict(get_user_model().objects.filter(pk__in=net).values_list("pk", "username"))
    return render(request, "core/household_balances.html", {
        **page_context(request, household, "expenses"), "error": error,
        "rows": [{"sender": sender, "recipient": recipient, "from_name": names.get(sender),
                  "to_name": names.get(recipient), "amount": amount, "request_id": uuid4(),
                  "can_record": request.user.pk in {sender, recipient, household.owner_id}}
                 for sender, recipient, amount in transfers],
        "payments": household.settlements.select_related("sender", "recipient", "confirmation").order_by("-created_at", "-pk")[:40],
    })
