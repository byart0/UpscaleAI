import hashlib
import logging
import os
import socket
import time
import uuid
from functools import lru_cache
from hmac import compare_digest
from urllib.parse import urlparse

import redis
from django.conf import settings
from django.core.cache import cache
from django.http import FileResponse
from django.core.exceptions import RequestDataTooBig
from django.utils.http import content_disposition_header
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from .admission import (
    AdmissionUnavailable,
    release_reservation,
    reserve_upload_capacity,
)
from .models import Job, JobFile
from .serializers import JobCreateSerializer, JobCreateResponseSerializer, JobSerializer
from .services import mark_job_failed
from .tasks import process_job_task

logger = logging.getLogger(__name__)

_UPLOAD_THROTTLE_SCRIPT = """
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call("ZREMRANGEBYSCORE", KEYS[1], "-inf", now - window)
local count = redis.call("ZCARD", KEYS[1])
if count >= limit then
    local oldest = redis.call("ZRANGE", KEYS[1], 0, 0, "WITHSCORES")
    local retry_after = math.ceil(math.max(1, tonumber(oldest[2]) + window - now))
    return {0, retry_after, count}
end
redis.call("ZADD", KEYS[1], now, ARGV[4])
redis.call("EXPIRE", KEYS[1], math.ceil(window) + 1)
return {1, 0, count + 1}
"""


@lru_cache(maxsize=1)
def _upload_throttle_redis_client():
    return redis.Redis.from_url(
        settings.REDIS_CACHE_URL,
        decode_responses=True,
        socket_connect_timeout=settings.CELERY_BROKER_CONNECTION_TIMEOUT,
        socket_timeout=settings.CELERY_BROKER_CONNECTION_TIMEOUT,
    )


def ensure_broker_reachable(timeout=0.25):
    broker_url = urlparse(settings.CELERY_BROKER_URL)
    if broker_url.scheme not in {"redis", "rediss"}:
        return

    host = broker_url.hostname or "localhost"
    port = broker_url.port or 6379
    with socket.create_connection((host, port), timeout=timeout):
        return


def verify_access_token(job, token):
    """
    Verify that the provided token matches the job's access token.
    Uses constant-time comparison to prevent timing attacks.
    
    Args:
        job: Job instance
        token: Access token from request
        
    Returns:
        True if token is valid, False otherwise
    """
    if not token:
        return False
    # Use constant-time comparison to prevent timing attacks
    return compare_digest(str(token or ""), str(job.access_token or ""))


def request_job_access_token(request):
    return request.headers.get("X-Job-Access-Token", "")


@api_view(["GET"])
def health_check(request):
    return Response({"status": "ok"})


class UploadThrottle(AnonRateThrottle):
    """Atomically rate limit uploads across application processes."""
    scope = 'upload'

    @staticmethod
    def _cache_key_for_ident(ident):
        digest = hashlib.sha256(ident.encode()).hexdigest()
        prefix = getattr(
            settings,
            "CACHE_KEY_PREFIX",
            settings.CACHES["default"].get("KEY_PREFIX", "upscaleai"),
        )
        return f"{prefix}:throttle:upload:{digest}"

    def allow_request(self, request, view):
        ident = self.get_ident(request)
        key = self._cache_key_for_ident(ident)
        try:
            allowed, retry_after, self.count = _upload_throttle_redis_client().eval(
                _UPLOAD_THROTTLE_SCRIPT,
                1,
                key,
                time.time(),
                self.duration,
                self.num_requests,
                uuid.uuid4().hex,
            )
        except redis.exceptions.RedisError as exc:
            raise UploadThrottleUnavailable() from exc
        self.retry_after = retry_after
        return bool(allowed)

    def wait(self):
        return self.retry_after or None


class UploadThrottleUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "Upload rate limiting is temporarily unavailable."
    default_code = "upload_throttle_unavailable"


class JobStatusThrottle(AnonRateThrottle):
    scope = "job_status"


class JobCancelThrottle(AnonRateThrottle):
    scope = "job_cancel"


class JobDownloadThrottle(AnonRateThrottle):
    scope = "job_download"


def _not_found_response():
    return Response(
        {"error": "Job not found."},
        status=status.HTTP_404_NOT_FOUND,
    )


def _get_authorized_job(request, job_id, *, related_model=False):
    queryset = Job.objects.all()
    if related_model:
        queryset = queryset.select_related("ai_model")
    job = queryset.filter(id=job_id).first()
    if job is None or not verify_access_token(
        job,
        request_job_access_token(request),
    ):
        return None
    return job


