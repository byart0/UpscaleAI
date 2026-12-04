from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from jobs.models import Job


class Command(BaseCommand):
    help = "Delete old terminal job records whose file references have been cleaned"

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=500)

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size < 1:
            raise CommandError("--batch-size must be greater than zero")

        now = timezone.now()
        cutoff = now - timedelta(days=settings.JOB_METADATA_RETENTION_DAYS)
        candidates = (
            Job.objects.filter(
                status__in=[
                    Job.Status.COMPLETED,
                    Job.Status.FAILED,
                    Job.Status.CANCELLED,
                    Job.Status.EXPIRED,
                ],
                finished_at__lt=cutoff,
                expires_at__lte=now,
            )
            .filter(
                Q(input_filename__isnull=True) | Q(input_filename=""),
                Q(output_filename__isnull=True) | Q(output_filename=""),
            )
            .exclude(
                files__storage_path__isnull=False,
            )
            .order_by("finished_at")
            .values_list("id", flat=True)
            .distinct()[:batch_size]
        )
        job_ids = list(candidates)

        if job_ids:
            Job.objects.filter(id__in=job_ids).delete()

        self.stdout.write(
            self.style.SUCCESS(
                f"Old job metadata cleanup completed. deleted_jobs={len(job_ids)}"
            )
        )
