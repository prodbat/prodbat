"""Add "prodbat.django.Middleware" to MIDDLEWARE to report unhandled
exceptions with their cause, and any other 5xx answer.

Exceptions come from Django's got_request_exception signal, which Django sends
for every uncaught exception it turns into a 500, wherever it was raised: in a
view, or in another middleware (one that looks up the site or the user on every
request, say), even one listed before this one. A middleware's own
process_exception only ever sees exceptions from views.

Http404, PermissionDenied and the like become 404, 403 and 400 pages, which are
the site working normally: Django sends no signal for them, and nothing is
reported unless the answer is a 5xx."""

import sys

from . import capture_exception, capture_status


def _route(request) -> str:
    return f"{getattr(request, 'method', '')} {getattr(request, 'path', '')}".strip()


def _on_exception(sender=None, request=None, **kwargs):
    """Django is turning an exception into a 500: report it now, with its cause."""
    exception = sys.exc_info()[1]
    if exception is None:
        return
    capture_exception(exception, _route(request) if request is not None else "")
    if request is not None:
        request._prodbat_reported = True  # so the middleware doesn't add a bare 500 for it


def _listen() -> None:
    try:
        from django.core.signals import got_request_exception
    except ImportError:
        return
    got_request_exception.connect(_on_exception, dispatch_uid="prodbat.django")


class Middleware:
    def __init__(self, get_response):
        self.get_response = get_response
        _listen()

    def __call__(self, request):
        response = self.get_response(request)
        status = getattr(response, "status_code", 0)
        if status >= 500 and not getattr(request, "_prodbat_reported", False):
            exception = getattr(request, "_prodbat_exception", None)
            if exception is not None:
                capture_exception(exception, _route(request))
            else:
                capture_status(status, _route(request))
        return response

    def process_exception(self, request, exception):
        request._prodbat_exception = exception  # reported above, if Django answers it with a 5xx
        return None  # let Django carry on with its own error handling
