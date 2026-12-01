import hashlib
import io
import logging
import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers

from .admission import (
    AdmissionUnavailable,
    bind_upload_reservation,
    release_job_reservation,
)
from .models import AIModel, Job, JobFile, JobMetric
from .public_errors import public_failure_for_job
from .validators import validate_uploaded_image, strip_exif, calculate_sha256

logger = logging.getLogger(__name__)


class JobCreateSerializer(serializers.Serializer):
    ai_model_id = serializers.IntegerField(required=False)
    ai_model_slug = serializers.SlugField(required=False)
    file = serializers.FileField()
    parameters_json = serializers.JSONField(required=False)

    def validate(self, attrs):
        has_model_id = "ai_model_id" in attrs
        has_model_slug = "ai_model_slug" in attrs
        if has_model_id == has_model_slug:
            raise serializers.ValidationError(
                {"ai_model": "Provide exactly one of ai_model_id or ai_model_slug."}
            )

        ai_model_id = attrs.get("ai_model_id")
        ai_model_slug = attrs.get("ai_model_slug")
        try:
            if ai_model_slug:
                ai_model = AIModel.objects.get(
                    slug=ai_model_slug,
                    is_active=True,
                    is_public=True,
                )
            else:
                ai_model = AIModel.objects.get(
                    id=ai_model_id,
                    is_active=True,
                    is_public=True,
                )
        except AIModel.DoesNotExist:
            field = "ai_model_slug" if ai_model_slug else "ai_model_id"
            raise serializers.ValidationError(
                {field: "Invalid or unavailable AI model."}
            )

        attrs["ai_model"] = ai_model
        return attrs

    def validate_file(self, file):
        try:
            validate_uploaded_image(file)
        except DjangoValidationError as exc:
            messages = [str(message) for message in exc.messages]
            if any(message.startswith("Invalid image file:") for message in messages):
                messages = ["Invalid image file."]
            raise serializers.ValidationError(messages)
        
        return file

    def create(self, validated_data):
        ai_model = validated_data["ai_model"]
        uploaded_file = validated_data["file"]
        admission_reservation = validated_data.pop("admission_reservation")

        original_name = uploaded_file.name
        extension = os.path.splitext(original_name)[1].lower()
        safe_name = f"{uuid.uuid4().hex}{extension}"

        relative_path = f"uploads/{safe_name}"
        absolute_path = os.path.join(settings.MEDIA_ROOT, relative_path)
        input_file_created = False

        os.makedirs(os.path.dirname(absolute_path), exist_ok=True)

        # Decode and strip metadata before storing user-controlled image bytes.
        uploaded_file.seek(0)
        original_bytes = uploaded_file.read()
        try:
            clean_bytes = strip_exif(original_bytes)
        except Exception as exc:
            raise serializers.ValidationError(
                {"file": "The uploaded image could not be safely processed."}
            ) from exc

        # Calculate SHA256 of the clean image
        sha256 = hashlib.sha256(clean_bytes)

        try:
            with transaction.atomic():
                job = Job.objects.create(
                    ai_model=ai_model,
                    status=Job.Status.QUEUED,
                    queue_name="processing",
                    input_filename=relative_path,
                    parameters_json=validated_data.get("parameters_json", {}),
                )
                bind_upload_reservation(admission_reservation, job.id)
                descriptor = os.open(
                    absolute_path,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
                input_file_created = True
                with os.fdopen(descriptor, "wb") as destination:
                    destination.write(clean_bytes)

                JobFile.objects.create(
                    job=job,
                    file_type=JobFile.FileType.INPUT,
                    storage_path=relative_path,
                    original_name=original_name,
                    stored_name=safe_name,
                    mime_type=uploaded_file.content_type,
                    size_bytes=len(clean_bytes),
                    sha256_hash=sha256.hexdigest(),
                    is_temporary=True,
                    expires_at=job.expires_at,
                )
        except Exception:
            if "job" in locals():
                try:
                    release_job_reservation(job.id)
                except AdmissionUnavailable:
                    logger.exception(
                        "Could not release admission reservation for failed job %s",
                        job.id,
                    )
            if input_file_created and os.path.exists(absolute_path):
                try:
                    os.remove(absolute_path)
                except OSError:
                    logger.exception("Could not remove failed upload file %s", safe_name)
            raise

        return job


class JobCreateResponseSerializer(serializers.ModelSerializer):
    """Serializer for POST response - includes access token for job creation only."""
    status_url = serializers.SerializerMethodField()
    failure = serializers.SerializerMethodField()
    
    class Meta:
        model = Job
        fields = [
            "id",
            "status",
            "access_token",  # CRITICAL: Include token in POST response only
            "expires_at",
            "status_url",
            "failure",
            "created_at",
        ]
    
    def get_status_url(self, obj):
        return f"/api/jobs/{obj.id}/"

    def get_failure(self, obj):
        return public_failure_for_job(obj)


class JobSerializer(serializers.ModelSerializer):
    """Serializer for GET responses - NO access token."""
    ai_model_name = serializers.CharField(source="ai_model.name", read_only=True)
    display_output_name = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    failure = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = [
            "id",
            "ai_model",
            "ai_model_name",
            "status",
            # "access_token",  # CRITICAL: NOT included in GET responses
            "input_filename",
            "output_filename",
            "display_output_name",
            "parameters_json",
            "failure",
            "queue_name",
            "processing_time_ms",
            "started_at",
            "completed_at",
            "finished_at",
            "expires_at",
            "download_url",
            "created_at",
            "updated_at",
        ]

    def get_display_output_name(self, obj):
        input_file = obj.files.filter(file_type=JobFile.FileType.INPUT).first()

        if not input_file or not input_file.original_name:
            return "enhanced_image.png"

        original_name = os.path.basename(input_file.original_name)
        name, ext = os.path.splitext(original_name)

        if not ext:
            ext = ".png"

        return f"{name}_enhanced{ext}"
    
    def get_download_url(self, obj):
        # The access token is sent in X-Job-Access-Token, not in this URL.
        if obj.status == Job.Status.COMPLETED:
            return f"/api/jobs/{obj.id}/download/"
        return None

    def get_failure(self, obj):
        return public_failure_for_job(obj)
