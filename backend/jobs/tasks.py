import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.core.management import call_command
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Max, Q
from django.utils import timezone

from .admission import (
    AdmissionUnavailable,
    ensure_job_reservation,
    reconcile_job_reservations,
    release_job_reservation,
)
from .models import Job
from .services import mark_job_failed, process_job

logger = logging.getLogger(__name__)


def _default_queue_depth():
    connection = collect_queue_metrics.app.connection_for_read()
    try:
        channel = connection.channel()
        try:
            return int(channel.client.llen("default"))
        finally:
            channel.close()
    finally:
        connection.release()


@shared_task(
    name="jobs.tasks.process_job_task",
    queue="processing",
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_job_task(job_id: int):
    """Process a job once. Failures are persisted on the Job record."""
    try:
        job = Job.objects.get(id=job_id)
    except Job.DoesNotExist:
        try:
            release_job_reservation(job_id)
        except AdmissionUnavailable:
            logger.exception("Could not release reservation for missing job %s", job_id)
        return f"Job {job_id} does not exist."

    if job.status != Job.Status.QUEUED:
        is_releasable = job.status in (
            Job.Status.COMPLETED,
            Job.Status.FAILED,
            Job.Status.EXPIRED,
        ) or (
            job.status == Job.Status.CANCELLED
            and (job.started_at is None or job.finished_at is not None)
        )
        if is_releasable:
            try:
                release_job_reservation(job_id)
            except AdmissionUnavailable:
                logger.exception(
                    "Could not release reservation for terminal job %s", job_id
                )
        return f"Job {job_id} is not in a queued state (current: {job.status})."

    processing_lease = (
        settings.CELERY_TASK_TIME_LIMIT
        + settings.JOB_STALE_PROCESSING_GRACE_SECONDS
        + 60
    )
    try:
        if not ensure_job_reservation(job.id, processing_lease):
            mark_job_failed(job, "Job capacity reservation is no longer available.")
            release_job_reservation(job.id)
            return f"Job {job_id} failed because capacity could not be reserved."
    except AdmissionUnavailable:
        logger.exception("Could not verify admission reservation for job %s", job.id)
        raise

    try:
        return process_job(job.id)
    finally:
        try:
            job.refresh_from_db()
            if job.status not in (Job.Status.QUEUED, Job.Status.PROCESSING):
                release_job_reservation(job.id)
        except AdmissionUnavailable:
            logger.exception("Could not release reservation after job %s", job.id)


@shared_task(
    name="jobs.tasks.cleanup_expired_jobs_task",
    queue="cleanup",
)
def cleanup_expired_jobs_task():
    """Clean up expired jobs and files."""
    try:
        result = reconcile_job_reservations()
        logger.info("Job reservation reconciliation: %s", result)
    except AdmissionUnavailable:
        logger.exception("Job reservation reconciliation failed")
    call_command("cleanup_expired_files")
    return "Expired files cleanup completed."


@shared_task(
    name="jobs.tasks.cleanup_old_job_metadata_task",
    queue="cleanup",
    ignore_result=True,
)
def cleanup_old_job_metadata_task():
    """Prune old terminal records after their files have been removed."""
    call_command("cleanup_old_job_metadata")
    return "Old job metadata cleanup completed."


@shared_task(
    name="jobs.tasks.check_job_expiry",
    queue="cleanup",
)
def check_job_expiry():
    """Check and mark expired jobs."""
    now = timezone.now()
    expired_jobs = Job.objects.filter(
        expires_at__lte=now,
        status=Job.Status.QUEUED,
    )
    count = expired_jobs.update(
        status=Job.Status.EXPIRED,
        finished_at=now,
        updated_at=now,
    )
    return f"Marked {count} jobs as expired."


@shared_task(
    name="jobs.tasks.collect_queue_metrics",
    queue="cleanup",
    ignore_result=True,
)
def collect_queue_metrics():
    """Log an anonymous queue snapshot and recent one-hour job metrics."""
    captured_at = timezone.now()
    window_start = captured_at - timedelta(minutes=60)
    default_queue_depth = _default_queue_depth()
    recent_jobs = Q(
        started_at__gte=window_start,
        started_at__lte=captured_at,
    )
    recently_finished = Q(
        finished_at__gte=window_start,
        finished_at__lte=captured_at,
    )
    recent_completed = Q(
        completed_at__gte=window_start,
        completed_at__lte=captured_at,
    )

    metrics = Job.objects.aggregate(
        queued_jobs=Count("id", filter=Q(status=Job.Status.QUEUED)),
        processing_jobs=Count("id", filter=Q(status=Job.Status.PROCESSING)),
        average_queue_wait=Avg(
            ExpressionWrapper(
                F("started_at") - F("created_at"),
                output_field=DurationField(),
            ),
            filter=recent_jobs & Q(created_at__isnull=False),
        ),
        maximum_queue_wait=Max(
            ExpressionWrapper(
                F("started_at") - F("created_at"),
                output_field=DurationField(),
            ),
            filter=recent_jobs & Q(created_at__isnull=False),
        ),
        average_processing_time_ms=Avg(
            "processing_time_ms",
            filter=recent_completed & Q(processing_time_ms__isnull=False),
        ),
        completed_jobs=Count(
            "id",
            filter=recently_finished & Q(status=Job.Status.COMPLETED),
        ),
        failed_jobs=Count(
            "id",
            filter=recently_finished & Q(status=Job.Status.FAILED),
        ),
        cancelled_jobs=Count(
            "id",
            filter=recently_finished & Q(status=Job.Status.CANCELLED),
        ),
        expired_jobs=Count(
            "id",
            filter=recently_finished & Q(status=Job.Status.EXPIRED),
        ),
    )

    average_wait = metrics.pop("average_queue_wait")
    maximum_wait = metrics.pop("maximum_queue_wait")
    metrics["average_queue_wait_seconds"] = (
        round(average_wait.total_seconds(), 3) if average_wait is not None else None
    )
    metrics["maximum_queue_wait_seconds"] = (
        round(maximum_wait.total_seconds(), 3) if maximum_wait is not None else None
    )
    average_processing_ms = metrics["average_processing_time_ms"]
    metrics["average_processing_time_ms"] = (
        round(average_processing_ms, 2) if average_processing_ms is not None else None
    )

    snapshot = {
        "captured_at": captured_at.isoformat(),
        "window_start": window_start.isoformat(),
        "window_end": captured_at.isoformat(),
        "unexpected_default_queue_depth": default_queue_depth,
        "current": {
            "queued_jobs": metrics.pop("queued_jobs"),
            "processing_jobs": metrics.pop("processing_jobs"),
        },
        "last_60_minutes": metrics,
    }
    if default_queue_depth:
        logger.warning(
            "Celery default queue has %s unconsumed task(s); "
            "all application tasks should have explicit queue routing.",
            default_queue_depth,
        )
    logger.info("Celery queue performance metrics: %s", snapshot)
    return snapshot
