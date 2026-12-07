"""Demonstration of the card-donation flow, for showing how online payment works.

Enabled only by DONATION_DEMO_MODE. Every page says in large letters that it is
a demonstration. Nothing here takes money, asks for card data, writes to the
database or calls a payment provider: the chosen amount and the simulated
outcome travel in a signed token that expires after an hour, so a link cannot
be edited to show something the visitor did not choose.
"""
from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import DonationForm

SALT = "donations.demo"
MAX_AGE = 3600
OUTCOMES = {"success", "failure"}


def _enabled():
    if not settings.DONATION_DEMO_MODE:
        raise Http404


def _support():
    return redirect(reverse("support") + "#project-support")


def _token(**data):
    return signing.dumps(data, salt=SALT)


def _load(token):
    """The signed demo state, or None when it was altered or has expired."""
    try:
        data = signing.loads(token, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:  # also SignatureExpired
        return None
    if not isinstance(data, dict) or not isinstance(data.get("amount"), int):
        return None
    return data


def _expired(request):
    messages.error(request, "Демонстрация устарела или ссылка изменена. Начните её заново.")
    return _support()


@require_POST
def start(request):
    _enabled()
    form = DonationForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["amount"][0])
        return _support()
    return redirect("donations:demo_pay", token=_token(amount=form.cleaned_data["amount"]))


@never_cache
@require_http_methods(["GET", "POST"])
def pay(request, token):
    """Stands in for the bank's payment page: no card fields, two outcomes."""
    _enabled()
    data = _load(token)
    if data is None or "outcome" in data:
        return _expired(request)
    if request.method == "POST":
        outcome = request.POST.get("outcome")
        if outcome not in OUTCOMES:
            return HttpResponseBadRequest("unknown outcome", content_type="text/plain")
        return redirect("donations:demo_result", token=_token(amount=data["amount"], outcome=outcome))
    return render(request, "donations/demo_pay.html", {"amount": data["amount"]})


@never_cache
@require_GET
def result(request, token):
    _enabled()
    data = _load(token)
    if data is None or data.get("outcome") not in OUTCOMES:
        return _expired(request)
    return render(request, "donations/demo_result.html",
                  {"amount": data["amount"], "succeeded": data["outcome"] == "success"})
