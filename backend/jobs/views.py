import os
import logging
import socket
from urllib.parse import urlparse
from hmac import compare_digest

from django.conf import settings
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from .models import Job, JobFile
from .serializers import JobCreateSerializer, JobCreateResponseSerializer, JobSerializer
from .services import mark_job_failed
from .tasks import process_job_task

logger = logging.getLogger(__name__)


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


@api_view(["GET"])
def health_check(request):
    return Response({"status": "ok"})


class UploadThrottle(AnonRateThrottle):
    """Rate limiting for anonymous upload endpoint."""
    scope = 'upload'


@api_view(["POST"])
@throttle_classes([UploadThrottle])
def jobs_collection(request):
    """Create a new job. POST only - no public listing."""
    serializer = JobCreateSerializer(data=request.data)
    if serializer.is_valid():
        job = serializer.save()
        try:
            ensure_broker_reachable()
            process_job_task.apply_async(args=[job.id], retry=False)
        except Exception as exc:
            mark_job_failed(job, f"Job dispatch failed: {str(exc)}")
            logger.exception("Failed to enqueue processing task for job %s", job.id)
        # Use JobCreateResponseSerializer to include token in creation response
        job.refresh_from_db()
        response_serializer = JobCreateResponseSerializer(job)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
def job_detail(request, job_id):
    """Get job details. Requires valid access token."""
    job = get_object_or_404(
        Job.objects.select_related("ai_model"),
        id=job_id,
    )
    
    # Verify access token
    token = request.query_params.get("token")
    if not verify_access_token(job, token):
        return Response(
            {"error": "Invalid access token."},
            status=status.HTTP_403_FORBIDDEN,
        )
    
    serializer = JobSerializer(job)
    return Response(serializer.data)


@api_view(["POST"])
def cancel_job(request, job_id):
    """Cancel a queued or processing job. Requires valid access token."""
    job = get_object_or_404(Job, id=job_id)

    # Verify access token
    token = request.query_params.get("token")
    if not verify_access_token(job, token):
        return Response(
            {"error": "Invalid access token."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if job.status not in [Job.Status.QUEUED, Job.Status.PROCESSING]:
        return Response(
            {"error": f"Cannot cancel job with status: {job.status}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    job.status = Job.Status.CANCELLED
    job.error_message = "Job cancelled by user"
    job.completed_at = timezone.now()
    job.save(update_fields=["status", "error_message", "completed_at", "updated_at"])

    serializer = JobSerializer(job)
    return Response(
        {
            "message": "Job cancelled successfully.",
            "job": serializer.data,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
def download_job(request, job_id):
    """Download the enhanced output image. Requires valid access token."""
    job = get_object_or_404(Job, id=job_id)

    # Verify access token
    token = request.query_params.get("token")
    if not verify_access_token(job, token):
        return Response(
            {"error": "Invalid access token."},
            status=status.HTTP_403_FORBIDDEN,
        )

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
    if job.expires_at and timezone.now() > job.expires_at:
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
    file_path = os.path.abspath(file_path)
    media_root = os.path.abspath(settings.MEDIA_ROOT)
    if not file_path.startswith(media_root + os.sep):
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
        response["Content-Disposition"] = f'attachment; filename="{output_file.original_name}"'
        return response
    except Exception as e:
        return Response(
            {"error": f"Failed to download file: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
