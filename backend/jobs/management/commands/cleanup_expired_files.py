import logging
import os

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from jobs.models import Job, JobFile

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Delete expired input and output files and clear file references from database"

    def handle(self, *args, **kwargs):
        now = timezone.now()

        expired_jobs = Job.objects.filter(
            expires_at__lt=now
        ).exclude(status=Job.Status.EXPIRED)

        self.stdout.write(f"Found {expired_jobs.count()} expired job(s).")
        self.stdout.write(f"MEDIA_ROOT = {settings.MEDIA_ROOT}")

        deleted_inputs = 0
        deleted_outputs = 0

        for job in expired_jobs:
            input_deleted = False
            output_deleted = False

            input_file = JobFile.objects.filter(
                job=job,
                file_type=JobFile.FileType.INPUT,
            ).first()

            output_file = JobFile.objects.filter(
                job=job,
                file_type=JobFile.FileType.OUTPUT,
            ).first()

            if input_file and input_file.storage_path:
                input_path = input_file.storage_path

                if not os.path.isabs(input_path):
                    input_path = os.path.join(settings.MEDIA_ROOT, input_path)

                self.stdout.write(f"Job {job.id} input path: {input_path}")
                self.stdout.write(f"Input exists: {os.path.exists(input_path)}")

                if os.path.exists(input_path):
                    os.remove(input_path)
                    input_deleted = True
                    deleted_inputs += 1

                # Mark file as deleted
                input_file.is_deleted = True
                input_file.deleted_at = now
                input_file.storage_path = None
                input_file.stored_name = None
                input_file.sha256_hash = None
                input_file.save(
                    update_fields=[
                        "is_deleted",
                        "deleted_at",
                        "storage_path",
                        "stored_name",
                        "sha256_hash",
                        "updated_at",
                    ]
                )

            if output_file and output_file.storage_path:
                output_path = output_file.storage_path

                if not os.path.isabs(output_path):
                    output_path = os.path.join(settings.MEDIA_ROOT, output_path)

                self.stdout.write(f"Job {job.id} output path: {output_path}")
                self.stdout.write(f"Output exists: {os.path.exists(output_path)}")

                if os.path.exists(output_path):
                    os.remove(output_path)
                    output_deleted = True
                    deleted_outputs += 1

                # Mark file as deleted
                output_file.is_deleted = True
                output_file.deleted_at = now
                output_file.storage_path = None
                output_file.stored_name = None
                output_file.sha256_hash = None
                output_file.save(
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
            job.status = Job.Status.EXPIRED
            job.save(
                update_fields=[
                    "input_filename",
                    "output_filename",
                    "status",
                    "updated_at",
                ]
            )

            self.stdout.write(
                f"Job {job.id}: input_deleted={input_deleted}, output_deleted={output_deleted}"
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Cleanup completed. Expired jobs={expired_jobs.count()}, "
                f"deleted_inputs={deleted_inputs}, deleted_outputs={deleted_outputs}"
            )
        )