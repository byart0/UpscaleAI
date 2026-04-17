from celery import shared_task
from django.core.management import call_command
from .models import Job
from .services import process_job as process_job_service


@shared_task
def process_job_task(job_id: int):
    try:
        job = Job.objects.get(id=job_id)
    except Job.DoesNotExist:
        return f"Job {job_id} does not exist."

    allowed_statuses = [Job.Status.PENDING]
    if hasattr(Job.Status, "QUEUED"):
        allowed_statuses.append(Job.Status.QUEUED)

    if job.status not in allowed_statuses:
        return f"Job {job_id} is not in a processable state."

    return process_job_service(job.id)
@shared_task
def cleanup_expired_jobs_task():
    call_command("cleanup_expired_files")
    return "Expired files cleanup completed."