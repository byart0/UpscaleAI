import hashlib
import os
import uuid

from django.conf import settings
from django.db import transaction
from rest_framework import serializers

from .models import AIModel, Job, JobFile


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
        max_size = 5 * 1024 * 1024  # 5 MB
        allowed_types = ["image/jpeg", "image/png"]

        if file.size > max_size:
            raise serializers.ValidationError("File too large. Max 5 MB allowed.")

        if file.content_type not in allowed_types:
            raise serializers.ValidationError("Only PNG and JPEG files are allowed.")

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

        sha256 = hashlib.sha256()
        with open(absolute_path, "wb+") as destination:
            for chunk in uploaded_file.chunks():
                sha256.update(chunk)
                destination.write(chunk)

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
                size_bytes=uploaded_file.size,
                sha256_hash=sha256.hexdigest(),
                is_temporary=True,
                expires_at=job.expires_at,
            )

        return job


class JobSerializer(serializers.ModelSerializer):
    ai_model_name = serializers.CharField(source="ai_model.name", read_only=True)
    display_output_name = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = [
            "id",
            "ai_model",
            "ai_model_name",
            "status",
            "input_filename",
            "output_filename",
            "display_output_name",
            "parameters_json",
            "error_message",
            "queue_name",
            "processing_time_ms",
            "started_at",
            "finished_at",
            "expires_at",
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