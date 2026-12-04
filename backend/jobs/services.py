"""
Job processing service for handling image enhancement.
"""

import hashlib
import io
import logging
import os
import time
import warnings
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from .image_processor import ImageProcessingError, get_image_processor
from .models import Job, JobFile, JobMetric
from .validators import calculate_sha256, get_image_dimensions

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_OUTPUT_FORMATS = {
    "JPEG": {
        "extension": ".jpg",
        "mime_type": "image/jpeg",
        "save_format": "JPEG",
    },
    "PNG": {
        "extension": ".png",
        "mime_type": "image/png",
        "save_format": "PNG",
    },
}


def get_positive_int_setting(name, default):
    value = getattr(settings, name, default)
    try:
        value = int(value)
    except (TypeError, ValueError) as exc:
        raise ImageProcessingError(f"{name} must be an integer; got {value!r}") from exc

    if value < 1:
        raise ImageProcessingError(
            f"{name} must be greater than or equal to 1; got {value}"
        )

    return value


def cancelled_message(job):
    return f"Job {job.id} processing stopped because job was cancelled."


def delete_output_path(job, output_path):
    try:
        if output_path and os.path.exists(output_path):
            os.remove(output_path)
            logger.info(f"Deleted output file for cancelled job {job.id}")
    except Exception as e:
        logger.warning(f"Failed to delete cancelled output for job {job.id}: {str(e)}")


def stop_if_cancelled(job, output_path=None, output_file=None):
    job.refresh_from_db()
    if job.status != Job.Status.CANCELLED:
        return None

    logger.info(f"Job {job.id} was cancelled during processing")
    delete_output_path(job, output_path)
    if output_file is not None:
        output_file.delete()
    mark_cancelled_job_finished(job)
    return cancelled_message(job)


def mark_cancelled_job_finished(job):
    finished_at = timezone.now()
    Job.objects.filter(
        id=job.id,
        status=Job.Status.CANCELLED,
        finished_at__isnull=True,
    ).update(
        finished_at=finished_at,
        expires_at=finished_at,
        updated_at=finished_at,
    )


def mark_job_failed(job, error_message):
    failed_at = timezone.now()
    updated_count = Job.objects.filter(
        id=job.id,
        status__in=[Job.Status.QUEUED, Job.Status.PROCESSING],
    ).update(
        status=Job.Status.FAILED,
        completed_at=failed_at,
        finished_at=failed_at,
        expires_at=failed_at,
        error_message=error_message,
        updated_at=failed_at,
    )

    job.refresh_from_db()
    if not updated_count:
        logger.info(
            f"Job {job.id} failure was not recorded because status is {job.status}"
        )
    return updated_count


