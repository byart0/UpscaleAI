import io
import os
import tempfile
from unittest import mock
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from rest_framework import status
from rest_framework.test import APIClient

from .views import UploadThrottle
from .gpu_client import GPUServiceClient, GPUServiceError
from .models import AIModel, Job, JobFile, JobMetric
from .services import process_job
from config.settings.base import int_env


def image_bytes(format="PNG", size=(10, 10), color=(20, 120, 200)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=format)
    return buffer.getvalue()


def image_bytes_with_metadata():
    buffer = io.BytesIO()
    metadata = PngInfo()
    metadata.add_text("private", "secret-metadata")
    Image.new("RGB", (10, 10), (20, 120, 200)).save(buffer, format="PNG", pnginfo=metadata)
    return buffer.getvalue()


def uploaded_image(name="upload.png"):
    return SimpleUploadedFile(name, image_bytes(), content_type="image/png")


class CriticalSecurityFixTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.ai_model = AIModel.objects.create(
            name="Test Enhancer",
            slug="test-enhancer",
            task_type="enhance",
            is_active=True,
            is_public=True,
        )

    @patch("jobs.views.process_job_task.delay")
    def test_jobs_collection_get_returns_405(self, _delay):
        response = self.client.get("/api/jobs/")

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_upload_throttle_scope_matches_configured_rate(self):
        self.assertEqual(UploadThrottle.scope, "upload")
        self.assertIn("upload", settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"])

    @patch("jobs.views.process_job_task.delay")
    def test_job_create_response_includes_access_token(self, _delay):
        response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("access_token", response.data)
        self.assertTrue(response.data["access_token"])

    @patch("jobs.views.process_job_task.delay")
    def test_job_create_response_only_exposes_allowed_fields(self, _delay):
        response = self.client.post(
            "/api/jobs/",
            {
                "ai_model_id": self.ai_model.id,
                "file": uploaded_image(),
                "parameters_json": '{"private": "metadata"}',
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            set(response.data.keys()),
            {"id", "status", "access_token", "expires_at", "status_url", "failure", "created_at"},
        )

    @patch("jobs.views.process_job_task.delay")
    def test_job_detail_does_not_return_access_token(self, _delay):
        create_response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )
        job_id = create_response.data["id"]
        token = create_response.data["access_token"]

        response = self.client.get(f"/api/jobs/{job_id}/?token={token}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("access_token", response.data)

    @patch("jobs.views.process_job_task.delay")
    def test_failed_job_detail_returns_public_failure_not_internal_error(self, _delay):
        create_response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )
        job = Job.objects.get(id=create_response.data["id"])
        job.status = Job.Status.FAILED
        job.error_message = "GPU service error: GPU service timeout (>1s)"
        job.save(update_fields=["status", "error_message", "updated_at"])

        response = self.client.get(
            f"/api/jobs/{job.id}/?token={create_response.data['access_token']}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("error_message", response.data)
        self.assertEqual(response.data["failure"]["code"], "INFERENCE_UNAVAILABLE")
        self.assertEqual(
            response.data["failure"]["message"],
            "Image enhancement is temporarily unavailable. Please try again later.",
        )
        self.assertNotIn("GPU service", str(response.data))

    @patch("jobs.views.process_job_task.delay", side_effect=RuntimeError("Redis down"))
    def test_upload_dispatch_failure_returns_created_failed_job(self, _delay):
        response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], Job.Status.FAILED)
        self.assertEqual(response.data["failure"]["code"], "INFERENCE_UNAVAILABLE")
        self.assertNotIn("Redis down", str(response.data))

    def test_job_detail_download_url_is_tokenless(self):
        job = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.COMPLETED,
            queue_name="default",
        )

        response = self.client.get(f"/api/jobs/{job.id}/?token={job.access_token}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["download_url"], f"/api/jobs/{job.id}/download/")
        self.assertNotIn("token=", response.data["download_url"])

    @override_settings(
        REST_FRAMEWORK={
            "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
            "DEFAULT_THROTTLE_RATES": {"upload": "10/hour"},
        }
    )
    @patch("jobs.views.process_job_task.delay")
    def test_eleventh_upload_returns_429(self, _delay):
        responses = []

        for index in range(11):
            responses.append(
                self.client.post(
                    "/api/jobs/",
                    {
                        "ai_model_id": self.ai_model.id,
                        "file": uploaded_image(f"upload-{index}.png"),
                    },
                    format="multipart",
                )
            )

        self.assertEqual([response.status_code for response in responses[:10]], [201] * 10)
        self.assertEqual(responses[10].status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    @patch("jobs.views.process_job_task.delay")
    def test_upload_throttle_does_not_apply_to_health_or_detail(self, _delay):
        uploads = []
        for index in range(11):
            uploads.append(
                self.client.post(
                    "/api/jobs/",
                    {
                        "ai_model_id": self.ai_model.id,
                        "file": uploaded_image(f"upload-{index}.png"),
                    },
                    format="multipart",
                )
            )

        first_upload = uploads[0]
        job_id = first_upload.data["id"]
        token = first_upload.data["access_token"]

        health_response = self.client.get("/api/health/")
        detail_response = self.client.get(f"/api/jobs/{job_id}/?token={token}")

        self.assertEqual(first_upload.status_code, status.HTTP_201_CREATED)
        self.assertEqual(uploads[10].status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(health_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)


class NumericEnvironmentSettingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.ai_model = AIModel.objects.create(
            name="Test Enhancer",
            slug="test-enhancer",
            task_type="enhance",
            is_active=True,
            is_public=True,
        )

    def test_int_env_returns_default_for_missing_value(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(int_env("MISSING_NUMERIC_SETTING", 123, min_value=1), 123)

    def test_int_env_casts_string_value_to_int(self):
        with mock.patch.dict(os.environ, {"NUMERIC_SETTING": "456"}):
            self.assertEqual(int_env("NUMERIC_SETTING", 123, min_value=1), 456)

    def test_int_env_rejects_invalid_string_value(self):
        with mock.patch.dict(os.environ, {"NUMERIC_SETTING": "not-a-number"}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "NUMERIC_SETTING must be an integer",
            ):
                int_env("NUMERIC_SETTING", 123, min_value=1)

    def test_int_env_rejects_value_below_minimum(self):
        with mock.patch.dict(os.environ, {"NUMERIC_SETTING": "0"}):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                "NUMERIC_SETTING must be greater than or equal to 1",
            ):
                int_env("NUMERIC_SETTING", 123, min_value=1)

    @override_settings(MAX_FILE_SIZE=1)
    def test_uploaded_file_size_limit_uses_numeric_setting(self):
        response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("File too large", str(response.data))

    @override_settings(GPU_SERVICE_TIMEOUT="12")
    def test_gpu_timeout_string_setting_is_cast_to_int(self):
        client = GPUServiceClient()

        self.assertEqual(client.timeout, 12)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), MAX_OUTPUT_IMAGE_SIZE=1024 * 1024)
class CriticalProcessingFixTests(TestCase):
    def setUp(self):
        self.ai_model = AIModel.objects.create(
            name="Test Enhancer",
            slug="test-enhancer",
            task_type="enhance",
            is_active=True,
            is_public=True,
        )

    def create_job_with_input(self, status_value=Job.Status.QUEUED):
        relative_path = f"uploads/input-{Job.objects.count()}.png"
        absolute_path = os.path.join(settings.MEDIA_ROOT, relative_path)
        os.makedirs(os.path.dirname(absolute_path), exist_ok=True)

        content = image_bytes()
        with open(absolute_path, "wb") as input_file:
            input_file.write(content)

        job = Job.objects.create(
            ai_model=self.ai_model,
            status=status_value,
            queue_name="default",
            input_filename=relative_path,
        )
        JobFile.objects.create(
            job=job,
            file_type=JobFile.FileType.INPUT,
            storage_path=relative_path,
            original_name="input.png",
            stored_name=os.path.basename(relative_path),
            mime_type="image/png",
            size_bytes=len(content),
            is_temporary=True,
            expires_at=job.expires_at,
        )
        return job

    @patch("jobs.services.get_gpu_client")
    def test_cancelled_job_never_becomes_completed(self, get_gpu_client):
        job = self.create_job_with_input(status_value=Job.Status.CANCELLED)

        result = process_job(job.id)

        get_gpu_client.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_gpu_client")
    def test_job_cancelled_during_gpu_processing_never_becomes_completed(self, get_gpu_client):
        job = self.create_job_with_input()

        class CancellingClient:
            def send_image_to_gpu(self, _input_path):
                Job.objects.filter(id=job.id).update(status=Job.Status.CANCELLED)
                return image_bytes()

        get_gpu_client.return_value = CancellingClient()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_positive_int_setting")
    @patch("jobs.services.get_gpu_client")
    def test_job_cancelled_after_gpu_response_does_not_validate_or_save_output(
        self,
        get_gpu_client,
        get_positive_int_setting,
    ):
        job = self.create_job_with_input()
        outputs_dir = os.path.join(settings.MEDIA_ROOT, "outputs")
        output_count_before = 0
        if os.path.exists(outputs_dir):
            output_count_before = sum(len(files) for _root, _dirs, files in os.walk(outputs_dir))

        class CancellingClient:
            def send_image_to_gpu(self, _input_path):
                Job.objects.filter(id=job.id).update(status=Job.Status.CANCELLED)
                return image_bytes()

        get_gpu_client.return_value = CancellingClient()

        result = process_job(job.id)

        get_positive_int_setting.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())
        output_count_after = 0
        if os.path.exists(outputs_dir):
            output_count_after = sum(len(files) for _root, _dirs, files in os.walk(outputs_dir))
        self.assertEqual(output_count_after, output_count_before)
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_image_dimensions")
    @patch("jobs.services.get_gpu_client")
    def test_job_cancelled_after_output_save_deletes_output_and_skips_metrics(
        self,
        get_gpu_client,
        get_image_dimensions,
    ):
        job = self.create_job_with_input()
        get_gpu_client.return_value.send_image_to_gpu.return_value = image_bytes()

        def dimensions_side_effect(_path):
            if get_image_dimensions.call_count == 2:
                Job.objects.filter(id=job.id).update(status=Job.Status.CANCELLED)
            return (10, 10)

        get_image_dimensions.side_effect = dimensions_side_effect

        result = process_job(job.id)

        job.refresh_from_db()
        output_path = os.path.join(
            settings.MEDIA_ROOT,
            f"outputs/{os.path.splitext(os.path.basename(job.input_filename))[0]}_enhanced.png",
        )
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertFalse(os.path.exists(output_path))
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_gpu_client")
    def test_invalid_gpu_output_marks_job_failed(self, get_gpu_client):
        job = self.create_job_with_input()
        get_gpu_client.return_value.send_image_to_gpu.return_value = b"not an image"

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("Invalid GPU output", job.error_message)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())

    @patch("jobs.services.get_gpu_client")
    def test_unsupported_gpu_output_format_marks_job_failed(self, get_gpu_client):
        job = self.create_job_with_input()
        get_gpu_client.return_value.send_image_to_gpu.return_value = image_bytes(format="GIF")

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("Unsupported GPU output format", job.error_message)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())

    @override_settings(MAX_IMAGE_PIXELS=1)
    @patch("jobs.services.get_gpu_client")
    def test_gpu_output_decompression_bomb_marks_job_failed(self, get_gpu_client):
        job = self.create_job_with_input()
        get_gpu_client.return_value.send_image_to_gpu.return_value = image_bytes()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("decompression bomb", job.error_message)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())

    @patch("jobs.services.get_gpu_client")
    def test_gpu_output_metadata_is_stripped_before_save(self, get_gpu_client):
        job = self.create_job_with_input()
        get_gpu_client.return_value.send_image_to_gpu.return_value = image_bytes_with_metadata()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.COMPLETED)
        self.assertIn("processed successfully", result)
        self.assertTrue(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertTrue(JobMetric.objects.filter(job=job).exists())

        output_path = os.path.join(settings.MEDIA_ROOT, job.output_filename)
        with open(output_path, "rb") as output_file:
            saved_bytes = output_file.read()

        self.assertNotIn(b"secret-metadata", saved_bytes)
        with Image.open(io.BytesIO(saved_bytes)) as saved_image:
            self.assertEqual(saved_image.format, "PNG")

    @override_settings(MAX_OUTPUT_IMAGE_SIZE="1")
    @patch("jobs.services.get_gpu_client")
    def test_string_max_output_image_size_is_cast_before_comparison(self, get_gpu_client):
        job = self.create_job_with_input()
        get_gpu_client.return_value.send_image_to_gpu.return_value = image_bytes()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("GPU output too large", job.error_message)
