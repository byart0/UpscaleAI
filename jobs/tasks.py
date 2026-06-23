from celery import shared_task
from django.core.management import call_command
from django.utils import timezone

from .models import Job
from .services import process_job


@shared_task(
    name="jobs.tasks.process_job_task",
    queue="processing",
)
def process_job_task(job_id: int):
    """Process a job once. Failures are persisted on the Job record."""
    try:
        job = Job.objects.get(id=job_id)
    except Job.DoesNotExist:
        return f"Job {job_id} does not exist."

    if job.status != Job.Status.QUEUED:
        return f"Job {job_id} is not in a queued state (current: {job.status})."

    return process_job(job.id)


@shared_task(
    name="jobs.tasks.cleanup_expired_jobs_task",
    queue="cleanup",
)
def cleanup_expired_jobs_task():
    """Clean up expired jobs and files."""
    call_command("cleanup_expired_files")
    return "Expired files cleanup completed."


@shared_task(
    name="jobs.tasks.check_job_expiry",
    queue="cleanup",
)
def check_job_expiry():
    """Check and mark expired jobs."""
    expired_jobs = Job.objects.filter(
        expires_at__lte=timezone.now(),
        status=Job.Status.QUEUED,
    )
    count = expired_jobs.update(status=Job.Status.EXPIRED)
    return f"Marked {count} jobs as expired."
