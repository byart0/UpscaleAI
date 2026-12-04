from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.crypto import get_random_string


class AIModel(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    description = models.TextField(blank=True, null=True)
    task_type = models.CharField(max_length=50)
    is_active = models.BooleanField(default=True)
    is_public = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_models"
        ordering = ["name"]

    def __str__(self):
        return self.name


def default_expires_at():
    return timezone.now() + timedelta(
        seconds=getattr(settings, "JOB_QUEUE_TIMEOUT_SECONDS", 180)
    )


def generate_access_token():
    return get_random_string(64)


class Job(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    ai_model = models.ForeignKey(
        AIModel,
        on_delete=models.PROTECT,
        related_name="jobs",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    input_filename = models.CharField(max_length=255, blank=True, null=True)
    output_filename = models.CharField(max_length=255, blank=True, null=True)
    parameters_json = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, null=True)
    queue_name = models.CharField(max_length=100, blank=True, null=True)
    access_token = models.CharField(
        max_length=64,
        unique=True,
        default=generate_access_token,
        editable=False,
    )
    processing_time_ms = models.PositiveIntegerField(blank=True, null=True)
    started_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    finished_at = models.DateTimeField(blank=True, null=True)
    expires_at = models.DateTimeField(default=default_expires_at)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "jobs"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Job {self.id} - {self.status}"


class JobFile(models.Model):
    class FileType(models.TextChoices):
        INPUT = "input", "Input"
        OUTPUT = "output", "Output"
        PREVIEW = "preview", "Preview"
        OTHER = "other", "Other"

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        related_name="files",
    )
    file_type = models.CharField(max_length=20, choices=FileType.choices)
    storage_path = models.TextField(blank=True, null=True)
    stored_name = models.CharField(max_length=255, blank=True, null=True)
    original_name = models.CharField(max_length=255, blank=True, null=True)
    mime_type = models.CharField(max_length=100, blank=True, null=True)
    size_bytes = models.BigIntegerField(blank=True, null=True)
    sha256_hash = models.CharField(max_length=64, blank=True, null=True)
    is_temporary = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(blank=True, null=True)
    expires_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "job_files"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.file_type} file for job {self.job_id}"


class JobMetric(models.Model):
    """
    Academic metadata and metrics for completed jobs.
    Images are deleted after expiration, but metrics remain for analysis.
    """

    job = models.OneToOneField(
        Job,
        on_delete=models.CASCADE,
        related_name="metrics",
    )

    # Image dimensions
    input_width = models.IntegerField(null=True, blank=True)
    input_height = models.IntegerField(null=True, blank=True)
    output_width = models.IntegerField(null=True, blank=True)
    output_height = models.IntegerField(null=True, blank=True)

    # File sizes
    input_file_size = models.PositiveIntegerField(null=True, blank=True)
    output_file_size = models.PositiveIntegerField(null=True, blank=True)

    # Hash values for integrity checking
    input_sha256 = models.CharField(max_length=64, blank=True)
    output_sha256 = models.CharField(max_length=64, blank=True)

    # Processing information
    processing_time_ms = models.PositiveIntegerField(null=True, blank=True)
    model_slug = models.CharField(max_length=100, blank=True)

    # Quality metrics (to be populated by the image enhancement model)
    quality_score_before = models.FloatField(null=True, blank=True)
    quality_score_after = models.FloatField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "job_metrics"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Metrics for job {self.job_id}"
