from collections import Counter
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .inventory_service import change_inventory
from .models import InventoryItem, PantryIntake, PantryLot, PantryProduct


def gtin(value):
    digits = value.strip()
    if not digits.isascii() or not digits.isdecimal() or len(digits) not in (8, 12, 13, 14):
        raise forms.ValidationError("Enter an 8-, 12-, 13-, or 14-digit retail barcode.")
    check = sum(int(digit) * (3 if index % 2 == 0 else 1) for index, digit in enumerate(reversed(digits[:-1])))
    if (check + int(digits[-1])) % 10 != 0:
        raise forms.ValidationError("The barcode check digit is invalid.")
    return digits.zfill(14)


class ScanQueue(forms.Form):
    codes = forms.CharField(label="Scanned barcodes", max_length=2000,
                            widget=forms.Textarea(attrs={"rows": 5, "placeholder": "One barcode per line"}))

    def clean_codes(self):
        codes = [code.strip() for code in self.cleaned_data["codes"].splitlines() if code.strip()]
        if len(codes) > 100 or len(set(codes)) > 40:
            raise forms.ValidationError("Scan up to 100 packages and 40 distinct barcodes per batch.")
        try:
            return Counter(gtin(code) for code in codes)
        except forms.ValidationError as error:
            raise forms.ValidationError(error.messages[0]) from error


class IntakeRow(forms.Form):
    barcode = forms.CharField(max_length=14, widget=forms.HiddenInput)
    name = forms.CharField(max_length=160)
    quantity = forms.IntegerField(min_value=1, max_value=999, label="Packages")
    brand = forms.CharField(max_length=100, required=False)
    category = forms.CharField(max_length=80, required=False)
    package_size = forms.CharField(max_length=60, required=False, help_text="For example, 16 oz or 500 g.")
    allergens = forms.CharField(max_length=200, required=False)
    location = forms.CharField(max_length=160, required=False)
    printed_date = forms.DateField(label="Date printed on package", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    lot_code = forms.CharField(max_length=80, required=False)
    notes = forms.CharField(max_length=500, required=False)

    def clean_barcode(self):
        return gtin(self.cleaned_data["barcode"])


IntakeRows = forms.formset_factory(IntakeRow, extra=0, min_num=1, max_num=40, validate_min=True,
                                    validate_max=True, absolute_max=40)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def scan_pantry(request):
    action = request.POST.get("action")
    queue = ScanQueue(request.POST if action == "review" else None)
    rows, token, error = None, "", ""
    if action == "review" and queue.is_valid():
        scanned = queue.cleaned_data["codes"]
        saved = {item.barcode: item for item in PantryProduct.objects.filter(user=request.user, barcode__in=scanned)}
        initial = []
        for code, count in scanned.items():
            row = {"barcode": code, "quantity": count}
            if code in saved:
                row.update({key: getattr(saved[code], key) for key in ("name", "brand", "category", "package_size", "allergens")})
            initial.append(row)
        rows = IntakeRows(initial=initial, prefix="items")
        token = signing.dumps([request.user.pk, str(uuid4()), list(scanned)], salt="pantry-intake")
    elif action == "save":
        rows = IntakeRows(request.POST, prefix="items")
        token = request.POST.get("batch", "")
        if rows.is_valid():
            try:
                user_id, request_id, codes = signing.loads(token, salt="pantry-intake", max_age=3600)
                if user_id != request.user.pk or codes != [row["barcode"] for row in rows.cleaned_data]:
                    raise signing.BadSignature
            except (signing.BadSignature, ValueError):
                error = "The batch changed or expired. Start a new scan."
            else:
                with transaction.atomic():
                    _, created = PantryIntake.objects.get_or_create(user=request.user, request_id=request_id)
                    if created:
                        for row in rows.cleaned_data:
                            product, _ = PantryProduct.objects.update_or_create(
                                user=request.user, barcode=row["barcode"],
                                defaults={key: row[key] for key in ("name", "brand", "category", "package_size", "allergens")},
                            )
                            item = change_inventory(user=request.user, action="add", source="barcode scan", values={
                                "name": row["name"], "quantity": row["quantity"], "location": row["location"],
                                "printed_date": row["printed_date"], "is_food": True, "unit": "count",
                            })
                            PantryLot.objects.create(item=item, product=product, lot_code=row["lot_code"], notes=row["notes"])
                messages.success(request, "Pantry batch saved." if created else "This batch was already saved.")
                return redirect("module_list", module="pantry")
    return render(request, "core/pantry_scan.html", {"queue": queue, "rows": rows, "batch": token, "error": error})


class LotDetails(forms.Form):
    barcode = forms.CharField(max_length=14, required=False, help_text="Leave blank for food without a retail barcode.")
    brand = forms.CharField(max_length=100, required=False)
    category = forms.CharField(max_length=80, required=False)
    package_size = forms.CharField(max_length=60, required=False)
    allergens = forms.CharField(max_length=200, required=False)
    lot_code = forms.CharField(max_length=80, required=False)
    notes = forms.CharField(max_length=500, required=False)

    def clean_barcode(self):
        code = self.cleaned_data["barcode"]
        return gtin(code) if code else ""

    def clean(self):
        data = super().clean()
        if not data.get("barcode") and any(data.get(key) for key in ("brand", "category", "package_size", "allergens")):
            self.add_error("barcode", "Enter a barcode to save reusable product information.")
        return data


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def pantry_details(request, pk):
    item = get_object_or_404(InventoryItem.objects.select_for_update(),
                             user=request.user, pk=pk, is_food=True, archived=False)
    lot = PantryLot.objects.select_related("product").filter(item=item).first()
    product = lot.product if lot else None
    product_fields = ("brand", "category", "package_size", "allergens")
    initial = {key: getattr(product, key) for key in ("barcode", *product_fields)} if product else {}
    if lot:
        initial.update(lot_code=lot.lot_code, notes=lot.notes)
    form = LotDetails(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        product = None
        if data["barcode"]:
            product, _ = PantryProduct.objects.update_or_create(user=request.user, barcode=data["barcode"],
                defaults={"name": item.name, **{key: data[key] for key in product_fields}})
        PantryLot.objects.update_or_create(item=item, defaults={"product": product, "lot_code": data["lot_code"],
                                                                "notes": data["notes"]})
        messages.success(request, "Pantry details saved.")
        return redirect("module_list", module="pantry")
    return render(request, "core/pantry_details.html", {"item": item, "form": form})
