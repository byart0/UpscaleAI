import logging

from rest_framework.views import exception_handler

from .public_errors import INTERNAL_ERROR_CODE, INTERNAL_ERROR_MESSAGE

logger = logging.getLogger(__name__)


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    request = context.get("request")

    if response is not None:
        return response

    logger.exception(
        "Unhandled API exception for %s %s",
        getattr(request, "method", "UNKNOWN"),
        getattr(request, "path", "UNKNOWN"),
        exc_info=exc,
    )

    from rest_framework import status
    from rest_framework.response import Response

    return Response(
        {
            "code": INTERNAL_ERROR_CODE,
            "message": INTERNAL_ERROR_MESSAGE,
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
