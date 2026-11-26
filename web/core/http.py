def partial_request(request):
    """History cache misses require a full document, even when HTMX sends HX-Request."""
    return request.headers.get("HX-Request") == "true" and request.headers.get("HX-History-Restore-Request") != "true"