def validate_and_clean_image_output(enhanced_bytes):
    max_output_size = get_positive_int_setting(
        "MAX_OUTPUT_IMAGE_SIZE", 50 * 1024 * 1024
    )
    if len(enhanced_bytes) > max_output_size:
        raise ImageProcessingError(
            f"Image output too large: {len(enhanced_bytes)} bytes (max: {max_output_size})"
        )

    previous_max_image_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = get_positive_int_setting("MAX_IMAGE_PIXELS", 20000 * 20000)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(enhanced_bytes)) as test_image:
                output_format = test_image.format
                if output_format not in ALLOWED_IMAGE_OUTPUT_FORMATS:
                    raise ImageProcessingError(
                        f"Unsupported image output format: {output_format or 'unknown'}"
                    )
                test_image.verify()

            with Image.open(io.BytesIO(enhanced_bytes)) as image:
                output_format = image.format
                if output_format not in ALLOWED_IMAGE_OUTPUT_FORMATS:
                    raise ImageProcessingError(
                        f"Unsupported image output format: {output_format or 'unknown'}"
                    )

                image.load()
                clean_image = Image.new(image.mode, image.size)
                clean_image.putdata(list(image.getdata()))

                if output_format == "JPEG" and clean_image.mode not in ("RGB", "L"):
                    clean_image = clean_image.convert("RGB")

                output = io.BytesIO()
                clean_image.save(
                    output,
                    format=ALLOWED_IMAGE_OUTPUT_FORMATS[output_format]["save_format"],
                    optimize=True,
                )
                clean_bytes = output.getvalue()

    except ImageProcessingError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageProcessingError(
            f"Invalid image output (decompression bomb): {str(exc)}"
        ) from exc
    except Image.DecompressionBombWarning as exc:
        raise ImageProcessingError(
            f"Invalid image output (decompression bomb): {str(exc)}"
        ) from exc
    except UnidentifiedImageError as exc:
        raise ImageProcessingError(
            f"Invalid image output (not a valid image): {str(exc)}"
        ) from exc
    except OSError as exc:
        raise ImageProcessingError(
            f"Invalid image output (corrupted image): {str(exc)}"
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max_image_pixels

    if len(clean_bytes) > max_output_size:
        raise ImageProcessingError(
            f"Image output too large after metadata stripping: {len(clean_bytes)} bytes "
            f"(max: {max_output_size})"
        )

    return clean_bytes, output_format


def process_job(job_id: int):
    """
    Process a job: validate, process, save output, create metrics, clean up input.

    Args:
        job_id: ID of the job to process

    Returns:
        Success message

    Failures are recorded on the job and returned without re-raising so Celery
    does not retry a terminal FAILED job.
    """
    job = Job.objects.get(id=job_id)
    started_time = time.time()
    output_path = None
    output_created = False

    try:
        started_at = timezone.now()
        with transaction.atomic():
            started_count = Job.objects.filter(
                id=job.id,
                status=Job.Status.QUEUED,
                expires_at__gt=started_at,
            ).update(
                status=Job.Status.PROCESSING,
                started_at=started_at,
                finished_at=None,
                error_message=None,
                updated_at=started_at,
            )
            if not started_count:
                Job.objects.filter(
                    id=job.id,
                    status=Job.Status.QUEUED,
                    expires_at__lte=started_at,
                ).update(
                    status=Job.Status.EXPIRED,
                    finished_at=started_at,
                    updated_at=started_at,
                )

        job.refresh_from_db()
        if not started_count:
            if job.status == Job.Status.CANCELLED:
                logger.info(f"Job {job.id} was cancelled before processing started")
                return f"Job {job.id} was cancelled before processing started."
            logger.info(
                f"Job {job.id} skipped because status is {job.status}, not {Job.Status.QUEUED}"
            )
            return f"Job {job.id} is not queued (current: {job.status})."

        # Validate input file exists
        if not job.input_filename:
            raise FileNotFoundError("Job input filename is empty.")

        input_path = job.input_filename
        if not os.path.isabs(input_path):
            input_path = os.path.join(settings.MEDIA_ROOT, input_path)

        if not os.path.exists(input_path):
            raise FileNotFoundError(f"Input file not found: {job.input_filename}")

        # Calculate input metrics
        input_file_size = os.path.getsize(input_path)
        input_sha256 = calculate_sha256(input_path)
        input_width, input_height = get_image_dimensions(input_path)

        logger.info(
            f"Processing job {job.id}: input {input_width}x{input_height}, "
            f"{input_file_size} bytes"
        )

        # Process the image with the configured enhancement model.
        image_processor = get_image_processor()
        enhanced_bytes = image_processor.process_image(input_path)

        # A user may cancel while image processing is in flight. Do not even
        # validate or inspect output bytes once the job is cancelled.
        cancelled_result = stop_if_cancelled(job)
        if cancelled_result:
            return cancelled_result

        # Validate, constrain format, and strip metadata before saving.
        enhanced_bytes, output_format = validate_and_clean_image_output(enhanced_bytes)

        # Re-check after validation and before any output file is written.
        cancelled_result = stop_if_cancelled(job)
        if cancelled_result:
            return cancelled_result

        # Prepare output file
        base_name = os.path.basename(job.input_filename)
        name, _ext = os.path.splitext(base_name)
        ext = ALLOWED_IMAGE_OUTPUT_FORMATS[output_format]["extension"]

        output_stored_name = f"{name}_enhanced{ext}"
        output_relative_path = f"outputs/{output_stored_name}"
        output_path = os.path.join(settings.MEDIA_ROOT, output_relative_path)

        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        # Create output files exclusively with owner-only permissions.
        descriptor = os.open(
            output_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        output_created = True
        with os.fdopen(descriptor, "wb") as output_file:
            output_file.write(enhanced_bytes)

        # If cancellation landed while writing output, delete the file and stop
        # before creating JobFile or JobMetric records.
        cancelled_result = stop_if_cancelled(job, output_path=output_path)
        if cancelled_result:
            return cancelled_result

        # Calculate output metrics
        output_file_size = len(enhanced_bytes)
        output_sha256 = hashlib.sha256(enhanced_bytes).hexdigest()
        output_width, output_height = get_image_dimensions(output_path)

        # A cancellation can also land while output metrics are being calculated.
        cancelled_result = stop_if_cancelled(job, output_path=output_path)
        if cancelled_result:
            return cancelled_result

        logger.info(
            f"Job {job.id} processed: output {output_width}x{output_height}, "
            f"{output_file_size} bytes"
        )

        mime_type = ALLOWED_IMAGE_OUTPUT_FORMATS[output_format]["mime_type"]

        # Calculate processing time
        finished_time = time.time()
        processing_time_ms = int((finished_time - started_time) * 1000)

        # CRITICAL: Re-check job status before creating DB output records.
        job.refresh_from_db()
        if job.status == Job.Status.CANCELLED:
            logger.info(f"Job {job.id} was cancelled during image processing")
            delete_output_path(job, output_path)
            mark_cancelled_job_finished(job)
            return f"Job {job.id} processing completed but job was cancelled."

        if job.status != Job.Status.PROCESSING:
            logger.info(
                f"Job {job.id} stopped before metrics because status changed to {job.status}"
            )
            delete_output_path(job, output_path)
            return f"Job {job.id} is not processing (current: {job.status})."

        # Atomically claim completion. If cancellation wins the race before this
        # update, do not create JobFile or JobMetric records.
        completed_at = timezone.now()
        expires_at = completed_at + timedelta(minutes=settings.JOB_EXPIRATION_MINUTES)
        with transaction.atomic():
            completed_count = Job.objects.filter(
                id=job.id,
                status=Job.Status.PROCESSING,
            ).update(
                output_filename=output_relative_path,
                status=Job.Status.COMPLETED,
                completed_at=completed_at,
                finished_at=completed_at,
                expires_at=expires_at,
                processing_time_ms=processing_time_ms,
                updated_at=completed_at,
            )

            if completed_count:
                JobFile.objects.create(
                    job=job,
                    file_type=JobFile.FileType.OUTPUT,
                    storage_path=output_relative_path,
                    original_name=output_stored_name,
                    stored_name=output_stored_name,
                    mime_type=mime_type,
                    size_bytes=output_file_size,
                    sha256_hash=output_sha256,
                    is_temporary=True,
                    expires_at=expires_at,
                )

                JobMetric.objects.create(
                    job=job,
                    input_width=input_width,
                    input_height=input_height,
                    output_width=output_width,
                    output_height=output_height,
                    input_file_size=input_file_size,
                    output_file_size=output_file_size,
                    input_sha256=input_sha256,
                    output_sha256=output_sha256,
                    processing_time_ms=processing_time_ms,
                    model_slug=job.ai_model.slug,
                )

        if not completed_count:
            job.refresh_from_db()
            logger.info(
                f"Job {job.id} was not completed because status changed to {job.status}"
            )
            delete_output_path(job, output_path)
            if job.status == Job.Status.CANCELLED:
                mark_cancelled_job_finished(job)
                return cancelled_message(job)
            return f"Job {job.id} is not processing (current: {job.status})."

        # Delete input file now that processing is complete
        try:
            if os.path.exists(input_path):
                os.remove(input_path)
                logger.info(f"Deleted input file for job {job.id}")
        except Exception as e:
            logger.warning(f"Failed to delete input file for job {job.id}: {str(e)}")

        job.refresh_from_db()
        logger.info(f"Job {job.id} completed successfully in {processing_time_ms}ms")
        return f"Job {job.id} processed successfully."

    except ImageProcessingError as e:
        error_message = f"Image processing error: {str(e)}"
        if output_created:
            delete_output_path(job, output_path)
        if not mark_job_failed(job, error_message):
            mark_cancelled_job_finished(job)
        logger.error(f"Job {job.id} failed: {error_message}", exc_info=True)
        return f"Job {job.id} failed."

    except Exception as e:
        # General processing error
        error_message = str(e)
        if output_created:
            delete_output_path(job, output_path)
        if not mark_job_failed(job, error_message):
            mark_cancelled_job_finished(job)
        logger.error(f"Job {job.id} failed: {error_message}", exc_info=True)
        return f"Job {job.id} failed."