@api_view(["POST"])
@throttle_classes([UploadThrottle])
def jobs_collection(request):
    """Create a new job. POST only - no public listing."""
    try:
        reservation_id = reserve_upload_capacity()
    except AdmissionUnavailable:
        return Response(
            {
                "code": "CAPACITY_UNAVAILABLE",
                "message": "Job capacity is temporarily unavailable. Please retry shortly.",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": str(settings.ADMISSION_RETRY_AFTER_SECONDS)},
        )

    if reservation_id is None:
        return Response(
            {
                "code": "CAPACITY_EXCEEDED",
                "message": "The processing queue is full. Please retry shortly.",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": str(settings.ADMISSION_RETRY_AFTER_SECONDS)},
        )

    job = None
    keep_reservation = False
    try:
        content_length = request.META.get("CONTENT_LENGTH")
        if content_length:
            try:
                body_size = int(content_length)
            except ValueError:
                return Response(
                    {"error": "Invalid upload request size."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if body_size < 0:
                return Response(
                    {"error": "Invalid upload request size."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if body_size > settings.MAX_REQUEST_BODY_BYTES:
                return Response(
                    {"error": "Upload request is too large."},
                    status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                )

        serializer = JobCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        job = serializer.save(admission_reservation=reservation_id)
        try:
            process_job_task.apply_async(
                args=[job.id],
                retry=False,
                expires=settings.JOB_QUEUE_TIMEOUT_SECONDS,
            )
        except Exception:
            mark_job_failed(job, "Job dispatch failed.")
            logger.exception("Failed to enqueue processing task for job %s", job.id)
            # A broker publish can fail after Redis has accepted the message.
            # Keep its bounded reservation until the task is consumed or leased out.
            keep_reservation = True
        else:
            keep_reservation = True

        job.refresh_from_db()
        response_serializer = JobCreateResponseSerializer(job)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)
    except RequestDataTooBig:
        return Response(
            {"error": "Upload request is too large."},
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )
    except AdmissionUnavailable:
        if job is not None:
            mark_job_failed(job, "Job capacity reservation failed.")
        return Response(
            {
                "code": "CAPACITY_UNAVAILABLE",
                "message": "Job capacity is temporarily unavailable. Please retry shortly.",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": str(settings.ADMISSION_RETRY_AFTER_SECONDS)},
        )
    finally:
        if not keep_reservation:
            try:
                release_reservation(f"job:{job.id}" if job is not None else reservation_id)
            except AdmissionUnavailable:
                logger.exception("Failed to release upload admission reservation")


@api_view(["GET"])
@throttle_classes([JobStatusThrottle])
def job_detail(request, job_id):
    """Get job details. Requires valid access token."""
    job = _get_authorized_job(request, job_id, related_model=True)
    if job is None:
        return _not_found_response()
    serializer = JobSerializer(job)
    return Response(serializer.data)


@api_view(["POST"])
@throttle_classes([JobCancelThrottle])
def cancel_job(request, job_id):
    """Cancel a queued or processing job. Requires valid access token."""
    job = _get_authorized_job(request, job_id)
    if job is None:
        return _not_found_response()

    cancelled_at = timezone.now()
    updated = 0
    for active_status in (Job.Status.QUEUED, Job.Status.PROCESSING):
        fields = {
            "status": Job.Status.CANCELLED,
            "error_message": "Job cancelled by user",
            "completed_at": cancelled_at,
            "expires_at": cancelled_at,
            "updated_at": cancelled_at,
        }
        if active_status == Job.Status.QUEUED:
            fields["finished_at"] = cancelled_at
        updated = Job.objects.filter(
            id=job.id,
            status=active_status,
        ).update(**fields)
        if updated:
            break

    job.refresh_from_db()
    if not updated:
        return Response(
            {"error": f"Cannot cancel job with status: {job.status}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    serializer = JobSerializer(job)
    return Response(
        {
            "message": "Job cancelled successfully.",
            "job": serializer.data,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
@throttle_classes([JobDownloadThrottle])
def download_job(request, job_id):
    """Download the enhanced output image. Requires valid access token."""
    job = _get_authorized_job(request, job_id)
    if job is None:
        return _not_found_response()

    # Check job status
    if job.status == Job.Status.EXPIRED:
        return Response(
            {"error": "This result has expired. Please upload the image again."},
            status=status.HTTP_410_GONE,
        )

    if job.status != Job.Status.COMPLETED:
        return Response(
            {"error": f"Job has not completed yet. Status: {job.status}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Check expiration
    if job.expires_at and timezone.now() >= job.expires_at:
        return Response(
            {"error": "This result has expired. Please upload the image again."},
            status=status.HTTP_410_GONE,
        )

    # Get output file
    output_file = job.files.filter(
        file_type=JobFile.FileType.OUTPUT
    ).first()

    if not output_file or not output_file.storage_path:
        return Response(
            {"error": "Output file not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    # Check if file is deleted
    if output_file.is_deleted:
        return Response(
            {"error": "This result has expired. Please upload the image again."},
            status=status.HTTP_410_GONE,
        )

    # Get absolute path
    file_path = output_file.storage_path
    if not os.path.isabs(file_path):
        file_path = os.path.join(settings.MEDIA_ROOT, file_path)

    # CRITICAL: Prevent path traversal - verify file is within MEDIA_ROOT
    file_path = os.path.realpath(file_path)
    media_root = os.path.realpath(settings.MEDIA_ROOT)
    try:
        is_contained = (
            file_path != media_root
            and os.path.commonpath([media_root, file_path]) == media_root
        )
    except ValueError:
        is_contained = False
    if not is_contained:
        return Response(
            {"error": "Invalid file path."},
            status=status.HTTP_403_FORBIDDEN,
        )

    # Verify file exists
    if not os.path.exists(file_path):
        return Response(
            {"error": "Output file not found on server."},
            status=status.HTTP_404_NOT_FOUND,
        )

    # Return file as download
    try:
        response = FileResponse(open(file_path, "rb"))
        response["Content-Type"] = output_file.mime_type
        response["Content-Disposition"] = content_disposition_header(
            True,
            output_file.original_name or "upscaled-image.png",
        )
        return response
    except OSError:
        logger.exception("Failed to open output file for job %s", job.id)
        return Response(
            {"error": "The result image is temporarily unavailable."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
