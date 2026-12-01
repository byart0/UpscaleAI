INFERENCE_UNAVAILABLE_CODE = "INFERENCE_UNAVAILABLE"
INFERENCE_UNAVAILABLE_MESSAGE = (
    "Image enhancement is temporarily unavailable. Please try again later."
)

PROCESSING_FAILED_CODE = "PROCESSING_FAILED"
PROCESSING_FAILED_MESSAGE = (
    "Image enhancement could not be completed. Please try again later."
)

INTERNAL_ERROR_CODE = "INTERNAL_ERROR"
INTERNAL_ERROR_MESSAGE = (
    "Something went wrong while processing your request. Please try again later."
)


def public_failure_for_job(job):
    if job.status != job.Status.FAILED:
        return None

    internal_message = (job.error_message or "").lower()
    unavailable_markers = (
        "failed to connect",
        "timeout",
        "timed out",
        "connection refused",
        "inference unavailable",
        "model unavailable",
        "pulse model",
        "no model",
        "no image enhancement model",
        "not configured",
        "dispatch failed",
        "broker",
        "redis",
        "queue",
        "worker",
    )

    if any(marker in internal_message for marker in unavailable_markers):
        return {
            "code": INFERENCE_UNAVAILABLE_CODE,
            "message": INFERENCE_UNAVAILABLE_MESSAGE,
        }

    return {
        "code": PROCESSING_FAILED_CODE,
        "message": PROCESSING_FAILED_MESSAGE,
    }
