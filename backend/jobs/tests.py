import hashlib
import io
import os
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch

import numpy as np
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, RequestDataTooBig
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from rest_framework import status
from rest_framework.test import APIClient

from config.celery import app as celery_app
from config.settings.base import int_env

from . import admission as job_admission
from . import image_processor
from .image_processor import ImageProcessingError, ImageProcessor
from .models import AIModel, Job, JobFile, JobMetric
from .services import process_job
from .tasks import (
    cleanup_old_job_metadata_task,
    collect_queue_metrics,
    process_job_task,
)
from .uploads import BoundedUploadHandler
from .views import (
    JobCancelThrottle,
    JobDownloadThrottle,
    JobStatusThrottle,
    UploadThrottle,
    _upload_throttle_redis_client,
)


def image_bytes(format="PNG", size=(10, 10), color=(20, 120, 200)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=format)
    return buffer.getvalue()


def image_bytes_with_metadata():
    buffer = io.BytesIO()
    metadata = PngInfo()
    metadata.add_text("private", "secret-metadata")
    Image.new("RGB", (10, 10), (20, 120, 200)).save(
        buffer, format="PNG", pnginfo=metadata
    )
    return buffer.getvalue()


def uploaded_image(name="upload.png"):
    return SimpleUploadedFile(name, image_bytes(), content_type="image/png")


class FakeAdmissionRedis:
    def __init__(self):
        self.lock = threading.Lock()
        self.scores = {}
        self.queue_depth = 0

    def eval(self, script, number_of_keys, *values):
        if number_of_keys == 2:
            key, queue_name, *args = values
        else:
            key, *args = values
            queue_name = ""
        with self.lock:
            if script == job_admission._ACQUIRE_SCRIPT:
                now = float(args[0])
                sync_count = int(args[1])
                self._remove_expired(now)
                index = 2
                for _ in range(sync_count):
                    self.scores[args[index]] = float(args[index + 1])
                    index += 2
                limit = int(args[index])
                if len(self.scores) >= limit or self.queue_depth >= limit:
                    return 0
                self.scores[args[index + 2]] = float(args[index + 1])
                return 1

            if script == job_admission._BIND_SCRIPT:
                current = self.scores.pop(args[0], None)
                if current is None:
                    return 0
                self.scores[args[1]] = current
                return 1

            if script == job_admission._EXTEND_SCRIPT:
                if args[0] not in self.scores:
                    return 0
                self.scores[args[0]] = float(args[1])
                return 1

            if script == job_admission._ENSURE_JOB_SCRIPT:
                if args[0] in self.scores:
                    self.scores[args[0]] = float(args[2])
                    return 1
                self._remove_expired(float(args[1]))
                if len(self.scores) >= int(args[3]):
                    return 0
                self.scores[args[0]] = float(args[2])
                return 1

            raise AssertionError(
                f"Unexpected Redis script for keys {key}, {queue_name}"
            )

    def _remove_expired(self, timestamp):
        expired = [
            member for member, score in self.scores.items() if score <= timestamp
        ]
        for member in expired:
            self.scores.pop(member, None)

    def zrem(self, _key, *members):
        removed = 0
        for member in members:
            if self.scores.pop(member, None) is not None:
                removed += 1
        return removed

    def zrange(self, _key, start, end, withscores=False):
        entries = sorted(self.scores.items(), key=lambda entry: entry[1])
        selected = entries[start:] if end == -1 else entries[start : end + 1]
        return selected if withscores else [member for member, _score in selected]

    def zremrangebyscore(self, _key, minimum, maximum):
        lower = float("-inf") if minimum == "-inf" else float(minimum)
        upper = float("inf") if maximum == "+inf" else float(maximum)
        members = [
            member for member, score in self.scores.items() if lower <= score <= upper
        ]
        return self.zrem(_key, *members)

    def clear(self):
        with self.lock:
            self.scores.clear()
            self.queue_depth = 0


class FakeUploadThrottleRedis:
    def __init__(self):
        self.lock = threading.Lock()
        self.events = {}

    def eval(self, _script, _number_of_keys, key, now, window, limit, member):
        with self.lock:
            events = [
                event
                for event in self.events.get(key, [])
                if event[0] > float(now) - float(window)
            ]
            if len(events) >= int(limit):
                retry_after = max(
                    1,
                    int(events[0][0] + float(window) - float(now) + 0.999),
                )
                self.events[key] = events
                return [0, retry_after, len(events)]

            events.append((float(now), member))
            self.events[key] = events
            return [1, 0, len(events)]

    def delete(self, key):
        with self.lock:
            self.events.pop(key, None)

    def clear(self):
        with self.lock:
            self.events.clear()


class JobsTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admission_redis = FakeAdmissionRedis()
        cls.admission_patch = mock.patch(
            "jobs.admission.admission_client",
            return_value=cls.admission_redis,
        )
        cls.admission_patch.start()
        cls.upload_throttle_redis = FakeUploadThrottleRedis()
        cls.upload_throttle_patch = mock.patch(
            "jobs.views._upload_throttle_redis_client",
            return_value=cls.upload_throttle_redis,
        )
        cls.upload_throttle_patch.start()
        cls.cache_override = override_settings(
            CACHES={
                "default": {
                    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                    "LOCATION": "jobs-tests",
                }
            }
        )
        cls.cache_override.enable()

    def _pre_setup(self):
        super()._pre_setup()
        self.media_temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_temp_dir.cleanup)
        media_override = override_settings(MEDIA_ROOT=self.media_temp_dir.name)
        media_override.enable()
        self.addCleanup(media_override.disable)

    @classmethod
    def tearDownClass(cls):
        cls.cache_override.disable()
        cls.upload_throttle_patch.stop()
        cls.admission_patch.stop()
        super().tearDownClass()

    def tearDown(self):
        self.admission_redis.clear()
        self.upload_throttle_redis.clear()
        super().tearDown()


