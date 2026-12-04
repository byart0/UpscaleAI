import logging
import os
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from jobs.models import Job, JobFile

logger = logging.getLogger(__name__)


def job_is_cleanable(job, now):
    if job.status == Job.Status.QUEUED:
        return job.expires_at <= now
    if job.status == Job.Status.COMPLETED:
        return job.expires_at <= now
    if job.status in (Job.Status.EXPIRED, Job.Status.FAILED):
        return True
    if job.status == Job.Status.CANCELLED:
        if job.started_at is None or job.finished_at is not None:
            return True
        timeout = getattr(settings, "CELERY_TASK_TIME_LIMIT", 30 * 60)
        cancelled_at = job.completed_at
        return bool(
            cancelled_at and cancelled_at <= now - timedelta(seconds=timeout + 60)
        )
    return False


class Command(BaseCommand):
    help = "Delete expired and terminal job files without interrupting active inference"

    def handle(self, *args, **kwargs):
        now = timezone.now()
        expired_queued = Q(status=Job.Status.QUEUED, expires_at__lte=now)
        expired_completed = Q(status=Job.Status.COMPLETED, expires_at__lte=now)
        has_file_references = (
            Q(input_filename__isnull=False)
            | Q(output_filename__isnull=False)
            | Q(files__storage_path__isnull=False)
        )
        terminal_with_files = Q(status=Job.Status.EXPIRED) & has_file_references
        terminal_with_files |= (
            Q(status__in=[Job.Status.FAILED, Job.Status.CANCELLED])
            & has_file_references
        )
        candidate_ids = (
            Job.objects.filter(expired_queued | expired_completed | terminal_with_files)
            .distinct()
            .values_list("id", flat=True)
        )

        media_root = os.path.realpath(settings.MEDIA_ROOT)
        deleted_inputs = 0
        deleted_outputs = 0
        cleaned_jobs = 0

        for job_id in candidate_ids:
            with transaction.atomic():
                try:
                    job = Job.objects.select_for_update().get(id=job_id)
                except Job.DoesNotExist:
                    continue

                if not job_is_cleanable(job, now):
                    continue

                if job.status == Job.Status.QUEUED:
                    job.status = Job.Status.EXPIRED
                    job.finished_at = now

                for job_file in JobFile.objects.select_for_update().filter(
                    job=job,
                ):
                    if not job_file.storage_path:
                        continue

                    file_path = job_file.storage_path
                    if not os.path.isabs(file_path):
                        file_path = os.path.join(media_root, file_path)
                    file_path = os.path.realpath(file_path)

                    if (
                        file_path == media_root
                        or os.path.commonpath([media_root, file_path]) != media_root
                    ):
                        raise ValueError(
                            f"Refusing to delete job file outside MEDIA_ROOT: "
                            f"job={job.id}, file={job_file.id}"
                        )

                    if os.path.isfile(file_path):
                        os.remove(file_path)
                        if job_file.file_type == JobFile.FileType.INPUT:
                            deleted_inputs += 1
                        elif job_file.file_type == JobFile.FileType.OUTPUT:
                            deleted_outputs += 1

                    job_file.is_deleted = True
                    job_file.deleted_at = now
                    job_file.storage_path = None
                    job_file.stored_name = None
                    job_file.sha256_hash = None
                    job_file.save(
                        update_fields=[
                            "is_deleted",
                            "deleted_at",
                            "storage_path",
                            "stored_name",
                            "sha256_hash",
                            "updated_at",
                        ]
                    )

                job.input_filename = None
                job.output_filename = None
                job.save(
                    update_fields=[
                        "input_filename",
                        "output_filename",
                        "status",
                        "finished_at",
                        "updated_at",
                    ]
                )
                cleaned_jobs += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Cleanup completed. jobs={cleaned_jobs}, "
                f"deleted_inputs={deleted_inputs}, deleted_outputs={deleted_outputs}"
            )
        )
