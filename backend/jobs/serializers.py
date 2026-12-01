import hashlib
import io
import os
import uuid

from django.conf import settings
from django.db import transaction
from rest_framework import serializers

from .models import AIModel, Job, JobFile, JobMetric
from .public_errors import public_failure_for_job
from .validators import validate_uploaded_image, strip_exif, calculate_sha256


class JobCreateSerializer(serializers.Serializer):
    ai_model_id = serializers.IntegerField()
    file = serializers.FileField()
    parameters_json = serializers.JSONField(required=False)

    def validate_ai_model_id(self, value):
        try:
            AIModel.objects.get(id=value, is_active=True, is_public=True)
        except AIModel.DoesNotExist:
            raise serializers.ValidationError("Invalid or unavailable AI model.")
        return value

    def validate_file(self, file):
        # Use comprehensive validation
        try:
            validate_uploaded_image(file)
        except Exception as e:
            raise serializers.ValidationError(str(e))
        
        return file

    def create(self, validated_data):
        ai_model = AIModel.objects.get(id=validated_data["ai_model_id"])
        uploaded_file = validated_data["file"]

        original_name = uploaded_file.name
        extension = os.path.splitext(original_name)[1].lower()
        safe_name = f"{uuid.uuid4().hex}{extension}"

        relative_path = f"uploads/{safe_name}"
        absolute_path = os.path.join(settings.MEDIA_ROOT, relative_path)

        os.makedirs(os.path.dirname(absolute_path), exist_ok=True)

        # Read file content and strip EXIF
        uploaded_file.seek(0)
        original_bytes = uploaded_file.read()
        
        try:
            # Try to strip EXIF metadata
            clean_bytes = strip_exif(original_bytes)
        except Exception:
            # If stripping fails, use original (shouldn't happen after validation)
            clean_bytes = original_bytes
        
        # Calculate SHA256 of the clean image
        sha256 = hashlib.sha256(clean_bytes)

        # Save clean image
        with open(absolute_path, "wb") as destination:
            destination.write(clean_bytes)

        with transaction.atomic():
            job = Job.objects.create(
                ai_model=ai_model,
                status=Job.Status.QUEUED,
                queue_name="default",
                input_filename=relative_path,
                parameters_json=validated_data.get("parameters_json", {}),
            )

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
        return f"/api/jobs/{obj.id}/?token={obj.access_token}"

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
        # Intentionally tokenless. The frontend must append ?token=<POST access_token>
        # when calling this URL so tokens are not repeated in GET response bodies.
        if obj.status == Job.Status.COMPLETED:
            return f"/api/jobs/{obj.id}/download/"
        return None

    def get_failure(self, obj):
        return public_failure_for_job(obj)
