import logging

from django.http import JsonResponse

from .public_errors import INTERNAL_ERROR_CODE, INTERNAL_ERROR_MESSAGE

logger = logging.getLogger(__name__)


class ApiJsonExceptionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            return self.get_response(request)
        except Exception:
            if not request.path.startswith("/api/"):
                raise

            logger.exception(
                "Unhandled API exception for %s %s",
                request.method,
                request.path,
            )
            return JsonResponse(
                {
                    "code": INTERNAL_ERROR_CODE,
                    "message": INTERNAL_ERROR_MESSAGE,
                },
                status=500,
            )
