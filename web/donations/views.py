import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import freedompay
from .forms import DonationForm
from .freedompay import FreedomPayClient, FreedomPayError
from .models import Donation

log = logging.getLogger(__name__)
Status = Donation.Status
STARTS_PER_HOUR = 10
STATUS_CHECK_INTERVAL = timedelta(seconds=10)


def _support_section():
    return redirect(reverse("support") + "#project-support")


def throttled(request, scope="donation-start", limit=STARTS_PER_HOUR):
    key = f"{scope}:" + request.META.get("REMOTE_ADDR", "")
    cache.add(key, 0, 3600)
    try:
        return cache.incr(key) > limit
    except ValueError:
        return False


def _public_url(name, **kwargs):
    return settings.DONATIONS_PUBLIC_BASE_URL + reverse(name, kwargs=kwargs)


@require_POST
def freedompay_start(request):
    if not freedompay.is_configured():
        messages.error(request, "Оплата через FreedomPay пока не подключена. Можно поддержать проект через DonationAlerts.")
        return _support_section()
    form = DonationForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["amount"][0])
        return _support_section()
    if throttled(request):
        messages.error(request, "Слишком много попыток. Повторите позже.")
        return _support_section()
    donation = Donation.objects.create(provider=Donation.Provider.FREEDOMPAY, amount=Decimal(form.cleaned_data["amount"]),
                                       currency="KZT", is_test=settings.FREEDOMPAY_TESTING_MODE)
    try:
        payment_id, redirect_url = FreedomPayClient().init_payment(
            donation, description="Добровольное пожертвование NaviSense",
            result_url=_public_url("donations:freedompay_result"),
            success_url=_public_url("donations:freedompay_return", pk=donation.pk, outcome="success"),
            failure_url=_public_url("donations:freedompay_return", pk=donation.pk, outcome="failure"))
    except FreedomPayError as exc:
        log.warning("FreedomPay init failed for %s: %s", donation.pk, exc)
        donation.mark_unsuccessful(Status.FAILED, "init_error")
        donation.save()
        messages.error(request, "Не удалось открыть страницу оплаты FreedomPay. Деньги не списаны, попробуйте позже.")
        return _support_section()
    donation.provider_payment_id, donation.status = payment_id, Status.PENDING
    donation.save()
    return HttpResponseRedirect(redirect_url)


def apply_result(donation, pairs):
    """Apply a signed Result URL notification. Returns (pg_status, description)."""
    if not donation.provider_payment_id:
        donation.provider_payment_id = freedompay.first(pairs, "pg_payment_id")
    if not freedompay.matches(donation, pairs):
        donation.mark_unsuccessful(Status.FAILED, "provider_data_mismatch")
        donation.save()
        return ("rejected" if freedompay.first(pairs, "pg_can_reject") == "1" else "error",
                "Payment data does not match the order")
    result = freedompay.first(pairs, "pg_result")
    donation.provider_status = "result:" + result
    if result == "1":
        donation.mark_succeeded()
    elif result == "0":
        donation.mark_unsuccessful(Status.FAILED, "provider_failure")
    elif donation.status == Status.CREATED:
        donation.status = Status.PENDING
    donation.save()
    return "ok", "Accepted"


@csrf_exempt
@require_POST
def freedompay_result(request):
    """Server-to-server Result URL. Only correctly signed notifications change state."""
    if not freedompay.is_configured():
        return HttpResponse(status=503)
    script = request.path.rstrip("/").rsplit("/", 1)[-1]
    pairs = [(key, value) for key, values in request.POST.lists() for value in values]
    if not freedompay.verify(script, pairs):
        log.warning("Rejected FreedomPay notification with an invalid signature")
        return HttpResponseBadRequest("invalid signature", content_type="text/plain")
    with transaction.atomic():
        try:
            donation = Donation.objects.select_for_update().get(
                pk=freedompay.first(pairs, "pg_order_id"), provider=Donation.Provider.FREEDOMPAY)
        except (Donation.DoesNotExist, ValidationError, ValueError):
            status, description = "error", "Unknown order"
        else:
            status, description = apply_result(donation, pairs)
    return HttpResponse(freedompay.reply_xml(script, status, description), content_type="application/xml")


def _status_check_due(donation):
    return not (donation.status == Status.SUCCEEDED or not donation.provider_payment_id
                or not freedompay.is_configured()
                or (donation.status_checked_at
                    and timezone.now() - donation.status_checked_at < STATUS_CHECK_INTERVAL))


def fetch_status(donation):
    """Ask get_status3 about a still-open payment. Runs WITHOUT a row lock: the
    HTTP call can take up to FREEDOMPAY_TIMEOUT_SECONDS and must not block the
    Result URL notification for the same order. Returns the reply pairs, []
    when the check failed, or None when no check is due."""
    if not _status_check_due(donation):
        return None
    try:
        return FreedomPayClient().get_status(donation.provider_payment_id)
    except FreedomPayError as exc:
        log.info("FreedomPay status check failed for %s: %s", donation.pk, exc)
        return []


def apply_status(donation, pairs):
    """Record a fetch_status reply on the row locked by the caller. Only a signed
    'success' for exactly this order confirms it; other statuses are recorded
    but never trusted as success."""
    if pairs is None or donation.status == Status.SUCCEEDED:
        return
    donation.status_checked_at = timezone.now()
    if not pairs:
        donation.save(update_fields=["status_checked_at", "updated_at"])
        return
    payment_status = freedompay.first(pairs, "pg_payment_status")
    donation.provider_status = ("status:" + payment_status)[:64]
    if (payment_status == "success" and freedompay.first(pairs, "pg_order_id", str(donation.pk)) == str(donation.pk)
            and freedompay.matches(donation, pairs)):
        donation.mark_succeeded()
    donation.save()


OPEN = {Status.CREATED, Status.PENDING}


def _refresh(pk, update=None, open_only=False):
    """fetch_status outside the transaction, then lock the row and apply it.
    FreedomPay rows only: demo rows were never sent to the provider."""
    snapshot = get_object_or_404(Donation, pk=pk, provider=Donation.Provider.FREEDOMPAY)
    pairs = None if open_only and snapshot.status not in OPEN else fetch_status(snapshot)
    with transaction.atomic():
        donation = get_object_or_404(Donation.objects.select_for_update(), pk=pk,
                                     provider=Donation.Provider.FREEDOMPAY)
        if not open_only or donation.status in OPEN:
            apply_status(donation, pairs)
        if update is not None:
            update(donation)
    return donation


@require_GET
def freedompay_return(request, pk, outcome):
    """Browser return from FreedomPay. It is not proof of payment: the status is
    taken from the signed notification or confirmed with get_status3."""
    if outcome not in {"success", "failure"}:
        raise Http404

    def cancel_if_unpaid(donation):
        if outcome == "failure" and donation.status in OPEN:
            donation.mark_unsuccessful(Status.CANCELED, "returned_without_payment")
            donation.save()

    donation = _refresh(pk, cancel_if_unpaid)
    return redirect("donations:status", pk=donation.pk)


@never_cache
@require_GET
def donation_status(request, pk):
    return render(request, "donations/status.html", {"donation": _refresh(pk, open_only=True)})
