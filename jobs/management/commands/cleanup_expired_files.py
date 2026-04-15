import os

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from jobs.models import Job, JobFile


class Command(BaseCommand):
    help = "Delete expired input and output files"

    def handle(self, *args, **kwargs):
        expired_jobs = Job.objects.filter(expires_at__lt=timezone.now())

        self.stdout.write(f"Found {expired_jobs.count()} expired job(s).")
        self.stdout.write(f"MEDIA_ROOT = {settings.MEDIA_ROOT}")

        deleted_inputs = 0
        deleted_outputs = 0

        for job in expired_jobs:
            input_deleted = False
            output_deleted = False

            input_file = JobFile.objects.filter(job=job, file_type='input').first()

            if input_file:
                input_path = input_file.storage_path

                self.stdout.write(f"Job {job.id} input storage_path: {input_path}")
                self.stdout.write(f"Input exists: {os.path.exists(input_path)}")

                if os.path.exists(input_path):
                    os.remove(input_path)
                    input_deleted = True
                    deleted_inputs += 1

            if job.output_filename:
                output_path = os.path.join(settings.MEDIA_ROOT, 'outputs', job.output_filename)

                self.stdout.write(f"Job {job.id} output path: {output_path}")
                self.stdout.write(f"Output exists: {os.path.exists(output_path)}")

                if os.path.exists(output_path):
                    os.remove(output_path)
                    output_deleted = True
                    deleted_outputs += 1

            job.status = 'expired'
            job.save(update_fields=['status'])

            self.stdout.write(
                f"Job {job.id}: input_deleted={input_deleted}, output_deleted={output_deleted}"
            )

        self.stdout.write(
            f"Cleanup completed. Expired jobs={expired_jobs.count()}, "
            f"deleted_inputs={deleted_inputs}, deleted_outputs={deleted_outputs}"
        )