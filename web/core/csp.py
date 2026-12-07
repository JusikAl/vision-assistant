"""Content-Security-Policy for every HTML page.

Templates load only same-origin static files and contain no inline scripts,
inline styles or event handlers, and htmx runs with allowEval/allowScriptTags
off (base.html), so script-src and style-src can be 'self' alone. Bootstrap's
CSS draws a few icons from data: SVGs, and the upload preview shows a blob:.

The donation form posts to our own view, which answers with a redirect to the
FreedomPay payment page. Browsers check that redirect against form-action, and
its host comes from FreedomPay's reply, so the two pages that show the form
allow any https target with @allow_payment_redirect, and only while FreedomPay
is configured (otherwise the form is not on the page).
"""
from functools import wraps

from donations import freedompay

POLICY = {
    "default-src": "'self'",
    "script-src": "'self'",
    "style-src": "'self'",
    "img-src": "'self' data: blob:",
    "font-src": "'self'",
    "connect-src": "'self'",
    "object-src": "'none'",
    "base-uri": "'self'",
    "frame-ancestors": "'none'",
    "form-action": "'self'",
}

# change_list.html has one <style> block when a model has no actions.
ADMIN_PREFIX = "/admin/"
ADMIN_OVERRIDES = {"style-src": "'self' 'unsafe-inline'"}
PAYMENT_OVERRIDES = {"form-action": "'self' https:"}


def header(overrides=None):
    policy = {**POLICY, **(overrides or {})}
    return "; ".join(f"{name} {value}" for name, value in policy.items())


def allow_payment_redirect(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if not freedompay.is_configured():
            return response
        response.csp_overrides = {**getattr(response, "csp_overrides", {}), **PAYMENT_OVERRIDES}
        return response
    return wrapped


class ContentSecurityPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if "Content-Security-Policy" not in response:
            overrides = dict(getattr(response, "csp_overrides", {}))
            if request.path.startswith(ADMIN_PREFIX):
                overrides.update(ADMIN_OVERRIDES)
            response["Content-Security-Policy"] = header(overrides)
        return response
