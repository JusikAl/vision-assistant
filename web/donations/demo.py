"""Simulated card payment, for showing the donation flow without real money.

Enabled only by DONATION_DEMO_MODE (404 otherwise). Every page says that it is a
demo. Nothing here takes money, asks for card data or calls a payment provider.

1. start: the chosen amount and a new operation number travel in a signed token
   that expires after an hour, so a link cannot be edited to another amount.
2. pay: a confirmation page in place of a bank's, with three outcomes: pay,
   a simulated bank refusal, cancel. The choice is recorded as a Donation with
   provider DEMO and is_test=True, like a FreedomPay attempt. The operation
   number is unique per provider, so sending the page twice records it once.
3. result: status, amount and operation number of that record.
"""
import secrets
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import DonationForm
from .models import Donation
from .views import throttled

SALT = "donations.demo"
MAX_AGE = 3600
STARTS_PER_HOUR = 30
DEMO = Donation.Provider.DEMO
Status = Donation.Status
# outcome -> (status, failure_reason)
OUTCOMES = {
    "success": (Status.SUCCEEDED, ""),
    "failure": (Status.FAILED, "demo_declined"),
    "cancel": (Status.CANCELED, "demo_canceled"),
}


def _enabled():
    if not settings.DONATION_DEMO_MODE:
        raise Http404


def _support():
    return redirect(reverse("support") + "#project-support")


def new_operation():
    return f"DEMO-{timezone.localdate():%Y%m%d}-{secrets.token_hex(4).upper()}"


def _load(token):
    """The signed demo state, or None when it was altered or has expired."""
    try:
        data = signing.loads(token, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:  # also SignatureExpired
        return None
    if (not isinstance(data, dict) or not isinstance(data.get("amount"), int)
            or not str(data.get("operation", "")).startswith("DEMO-")):
        return None
    return data


def _record(data, outcome):
    status, reason = OUTCOMES[outcome]
    donation, _ = Donation.objects.get_or_create(
        provider=DEMO, provider_payment_id=data["operation"],
        defaults={"amount": Decimal(data["amount"]), "currency": "KZT", "is_test": True,
                  "status": status, "failure_reason": reason, "provider_status": "demo:" + outcome,
                  "paid_at": timezone.now() if status == Status.SUCCEEDED else None})
    return donation


@require_POST
def start(request):
    _enabled()
    form = DonationForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["amount"][0])
        return _support()
    if throttled(request, "donation-demo-start", STARTS_PER_HOUR):
        messages.error(request, "Слишком много демо-оплат. Повторите позже.")
        return _support()
    token = signing.dumps({"amount": form.cleaned_data["amount"], "operation": new_operation()}, salt=SALT)
    return redirect("donations:demo_pay", token=token)


@never_cache
@require_http_methods(["GET", "POST"])
def pay(request, token):
    """Stands in for the bank's payment page: no card fields, three outcomes."""
    _enabled()
    data = _load(token)
    if data is None:
        messages.error(request, "Ссылка на демо-оплату устарела или изменена. Начните оплату заново.")
        return _support()
    done = Donation.objects.filter(provider=DEMO, provider_payment_id=data["operation"]).first()
    if done is not None:  # Back button or a second click after the outcome was chosen.
        return redirect("donations:demo_result", pk=done.pk)
    if request.method == "POST":
        outcome = request.POST.get("outcome")
        if outcome not in OUTCOMES:
            return HttpResponseBadRequest("unknown outcome", content_type="text/plain")
        return redirect("donations:demo_result", pk=_record(data, outcome).pk)
    return render(request, "donations/demo_pay.html", {"amount": data["amount"], "operation": data["operation"]})


@never_cache
@require_GET
def result(request, pk):
    _enabled()
    donation = get_object_or_404(Donation, pk=pk, provider=DEMO)
    return render(request, "donations/demo_result.html", {"donation": donation})