class PulseImageProcessorTests(SimpleTestCase):
    def setUp(self):
        self.model_temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.model_temp_dir.cleanup)
        self.model_path = os.path.join(self.model_temp_dir.name, "model.onnx")
        model_contents = b"mock ONNX model fixture"
        with open(self.model_path, "wb") as model_file:
            model_file.write(model_contents)
        self.model_checksum = hashlib.sha256(model_contents).hexdigest()

        self.input_path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
        with open(self.input_path, "wb") as input_file:
            input_file.write(image_bytes(size=(2, 1), color=(255, 128, 0)))

    def tearDown(self):
        if os.path.exists(self.input_path):
            os.remove(self.input_path)

    @patch("jobs.image_processor.ort.InferenceSession")
    @patch("jobs.image_processor.ort.SessionOptions")
    def test_preprocessing_inference_and_cpu_configuration(
        self,
        session_options,
        inference_session,
    ):
        options = mock.Mock()
        session_options.return_value = options
        session = mock.Mock()
        input_node = mock.Mock()
        input_node.name = "input"
        output_node = mock.Mock()
        output_node.name = "output"
        session.get_inputs.return_value = [input_node]
        session.get_outputs.return_value = [output_node]
        session.get_providers.return_value = ["CPUExecutionProvider"]
        session.run.return_value = [np.ones((1, 3, 2, 4), dtype=np.float32)]
        inference_session.return_value = session

        processor = ImageProcessor(
            model_path=self.model_path,
            max_input_resolution=512,
            intra_op_num_threads=1,
            inter_op_num_threads=1,
        )
        with patch("jobs.image_processor.MODEL_SHA256", self.model_checksum):
            output = processor.process_image(self.input_path)
            processor._load_session()

        self.assertEqual(options.intra_op_num_threads, 1)
        self.assertEqual(options.inter_op_num_threads, 1)
        inference_session.assert_called_once_with(
            os.fspath(self.model_path),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        session.run.assert_called_once()
        input_tensor = session.run.call_args.args[1]["input"]
        self.assertEqual(input_tensor.shape, (1, 3, 1, 2))
        np.testing.assert_allclose(
            input_tensor[0, :, 0, :],
            np.array([[1.0, 1.0], [128 / 255, 128 / 255], [0.0, 0.0]]),
        )
        with Image.open(io.BytesIO(output)) as output_image:
            self.assertEqual(output_image.size, (4, 2))
        self.assertEqual(session_options.call_count, 1)

    @patch("jobs.image_processor.ort.InferenceSession")
    @patch("jobs.image_processor.ort.SessionOptions")
    def test_rejects_output_with_dimensions_other_than_exactly_two_x(
        self,
        _session_options,
        inference_session,
    ):
        session = mock.Mock()
        input_node = mock.Mock()
        input_node.name = "input"
        output_node = mock.Mock()
        output_node.name = "output"
        session.get_inputs.return_value = [input_node]
        session.get_outputs.return_value = [output_node]
        session.get_providers.return_value = ["CPUExecutionProvider"]
        session.run.return_value = [np.ones((1, 3, 2, 2), dtype=np.float32)]
        inference_session.return_value = session

        processor = ImageProcessor(model_path=self.model_path)

        with (
            patch("jobs.image_processor.MODEL_SHA256", self.model_checksum),
            self.assertRaisesRegex(ImageProcessingError, "expected \\(1, 3, 2, 4\\)"),
        ):
            processor.process_image(self.input_path)

    def test_rejects_images_exceeding_configured_resolution_before_inference(self):
        processor = ImageProcessor(model_path=self.model_path, max_input_resolution=1)

        with self.assertRaisesRegex(
            ImageProcessingError, "exceed the PULSE processing limit"
        ):
            processor.process_image(self.input_path)

    def test_missing_and_corrupted_model_files_fail_explicitly(self):
        missing_model_path = os.path.join(self.model_temp_dir.name, "missing.onnx")
        processor = ImageProcessor(model_path=missing_model_path)
        with self.assertRaisesRegex(ImageProcessingError, "model file was not found"):
            processor._load_session()

        with tempfile.TemporaryDirectory() as temp_dir:
            corrupted_model = os.path.join(temp_dir, "corrupted.onnx")
            with open(corrupted_model, "wb") as model_file:
                model_file.write(b"not an ONNX model")
            processor = ImageProcessor(model_path=corrupted_model)
            with self.assertRaisesRegex(ImageProcessingError, "checksum mismatch"):
                processor._load_session()

    def test_processor_instance_is_cached_per_process(self):
        with (
            patch("jobs.image_processor._image_processor", None),
            patch("jobs.image_processor._image_processor_pid", None),
            patch("jobs.image_processor.os.getpid", side_effect=[123, 123, 456]),
            patch("jobs.image_processor.ImageProcessor") as processor_factory,
        ):
            processor_factory.side_effect = [object(), object()]
            first = image_processor.get_image_processor()
            self.assertIs(image_processor.get_image_processor(), first)
            self.assertIsNot(image_processor.get_image_processor(), first)
            self.assertEqual(processor_factory.call_count, 2)


class PulseModelRegistrationTests(JobsTestCase):
    def test_registration_promotes_existing_record_without_changing_its_id(self):
        model = AIModel.objects.create(
            name="PULSE Docker Smoke Test",
            slug="pulse-smoke-model",
            task_type="upscale",
            is_active=False,
            is_public=False,
        )
        model_id = model.id

        call_command(
            "register_pulse_model",
            source_slug="pulse-smoke-model",
            stdout=io.StringIO(),
        )
        model.refresh_from_db()

        self.assertEqual(model.id, model_id)
        self.assertEqual(model.slug, "pulse-fast-2x")
        self.assertEqual(model.name, "PULSE Fast 2x")
        self.assertTrue(model.is_active)
        self.assertTrue(model.is_public)

        call_command("register_pulse_model", stdout=io.StringIO())
        self.assertEqual(AIModel.objects.filter(slug="pulse-fast-2x").count(), 1)

    def test_registration_creates_stable_record_and_preserves_other_models(self):
        other_model = AIModel.objects.create(
            name="Other Model",
            slug="other-model",
            task_type="enhance",
        )

        call_command("register_pulse_model", stdout=io.StringIO())

        pulse_model = AIModel.objects.get(slug="pulse-fast-2x")
        self.assertEqual(pulse_model.task_type, "upscale")
        self.assertTrue(pulse_model.is_active)
        self.assertTrue(pulse_model.is_public)
        self.assertTrue(AIModel.objects.filter(id=other_model.id).exists())

    def test_registration_refuses_to_repurpose_an_incompatible_stable_slug(self):
        AIModel.objects.create(
            name="Different Product",
            slug="pulse-fast-2x",
            task_type="classification",
        )

        with self.assertRaises(CommandError):
            call_command("register_pulse_model", stdout=io.StringIO())

        self.assertEqual(
            AIModel.objects.get(slug="pulse-fast-2x").name,
            "Different Product",
        )


class CriticalSecurityFixTests(JobsTestCase):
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

    @patch("jobs.views.process_job_task.apply_async")
    def test_jobs_collection_get_returns_405(self, _dispatch):
        response = self.client.get("/api/jobs/")

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_upload_throttle_scope_matches_configured_rate(self):
        self.assertEqual(UploadThrottle.scope, "upload")
        self.assertIn("upload", settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"])

    def test_upload_throttle_is_atomic_for_concurrent_requests(self):
        ident = f"198.51.100.77-{uuid.uuid4().hex}"
        request = SimpleNamespace(
            user=SimpleNamespace(is_authenticated=False),
            META={"REMOTE_ADDR": ident},
        )
        barrier = threading.Barrier(20)

        def attempt(_):
            throttle = UploadThrottle()
            barrier.wait(timeout=5)
            return throttle.allow_request(request, None)

        key = UploadThrottle._cache_key_for_ident(ident)
        try:
            with ThreadPoolExecutor(max_workers=20) as executor:
                allowed = list(executor.map(attempt, range(20)))

            self.assertEqual(sum(allowed), 10)
            denied = UploadThrottle()
            self.assertFalse(denied.allow_request(request, None))
            self.assertGreaterEqual(denied.wait(), 1)
        finally:
            _upload_throttle_redis_client().delete(key)

    @patch("jobs.views.process_job_task.apply_async")
    def test_job_create_response_includes_access_token(self, _dispatch):
        response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("access_token", response.data)
        self.assertTrue(response.data["access_token"])

    @patch("jobs.views.process_job_task.apply_async")
    def test_job_create_accepts_stable_public_model_slug(self, _dispatch):
        self.ai_model.slug = "pulse-fast-2x"
        self.ai_model.save(update_fields=["slug"])
        response = self.client.post(
            "/api/jobs/",
            {"ai_model_slug": "pulse-fast-2x", "file": uploaded_image()},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            Job.objects.get(id=response.data["id"]).ai_model, self.ai_model
        )

    def test_job_create_rejects_unknown_or_unavailable_model_slug(self):
        private_model = AIModel.objects.create(
            name="Private Model",
            slug="private-model",
            task_type="upscale",
            is_active=True,
            is_public=False,
        )
        inactive_model = AIModel.objects.create(
            name="Inactive Model",
            slug="inactive-model",
            task_type="upscale",
            is_active=False,
            is_public=True,
        )

        for slug in ("unknown-model", private_model.slug, inactive_model.slug):
            with self.subTest(slug=slug):
                response = self.client.post(
                    "/api/jobs/",
                    {"ai_model_slug": slug, "file": uploaded_image()},
                    format="multipart",
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("Invalid or unavailable AI model.", str(response.data))

    def test_job_create_requires_exactly_one_model_selector(self):
        for payload in (
            {"file": uploaded_image()},
            {
                "ai_model_id": self.ai_model.id,
                "ai_model_slug": self.ai_model.slug,
                "file": uploaded_image(),
            },
        ):
            with self.subTest(keys=payload.keys()):
                response = self.client.post("/api/jobs/", payload, format="multipart")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("Provide exactly one", str(response.data))

    @patch("jobs.views.process_job_task.apply_async")
    def test_job_create_response_only_exposes_allowed_fields(self, _dispatch):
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
            {
                "id",
                "status",
                "access_token",
                "expires_at",
                "status_url",
                "failure",
                "created_at",
            },
        )
        self.assertEqual(
            response.data["status_url"], f"/api/jobs/{response.data['id']}/"
        )

    @patch("jobs.views.process_job_task.apply_async")
    def test_job_detail_does_not_return_access_token(self, _dispatch):
        create_response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )
        job_id = create_response.data["id"]
        token = create_response.data["access_token"]

        response = self.client.get(
            f"/api/jobs/{job_id}/",
            HTTP_X_JOB_ACCESS_TOKEN=token,
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("access_token", response.data)

    @patch("jobs.views.process_job_task.apply_async")
    def test_job_detail_rejects_query_string_access_tokens(self, _dispatch):
        create_response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        response = self.client.get(
            f"/api/jobs/{create_response.data['id']}/?token={create_response.data['access_token']}"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invalid_token_and_unknown_job_are_indistinguishable(self):
        job = Job.objects.create(ai_model=self.ai_model, queue_name="processing")
        invalid_token_response = self.client.get(
            f"/api/jobs/{job.id}/",
            HTTP_X_JOB_ACCESS_TOKEN="incorrect-token",
        )
        unknown_job_response = self.client.get(
            f"/api/jobs/{job.id + 1000}/",
            HTTP_X_JOB_ACCESS_TOKEN="incorrect-token",
        )

        self.assertEqual(invalid_token_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(unknown_job_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(invalid_token_response.data, unknown_job_response.data)

    @patch("jobs.views.process_job_task.apply_async")
    def test_job_cancel_accepts_access_token_header(self, _dispatch):
        create_response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        response = self.client.post(
            f"/api/jobs/{create_response.data['id']}/cancel/",
            HTTP_X_JOB_ACCESS_TOKEN=create_response.data["access_token"],
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["job"]["status"], Job.Status.CANCELLED)

    def test_cors_preflight_allows_job_access_token_header(self):
        response = self.client.options(
            "/api/jobs/1/",
            HTTP_ORIGIN="http://localhost:5173",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="x-job-access-token",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(
            "x-job-access-token",
            response["Access-Control-Allow-Headers"].lower(),
        )

    @patch("jobs.views.process_job_task.apply_async")
    def test_failed_job_detail_returns_public_failure_not_internal_error(
        self, _dispatch
    ):
        create_response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )
        job = Job.objects.get(id=create_response.data["id"])
        job.status = Job.Status.FAILED
        job.error_message = "Image processing error: PULSE model file was not found."
        job.save(update_fields=["status", "error_message", "updated_at"])

        response = self.client.get(
            f"/api/jobs/{job.id}/",
            HTTP_X_JOB_ACCESS_TOKEN=create_response.data["access_token"],
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("error_message", response.data)
        self.assertEqual(response.data["failure"]["code"], "INFERENCE_UNAVAILABLE")
        self.assertEqual(
            response.data["failure"]["message"],
            "Image enhancement is temporarily unavailable. Please try again later.",
        )
        self.assertNotIn("No image enhancement model", str(response.data))

    @patch(
        "jobs.views.process_job_task.apply_async",
        side_effect=RuntimeError("Redis down"),
    )
    def test_upload_dispatch_failure_returns_created_failed_job(self, _dispatch):
        response = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], Job.Status.FAILED)
        self.assertEqual(response.data["failure"]["code"], "INFERENCE_UNAVAILABLE")
        self.assertNotIn("Redis down", str(response.data))
        reservation_member = f"job:{response.data['id']}"
        self.assertIn(reservation_member, self.admission_redis.scores)
        process_job_task.apply(args=[response.data["id"]])
        self.assertNotIn(reservation_member, self.admission_redis.scores)

    def test_job_detail_download_url_is_tokenless(self):
        job = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.COMPLETED,
            queue_name="default",
        )

        response = self.client.get(
            f"/api/jobs/{job.id}/",
            HTTP_X_JOB_ACCESS_TOKEN=job.access_token,
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["download_url"], f"/api/jobs/{job.id}/download/")
        self.assertNotIn("token=", response.data["download_url"])

    @override_settings(
        GLOBAL_ACTIVE_JOB_LIMIT=20,
        REST_FRAMEWORK={
            "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
            "DEFAULT_THROTTLE_RATES": {"upload": "10/hour"},
        },
    )
    @override_settings(GLOBAL_ACTIVE_JOB_LIMIT=20)
    @patch("jobs.views.process_job_task.apply_async")
    def test_eleventh_upload_returns_429(self, _dispatch):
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

        self.assertEqual(
            [response.status_code for response in responses[:10]], [201] * 10
        )
        self.assertEqual(responses[10].status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    @patch("jobs.views.process_job_task.apply_async")
    def test_upload_throttle_does_not_apply_to_health_or_detail(self, _dispatch):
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
        detail_response = self.client.get(
            f"/api/jobs/{job_id}/",
            HTTP_X_JOB_ACCESS_TOKEN=token,
        )

        self.assertEqual(first_upload.status_code, status.HTTP_201_CREATED)
        self.assertEqual(uploads[10].status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(health_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

    def test_status_cancel_and_download_endpoints_are_rate_limited(self):
        rates = {
            "job_status": "1/minute",
            "job_cancel": "1/minute",
            "job_download": "1/minute",
        }
        with (
            mock.patch.object(JobStatusThrottle, "THROTTLE_RATES", rates),
            mock.patch.object(JobCancelThrottle, "THROTTLE_RATES", rates),
            mock.patch.object(JobDownloadThrottle, "THROTTLE_RATES", rates),
        ):
            cache.clear()
            queued = Job.objects.create(ai_model=self.ai_model, queue_name="processing")
            status_url = f"/api/jobs/{queued.id}/"
            token = queued.access_token
            self.assertEqual(
                self.client.get(status_url, HTTP_X_JOB_ACCESS_TOKEN=token).status_code,
                status.HTTP_200_OK,
            )
            limited_status = self.client.get(status_url, HTTP_X_JOB_ACCESS_TOKEN=token)
            self.assertEqual(
                limited_status.status_code, status.HTTP_429_TOO_MANY_REQUESTS
            )
            self.assertIn("Retry-After", limited_status)

            cancelled = Job.objects.create(
                ai_model=self.ai_model, queue_name="processing"
            )
            cancel_url = f"/api/jobs/{cancelled.id}/cancel/"
            self.assertEqual(
                self.client.post(
                    cancel_url,
                    HTTP_X_JOB_ACCESS_TOKEN=cancelled.access_token,
                ).status_code,
                status.HTTP_200_OK,
            )
            limited_cancel = self.client.post(
                cancel_url,
                HTTP_X_JOB_ACCESS_TOKEN=cancelled.access_token,
            )
            self.assertEqual(
                limited_cancel.status_code, status.HTTP_429_TOO_MANY_REQUESTS
            )

            completed = Job.objects.create(
                ai_model=self.ai_model,
                status=Job.Status.COMPLETED,
                queue_name="processing",
            )
            download_url = f"/api/jobs/{completed.id}/download/"
            self.assertEqual(
                self.client.get(
                    download_url,
                    HTTP_X_JOB_ACCESS_TOKEN=completed.access_token,
                ).status_code,
                status.HTTP_404_NOT_FOUND,
            )
            limited_download = self.client.get(
                download_url,
                HTTP_X_JOB_ACCESS_TOKEN=completed.access_token,
            )
            self.assertEqual(
                limited_download.status_code, status.HTTP_429_TOO_MANY_REQUESTS
            )


class GlobalAdmissionControlTests(JobsTestCase):
    def setUp(self):
        self.client = APIClient()
        self.ai_model = AIModel.objects.create(
            name="Admission Test Model",
            slug="admission-test-model",
            task_type="upscale",
            is_active=True,
            is_public=True,
        )

    @override_settings(GLOBAL_ACTIVE_JOB_LIMIT=3)
    def test_simultaneous_reservations_are_atomic_at_global_capacity(self):
        with (
            mock.patch("jobs.admission._job_reservations", return_value=[]),
            ThreadPoolExecutor(max_workers=16) as executor,
        ):
            reservations = list(
                executor.map(
                    lambda _index: job_admission.reserve_upload_capacity(), range(32)
                )
            )

        self.assertEqual(
            sum(reservation is not None for reservation in reservations), 3
        )
        self.assertEqual(len(self.admission_redis.scores), 3)

    @override_settings(GLOBAL_ACTIVE_JOB_LIMIT=1)
    def test_existing_processing_queue_backlog_also_rejects_admission(self):
        self.admission_redis.queue_depth = 1
        with mock.patch("jobs.admission._job_reservations", return_value=[]):
            reservation = job_admission.reserve_upload_capacity()

        self.assertIsNone(reservation)
        self.assertEqual(self.admission_redis.scores, {})

    @override_settings(GLOBAL_ACTIVE_JOB_LIMIT=1)
    @patch("jobs.views.process_job_task.apply_async")
    def test_different_client_ips_share_global_capacity_and_rejection_writes_nothing(
        self,
        _dispatch,
    ):
        first = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image("first.png")},
            format="multipart",
            REMOTE_ADDR="198.51.100.10",
            HTTP_X_FORWARDED_FOR="203.0.113.200",
        )
        rejected = self.client.post(
            "/api/jobs/",
            {"ai_model_id": self.ai_model.id, "file": uploaded_image("second.png")},
            format="multipart",
            REMOTE_ADDR="198.51.100.11",
            HTTP_X_FORWARDED_FOR="203.0.113.201",
        )

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(rejected.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(
            rejected["Retry-After"], str(settings.ADMISSION_RETRY_AFTER_SECONDS)
        )
        self.assertEqual(Job.objects.count(), 1)
        self.assertEqual(JobFile.objects.count(), 1)

    @override_settings(GLOBAL_ACTIVE_JOB_LIMIT=1)
    def test_invalid_and_oversized_uploads_release_capacity_without_job_records(self):
        malformed = self.client.post(
            "/api/jobs/",
            {
                "ai_model_id": self.ai_model.id,
                "file": SimpleUploadedFile(
                    "spoofed.png",
                    b"not an image",
                    content_type="image/png",
                ),
            },
            format="multipart",
        )
        self.assertEqual(malformed.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Job.objects.count(), 0)
        self.assertEqual(self.admission_redis.scores, {})

        mismatched_type = self.client.post(
            "/api/jobs/",
            {
                "ai_model_id": self.ai_model.id,
                "file": SimpleUploadedFile(
                    "spoofed.jpg",
                    image_bytes(format="PNG"),
                    content_type="image/jpeg",
                ),
            },
            format="multipart",
        )
        self.assertEqual(mismatched_type.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Job.objects.count(), 0)
        self.assertEqual(self.admission_redis.scores, {})

        with override_settings(MAX_REQUEST_BODY_BYTES=100):
            oversized = self.client.post(
                "/api/jobs/",
                {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
                format="multipart",
                CONTENT_LENGTH="101",
            )
        self.assertEqual(
            oversized.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
        )
        self.assertEqual(Job.objects.count(), 0)
        self.assertEqual(self.admission_redis.scores, {})

    @override_settings(MAX_REQUEST_BODY_BYTES=4)
    def test_upload_handler_rejects_chunked_request_bodies_over_the_limit(self):
        handler = BoundedUploadHandler()
        self.assertEqual(handler.receive_data_chunk(b"1234", 0), b"1234")
        with self.assertRaises(RequestDataTooBig):
            handler.receive_data_chunk(b"5", 4)

    def test_database_active_jobs_reconcile_missing_redis_reservations(self):
        job = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.QUEUED,
            expires_at=timezone.now() + timedelta(minutes=2),
        )

        with override_settings(GLOBAL_ACTIVE_JOB_LIMIT=1):
            reservation = job_admission.reserve_upload_capacity()

        self.assertIsNone(reservation)
        self.assertIn(f"job:{job.id}", self.admission_redis.scores)

    def test_stale_processing_jobs_are_failed_and_reservations_released(self):
        started_at = timezone.now() - timedelta(
            seconds=settings.CELERY_TASK_TIME_LIMIT
            + settings.JOB_STALE_PROCESSING_GRACE_SECONDS
            + 1
        )
        job = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.PROCESSING,
            started_at=started_at,
            queue_name="processing",
        )
        self.admission_redis.scores[f"job:{job.id}"] = timezone.now().timestamp() + 3600

        result = job_admission.reconcile_job_reservations()

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertEqual(result["recovered_jobs"], 1)
        self.assertNotIn(f"job:{job.id}", self.admission_redis.scores)


class NumericEnvironmentSettingTests(JobsTestCase):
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

    @override_settings(PULSE_MAX_INPUT_RESOLUTION=9)
    def test_upload_rejects_images_above_the_pulse_dimension_limit(self):
        response = self.client.post(
            "/api/jobs/",
            {
                "ai_model_id": self.ai_model.id,
                "file": SimpleUploadedFile(
                    "large.png",
                    image_bytes(size=(10, 1)),
                    content_type="image/png",
                ),
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("exceed the PULSE processing limit", str(response.data))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), MAX_OUTPUT_IMAGE_SIZE=1024 * 1024)
class CriticalProcessingFixTests(JobsTestCase):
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

    @patch("jobs.services.get_image_processor")
    def test_job_fails_explicitly_when_model_file_is_missing(self, get_image_processor):
        job = self.create_job_with_input()
        missing_model_path = os.path.join(settings.MEDIA_ROOT, "missing.onnx")
        get_image_processor.return_value = ImageProcessor(model_path=missing_model_path)

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIsNone(job.output_filename)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())
        self.assertIn("PULSE model file was not found", job.error_message)
        self.assertIn("failed", result)

    @patch("jobs.services.get_image_processor")
    def test_cancelled_job_never_becomes_completed(self, get_image_processor):
        job = self.create_job_with_input(status_value=Job.Status.CANCELLED)

        result = process_job(job.id)

        get_image_processor.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_image_processor")
    def test_job_cancelled_during_image_processing_never_becomes_completed(
        self, get_image_processor
    ):
        job = self.create_job_with_input()

        class CancellingClient:
            def process_image(self, _input_path):
                Job.objects.filter(id=job.id).update(status=Job.Status.CANCELLED)
                return image_bytes()

        get_image_processor.return_value = CancellingClient()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_positive_int_setting")
    @patch("jobs.services.get_image_processor")
    def test_job_cancelled_after_processor_response_does_not_validate_or_save_output(
        self,
        get_image_processor,
        get_positive_int_setting,
    ):
        job = self.create_job_with_input()
        outputs_dir = os.path.join(settings.MEDIA_ROOT, "outputs")
        output_count_before = 0
        if os.path.exists(outputs_dir):
            output_count_before = sum(
                len(files) for _root, _dirs, files in os.walk(outputs_dir)
            )

        class CancellingClient:
            def process_image(self, _input_path):
                Job.objects.filter(id=job.id).update(status=Job.Status.CANCELLED)
                return image_bytes()

        get_image_processor.return_value = CancellingClient()

        result = process_job(job.id)

        get_positive_int_setting.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNone(job.output_filename)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())
        output_count_after = 0
        if os.path.exists(outputs_dir):
            output_count_after = sum(
                len(files) for _root, _dirs, files in os.walk(outputs_dir)
            )
        self.assertEqual(output_count_after, output_count_before)
        self.assertIn("cancelled", result)

    @patch("jobs.services.get_image_dimensions")
    @patch("jobs.services.get_image_processor")
    def test_job_cancelled_after_output_save_deletes_output_and_skips_metrics(
        self,
        get_image_processor,
        get_image_dimensions,
    ):
        job = self.create_job_with_input()
        get_image_processor.return_value.process_image.return_value = image_bytes()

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

    @patch("jobs.services.get_image_processor")
    def test_invalid_image_output_marks_job_failed(self, get_image_processor):
        job = self.create_job_with_input()
        get_image_processor.return_value.process_image.return_value = b"not an image"

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("Invalid image output", job.error_message)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())

    @patch("jobs.services.get_image_processor")
    def test_unsupported_image_output_format_marks_job_failed(
        self, get_image_processor
    ):
        job = self.create_job_with_input()
        get_image_processor.return_value.process_image.return_value = image_bytes(
            format="GIF"
        )

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("Unsupported image output format", job.error_message)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())

    @override_settings(MAX_IMAGE_PIXELS=1)
    @patch("jobs.services.get_image_processor")
    def test_image_output_decompression_bomb_marks_job_failed(
        self, get_image_processor
    ):
        job = self.create_job_with_input()
        get_image_processor.return_value.process_image.return_value = image_bytes()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("decompression bomb", job.error_message)
        self.assertFalse(job.files.filter(file_type=JobFile.FileType.OUTPUT).exists())
        self.assertFalse(JobMetric.objects.filter(job=job).exists())

    @patch("jobs.services.get_image_processor")
    def test_image_output_metadata_is_stripped_before_save(self, get_image_processor):
        job = self.create_job_with_input()
        get_image_processor.return_value.process_image.return_value = (
            image_bytes_with_metadata()
        )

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
    @patch("jobs.services.get_image_processor")
    def test_string_max_output_image_size_is_cast_before_comparison(
        self, get_image_processor
    ):
        job = self.create_job_with_input()
        get_image_processor.return_value.process_image.return_value = image_bytes()

        result = process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("failed", result)
        self.assertIn("Image output too large", job.error_message)


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(),
    MAX_OUTPUT_IMAGE_SIZE=1024 * 1024,
    PULSE_MAX_INPUT_RESOLUTION=512,
)
class PulseUploadTaskDownloadTests(JobsTestCase):
    def setUp(self):
        self.client = APIClient()
        self.ai_model = AIModel.objects.create(
            name="PULSE Fast 2x",
            slug="pulse-fast-2x",
            task_type="upscale",
            is_active=True,
            is_public=True,
        )

    @patch("jobs.services.get_image_processor")
    def test_upload_celery_task_and_token_protected_download(self, get_image_processor):
        get_image_processor.return_value.process_image.return_value = image_bytes(
            size=(20, 20)
        )

        with (
            patch("jobs.views.ensure_broker_reachable"),
            patch("jobs.views.process_job_task.apply_async") as dispatch,
        ):
            upload_response = self.client.post(
                "/api/jobs/",
                {"ai_model_id": self.ai_model.id, "file": uploaded_image()},
                format="multipart",
            )

        self.assertEqual(upload_response.status_code, status.HTTP_201_CREATED)
        job_id = dispatch.call_args.kwargs["args"][0]
        token = upload_response.data["access_token"]

        task_result = process_job_task.apply(args=[job_id])
        self.assertIn("processed successfully", task_result.result)
        self.assertNotIn(f"job:{job_id}", self.admission_redis.scores)

        job = Job.objects.get(id=job_id)
        self.assertEqual(job.status, Job.Status.COMPLETED)
        get_image_processor.return_value.process_image.assert_called_once()

        status_response = self.client.get(
            f"/api/jobs/{job_id}/",
            HTTP_X_JOB_ACCESS_TOKEN=token,
        )
        self.assertEqual(status_response.status_code, status.HTTP_200_OK)

        unauthorized_download_response = self.client.get(
            f"/api/jobs/{job_id}/download/",
            HTTP_X_JOB_ACCESS_TOKEN="incorrect-token",
        )
        self.assertEqual(
            unauthorized_download_response.status_code, status.HTTP_404_NOT_FOUND
        )

        download_response = self.client.get(
            f"/api/jobs/{job_id}/download/",
            HTTP_X_JOB_ACCESS_TOKEN=token,
        )
        self.assertEqual(download_response.status_code, status.HTTP_200_OK)
        downloaded_image = b"".join(download_response.streaming_content)
        with Image.open(io.BytesIO(downloaded_image)) as output_image:
            self.assertEqual(output_image.size, (20, 20))


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(),
    JOB_QUEUE_TIMEOUT_SECONDS=180,
    JOB_EXPIRATION_MINUTES=10,
    CELERY_TASK_TIME_LIMIT=1800,
    MAX_OUTPUT_IMAGE_SIZE=1024 * 1024,
)
class JobLifecycleTests(JobsTestCase):
    def setUp(self):
        self.client = APIClient()
        self.ai_model = AIModel.objects.create(
            name="Lifecycle Test Model",
            slug="lifecycle-test-model",
            task_type="upscale",
            is_active=True,
            is_public=True,
        )

    def create_job(self, status_value=Job.Status.QUEUED, expires_at=None):
        stored_name = f"input-{Job.objects.count()}.png"
        relative_path = f"uploads/{stored_name}"
        absolute_path = os.path.join(settings.MEDIA_ROOT, relative_path)
        os.makedirs(os.path.dirname(absolute_path), exist_ok=True)
        content = image_bytes()
        with open(absolute_path, "wb") as input_file:
            input_file.write(content)

        job = Job.objects.create(
            ai_model=self.ai_model,
            status=status_value,
            queue_name="processing",
            input_filename=relative_path,
            expires_at=expires_at or timezone.now() + timedelta(seconds=180),
        )
        JobFile.objects.create(
            job=job,
            file_type=JobFile.FileType.INPUT,
            storage_path=relative_path,
            original_name=stored_name,
            stored_name=stored_name,
            mime_type="image/png",
            size_bytes=len(content),
            is_temporary=True,
            expires_at=job.expires_at,
        )
        return job, absolute_path

    def add_output_file(self, job):
        relative_path = f"outputs/output-{job.id}.png"
        absolute_path = os.path.join(settings.MEDIA_ROOT, relative_path)
        os.makedirs(os.path.dirname(absolute_path), exist_ok=True)
        content = image_bytes()
        with open(absolute_path, "wb") as output_file:
            output_file.write(content)

        job.output_filename = relative_path
        job.save(update_fields=["output_filename"])
        JobFile.objects.create(
            job=job,
            file_type=JobFile.FileType.OUTPUT,
            storage_path=relative_path,
            original_name=os.path.basename(relative_path),
            stored_name=os.path.basename(relative_path),
            mime_type="image/png",
            size_bytes=len(content),
            is_temporary=True,
            expires_at=job.expires_at,
        )
        return absolute_path

    def test_processing_task_uses_late_ack_and_worker_loss_rejection(self):
        self.assertTrue(process_job_task.acks_late)
        self.assertTrue(process_job_task.reject_on_worker_lost)

    @patch("jobs.tasks.process_job")
    def test_redelivered_task_does_not_run_an_already_processing_job(self, process):
        job, _input_path = self.create_job(status_value=Job.Status.PROCESSING)
        job.started_at = timezone.now()
        job.save(update_fields=["started_at"])

        process_job_task.apply(args=[job.id])

        process.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.PROCESSING)

    @patch("jobs.services.get_image_processor")
    def test_duplicate_delivery_cannot_process_a_completed_job_twice(
        self, get_processor
    ):
        job, _input_path = self.create_job()
        get_processor.return_value.process_image.return_value = image_bytes()

        first_result = process_job_task.apply(args=[job.id])
        second_result = process_job_task.apply(args=[job.id])

        self.assertIn("processed successfully", first_result.result)
        self.assertIn("not in a queued state", second_result.result)
        get_processor.assert_called_once()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.COMPLETED)

    @patch("jobs.views.ensure_broker_reachable")
    @patch("jobs.views.process_job_task.apply_async")
    def test_upload_dispatches_with_three_minute_queue_expiration(
        self,
        dispatch,
        _ensure_broker_reachable,
    ):
        response = self.client.post(
            "/api/jobs/",
            {
                "ai_model_slug": self.ai_model.slug,
                "file": uploaded_image(),
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            dispatch.call_args.kwargs["expires"],
            settings.JOB_QUEUE_TIMEOUT_SECONDS,
        )
        job = Job.objects.get(id=response.data["id"])
        self.assertEqual(job.queue_name, "processing")
        self.assertLessEqual(
            job.expires_at,
            job.created_at + timedelta(seconds=settings.JOB_QUEUE_TIMEOUT_SECONDS),
        )

    @patch("jobs.services.get_image_processor")
    def test_job_starts_when_queue_wait_is_under_three_minutes(self, get_processor):
        job, _input_path = self.create_job()
        get_processor.return_value.process_image.return_value = image_bytes()

        process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.COMPLETED)
        self.assertLessEqual(job.started_at, job.expires_at)

    @patch("jobs.services.get_image_processor")
    def test_queued_job_past_three_minute_deadline_expires_without_inference(
        self,
        get_processor,
    ):
        job, input_path = self.create_job(
            expires_at=timezone.now() - timedelta(seconds=1)
        )

        process_job_task.apply(args=[job.id])

        get_processor.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.EXPIRED)
        self.assertTrue(os.path.exists(input_path))
        self.assertIsNotNone(job.finished_at)

    @patch("jobs.services.get_image_processor")
    def test_processing_can_finish_after_original_queue_deadline(self, get_processor):
        job, _input_path = self.create_job(
            expires_at=timezone.now() + timedelta(seconds=180)
        )

        def finish_after_queue_deadline(_input_path):
            Job.objects.filter(id=job.id).update(
                expires_at=timezone.now() - timedelta(seconds=1)
            )
            return image_bytes()

        get_processor.return_value.process_image.side_effect = (
            finish_after_queue_deadline
        )

        process_job(job.id)

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.COMPLETED)
        self.assertGreater(job.completed_at, job.started_at)
        self.assertGreater(job.expires_at, job.completed_at)

    @patch("jobs.services.get_image_processor")
    def test_successful_completion_starts_full_ten_minute_retention(
        self, get_processor
    ):
        job, _input_path = self.create_job()
        get_processor.return_value.process_image.return_value = image_bytes()

        process_job(job.id)

        job.refresh_from_db()
        output_file = job.files.get(file_type=JobFile.FileType.OUTPUT)
        expected_expiry = job.completed_at + timedelta(minutes=10)
        self.assertEqual(job.expires_at, expected_expiry)
        self.assertEqual(output_file.expires_at, expected_expiry)
        self.assertEqual(job.finished_at, job.completed_at)

    def test_cleanup_processes_existing_expired_jobs_idempotently(self):
        job, input_path = self.create_job(status_value=Job.Status.EXPIRED)
        output_path = self.add_output_file(job)

        call_command("cleanup_expired_files", stdout=io.StringIO())
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.EXPIRED)
        self.assertFalse(os.path.exists(input_path))
        self.assertFalse(os.path.exists(output_path))
        self.assertFalse(job.input_filename)
        self.assertFalse(job.output_filename)
        self.assertTrue(all(file.is_deleted for file in job.files.all()))

        call_command("cleanup_expired_files", stdout=io.StringIO())
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.EXPIRED)
        self.assertTrue(all(file.is_deleted for file in job.files.all()))

    def test_cleanup_removes_failed_and_cancelled_files_without_changing_status(self):
        failed, failed_input = self.create_job(status_value=Job.Status.FAILED)
        failed_output = self.add_output_file(failed)
        failed.finished_at = timezone.now()
        failed.save(update_fields=["finished_at"])

        cancelled, cancelled_input = self.create_job(status_value=Job.Status.CANCELLED)
        cancelled_output = self.add_output_file(cancelled)
        cancelled.finished_at = timezone.now()
        cancelled.save(update_fields=["finished_at"])

        call_command("cleanup_expired_files", stdout=io.StringIO())

        failed.refresh_from_db()
        cancelled.refresh_from_db()
        self.assertEqual(failed.status, Job.Status.FAILED)
        self.assertEqual(cancelled.status, Job.Status.CANCELLED)
        self.assertFalse(os.path.exists(failed_input))
        self.assertFalse(os.path.exists(failed_output))
        self.assertFalse(os.path.exists(cancelled_input))
        self.assertFalse(os.path.exists(cancelled_output))

    @patch("jobs.services.get_image_processor")
    def test_cleanup_does_not_remove_input_during_active_inference_cancellation(
        self,
        get_processor,
    ):
        job, input_path = self.create_job()
        cleanup_output = io.StringIO()

        def cancel_and_run_cleanup(_input_path):
            cancelled_at = timezone.now()
            reservation_deadline = self.admission_redis.scores[f"job:{job.id}"]
            self.assertGreater(
                reservation_deadline,
                cancelled_at.timestamp()
                + settings.CELERY_TASK_TIME_LIMIT
                + settings.JOB_STALE_PROCESSING_GRACE_SECONDS,
            )
            Job.objects.filter(id=job.id).update(
                status=Job.Status.CANCELLED,
                completed_at=cancelled_at,
                expires_at=cancelled_at,
            )
            call_command("cleanup_expired_files", stdout=cleanup_output)
            self.assertTrue(os.path.exists(input_path))
            self.assertIn(f"job:{job.id}", self.admission_redis.scores)
            return image_bytes()

        get_processor.return_value.process_image.side_effect = cancel_and_run_cleanup

        process_job_task.apply(args=[job.id])

        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CANCELLED)
        self.assertIsNotNone(job.finished_at)
        self.assertTrue(os.path.exists(input_path))
        self.assertNotIn(f"job:{job.id}", self.admission_redis.scores)
        call_command("cleanup_expired_files", stdout=io.StringIO())
        self.assertFalse(os.path.exists(input_path))

    def test_download_is_available_before_and_gone_after_expiration(self):
        job, _input_path = self.create_job(status_value=Job.Status.COMPLETED)
        job.completed_at = timezone.now()
        job.expires_at = job.completed_at + timedelta(minutes=10)
        output_path = self.add_output_file(job)
        job.save(update_fields=["completed_at", "expires_at"])
        output_file = job.files.get(file_type=JobFile.FileType.OUTPUT)
        output_file.expires_at = job.expires_at
        output_file.save(update_fields=["expires_at"])
        token = job.access_token

        response = self.client.get(
            f"/api/jobs/{job.id}/download/",
            HTTP_X_JOB_ACCESS_TOKEN=token,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(b"".join(response.streaming_content))

        Job.objects.filter(id=job.id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        response = self.client.get(
            f"/api/jobs/{job.id}/download/",
            HTTP_X_JOB_ACCESS_TOKEN=token,
        )
        self.assertEqual(response.status_code, status.HTTP_410_GONE)
        self.assertTrue(os.path.exists(output_path))

    def test_expiration_does_not_overwrite_processing_or_cancelled_state(self):
        processing, input_path = self.create_job(
            status_value=Job.Status.PROCESSING,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        processing.started_at = timezone.now() - timedelta(minutes=4)
        processing.save(update_fields=["started_at"])

        cancelled, _cancelled_input = self.create_job(
            status_value=Job.Status.CANCELLED,
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        cancelled.finished_at = timezone.now()
        cancelled.save(update_fields=["finished_at"])

        from .tasks import check_job_expiry

        check_job_expiry()
        call_command("cleanup_expired_files", stdout=io.StringIO())

        processing.refresh_from_db()
        cancelled.refresh_from_db()
        self.assertEqual(processing.status, Job.Status.PROCESSING)
        self.assertTrue(os.path.exists(input_path))
        self.assertEqual(cancelled.status, Job.Status.CANCELLED)


class MetadataRetentionTests(JobsTestCase):
    def setUp(self):
        self.ai_model = AIModel.objects.create(
            name="Retention Test Model",
            slug="retention-test-model",
            task_type="upscale",
        )

    @override_settings(JOB_METADATA_RETENTION_DAYS=30)
    def test_retention_deletes_only_old_terminal_jobs_without_file_references(self):
        old_finished_at = timezone.now() - timedelta(days=31)
        obsolete = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.COMPLETED,
            queue_name="processing",
        )
        Job.objects.filter(id=obsolete.id).update(
            finished_at=old_finished_at,
            completed_at=old_finished_at,
            expires_at=old_finished_at,
            input_filename=None,
            output_filename=None,
        )
        metric = JobMetric.objects.create(job=obsolete, model_slug=self.ai_model.slug)

        retained_file = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.EXPIRED,
            queue_name="processing",
            input_filename="uploads/retained.png",
        )
        Job.objects.filter(id=retained_file.id).update(
            finished_at=old_finished_at,
            expires_at=old_finished_at,
        )
        JobFile.objects.create(
            job=retained_file,
            file_type=JobFile.FileType.INPUT,
            storage_path="uploads/retained.png",
        )

        active = Job.objects.create(
            ai_model=self.ai_model,
            status=Job.Status.PROCESSING,
            queue_name="processing",
            expires_at=old_finished_at,
        )
        Job.objects.filter(id=active.id).update(started_at=old_finished_at)

        call_command("cleanup_old_job_metadata", stdout=io.StringIO())

        self.assertFalse(Job.objects.filter(id=obsolete.id).exists())
        self.assertFalse(JobMetric.objects.filter(id=metric.id).exists())
        self.assertTrue(Job.objects.filter(id=retained_file.id).exists())
        self.assertTrue(Job.objects.filter(id=active.id).exists())

    def test_metadata_cleanup_task_is_routed_to_cleanup_and_ignores_results(self):
        self.assertEqual(cleanup_old_job_metadata_task.queue, "cleanup")
        self.assertTrue(cleanup_old_job_metadata_task.ignore_result)
        self.assertEqual(
            celery_app.conf.task_routes["jobs.tasks.cleanup_old_job_metadata_task"],
            {"queue": "cleanup"},
        )
        scheduled = celery_app.conf.beat_schedule["cleanup-old-job-metadata-daily"]
        self.assertEqual(
            scheduled["task"],
            "jobs.tasks.cleanup_old_job_metadata_task",
        )


class QueueMetricsTaskTests(JobsTestCase):
    def setUp(self):
        self.ai_model = AIModel.objects.create(
            name="Metrics Test Model",
            slug="metrics-test-model",
            task_type="upscale",
        )

    def create_job(self, status_value, **timestamps):
        job = Job.objects.create(
            ai_model=self.ai_model,
            status=status_value,
            queue_name="processing",
        )
        if timestamps:
            Job.objects.filter(id=job.id).update(**timestamps)
        return job

    def test_metrics_task_is_routed_to_cleanup_and_scheduled_every_minute(self):
        self.assertEqual(collect_queue_metrics.queue, "cleanup")
        self.assertEqual(
            celery_app.conf.task_routes["jobs.tasks.collect_queue_metrics"],
            {"queue": "cleanup"},
        )
        schedule = celery_app.conf.beat_schedule["collect-queue-metrics-every-minute"]
        self.assertEqual(schedule["task"], "jobs.tasks.collect_queue_metrics")
        self.assertEqual(schedule["schedule"], 60.0)
        self.assertTrue(collect_queue_metrics.ignore_result)
        self.assertEqual(
            celery_app.conf.task_routes["jobs.tasks.process_job_task"],
            {"queue": "processing"},
        )
        self.assertEqual(
            celery_app.conf.task_routes["jobs.tasks.cleanup_expired_jobs_task"],
            {"queue": "cleanup"},
        )
        self.assertEqual(
            celery_app.conf.task_routes["jobs.tasks.cleanup_old_job_metadata_task"],
            {"queue": "cleanup"},
        )
        self.assertEqual(
            celery_app.conf.task_routes["jobs.tasks.check_job_expiry"],
            {"queue": "cleanup"},
        )
        self.assertNotIn(
            "default",
            {route["queue"] for route in celery_app.conf.task_routes.values()},
        )
        for entry in celery_app.conf.beat_schedule.values():
            self.assertEqual(
                celery_app.conf.task_routes[entry["task"]]["queue"],
                "cleanup",
            )

    def test_metrics_report_current_depth_and_recent_job_aggregates(self):
        now = timezone.now()
        self.create_job(Job.Status.QUEUED)
        self.create_job(Job.Status.PROCESSING)
        self.create_job(
            Job.Status.COMPLETED,
            created_at=now - timedelta(seconds=60),
            started_at=now - timedelta(seconds=30),
            completed_at=now - timedelta(seconds=5),
            finished_at=now - timedelta(seconds=5),
            processing_time_ms=1000,
        )
        self.create_job(
            Job.Status.COMPLETED,
            created_at=now - timedelta(seconds=120),
            started_at=now - timedelta(seconds=60),
            completed_at=now - timedelta(seconds=2),
            finished_at=now - timedelta(seconds=2),
            processing_time_ms=3000,
        )
        for status_value in (
            Job.Status.FAILED,
            Job.Status.CANCELLED,
            Job.Status.EXPIRED,
        ):
            self.create_job(
                status_value,
                finished_at=now - timedelta(seconds=1),
            )

        with (
            mock.patch("jobs.tasks._default_queue_depth", return_value=0),
            self.assertNumQueries(1),
        ):
            snapshot = collect_queue_metrics.run()

        self.assertEqual(snapshot["unexpected_default_queue_depth"], 0)
        self.assertEqual(
            snapshot["current"],
            {
                "queued_jobs": 1,
                "processing_jobs": 1,
            },
        )
        recent = snapshot["last_60_minutes"]
        self.assertEqual(recent["average_queue_wait_seconds"], 45.0)
        self.assertEqual(recent["maximum_queue_wait_seconds"], 60.0)
        self.assertEqual(recent["average_processing_time_ms"], 2000.0)
        self.assertEqual(recent["completed_jobs"], 2)
        self.assertEqual(recent["failed_jobs"], 1)
        self.assertEqual(recent["cancelled_jobs"], 1)
        self.assertEqual(recent["expired_jobs"], 1)

    def test_empty_dataset_returns_zero_counts_and_null_averages(self):
        with mock.patch("jobs.tasks._default_queue_depth", return_value=0):
            snapshot = collect_queue_metrics.run()

        self.assertEqual(snapshot["unexpected_default_queue_depth"], 0)
        self.assertEqual(
            snapshot["current"],
            {
                "queued_jobs": 0,
                "processing_jobs": 0,
            },
        )
        self.assertEqual(
            snapshot["last_60_minutes"],
            {
                "average_processing_time_ms": None,
                "completed_jobs": 0,
                "failed_jobs": 0,
                "cancelled_jobs": 0,
                "expired_jobs": 0,
                "average_queue_wait_seconds": None,
                "maximum_queue_wait_seconds": None,
            },
        )

    def test_historical_window_includes_boundary_and_excludes_older_jobs(self):
        now = timezone.now()
        boundary = now - timedelta(minutes=60)
        self.create_job(
            Job.Status.COMPLETED,
            created_at=boundary - timedelta(seconds=10),
            started_at=boundary,
            completed_at=boundary,
            finished_at=boundary,
            processing_time_ms=500,
        )
        self.create_job(
            Job.Status.COMPLETED,
            started_at=boundary - timedelta(microseconds=1),
            completed_at=boundary - timedelta(microseconds=1),
            finished_at=boundary - timedelta(microseconds=1),
            processing_time_ms=9000,
        )

        with (
            mock.patch("jobs.tasks.timezone.now", return_value=now),
            mock.patch("jobs.tasks._default_queue_depth", return_value=0),
        ):
            snapshot = collect_queue_metrics.run()

        self.assertEqual(snapshot["window_start"], boundary.isoformat())
        recent = snapshot["last_60_minutes"]
        self.assertEqual(recent["average_queue_wait_seconds"], 10.0)
        self.assertEqual(recent["maximum_queue_wait_seconds"], 10.0)
        self.assertEqual(recent["average_processing_time_ms"], 500.0)
        self.assertEqual(recent["completed_jobs"], 1)

    def test_repeated_collection_does_not_create_metric_snapshots(self):
        before = JobMetric.objects.count()

        with mock.patch("jobs.tasks._default_queue_depth", return_value=0):
            first = collect_queue_metrics.run()
            second = collect_queue_metrics.run()

        self.assertEqual(JobMetric.objects.count(), before)
        self.assertEqual(first["current"], second["current"])
        self.assertEqual(first["last_60_minutes"], second["last_60_minutes"])

    @patch("jobs.tasks._default_queue_depth", return_value=2)
    def test_unrouted_default_queue_tasks_are_reported(self, _queue_depth):
        with self.assertLogs("jobs.tasks", level="WARNING") as logs:
            snapshot = collect_queue_metrics.run()

        self.assertEqual(snapshot["unexpected_default_queue_depth"], 2)
        self.assertIn("unconsumed task(s)", logs.output[0])
