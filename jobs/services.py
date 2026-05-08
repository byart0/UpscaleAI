import hashlib
import os
import time

from django.conf import settings
from django.utils import timezone

from .models import Job, JobFile


def process_job(job_id: int):
    job = Job.objects.get(id=job_id)
    started = time.time()

    try:
        job.status = Job.Status.PROCESSING
        job.started_at = timezone.now()
        job.error_message = None
        job.save(
            update_fields=[
                "status",
                "started_at",
                "finished_at",
                "error_message",
                "updated_at",
            ]
        )

        if not job.input_filename:
            raise FileNotFoundError("Job input filename is empty.")

        input_path = job.input_filename
        if not os.path.isabs(input_path):
            input_path = os.path.join(settings.MEDIA_ROOT, input_path)

        if not os.path.exists(input_path):
            raise FileNotFoundError(f"Input file not found: {job.input_filename}")

        base_name = os.path.basename(job.input_filename)
        name, ext = os.path.splitext(base_name)

        if not ext:
            ext = ".png"

        output_stored_name = f"{name}_output{ext}"
        output_relative_path = f"outputs/{output_stored_name}"
        output_path = os.path.join(settings.MEDIA_ROOT, output_relative_path)

        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        sha256 = hashlib.sha256()

        with open(input_path, "rb") as src, open(output_path, "wb") as dst:
            for chunk in iter(lambda: src.read(8192), b""):
                sha256.update(chunk)
                dst.write(chunk)

        if ext.lower() == ".png":
            mime_type = "image/png"
        elif ext.lower() in [".jpg", ".jpeg"]:
            mime_type = "image/jpeg"
        else:
            mime_type = "application/octet-stream"

        

        JobFile.objects.create(
            job=job,
            file_type=JobFile.FileType.OUTPUT,
            storage_path=output_relative_path,
            original_name=output_stored_name,
            stored_name=output_stored_name,
            mime_type=mime_type,
            size_bytes=os.path.getsize(output_path),
            sha256_hash=sha256.hexdigest(),
            is_temporary=True,
            expires_at=job.expires_at,
        )

        finished = time.time()

        job.output_filename = output_relative_path
        job.status = Job.Status.COMPLETED
        job.finished_at = timezone.now()
        job.processing_time_ms = int((finished - started) * 1000)
        job.save(
            update_fields=[
                "output_filename",
                "status",
                "finished_at",
                "processing_time_ms",
                "updated_at",
            ]
        )

        return f"Job {job.id} processed successfully."

    except Exception as e:
        job.status = Job.Status.FAILED
        job.finished_at = timezone.now()
        job.error_message = str(e)
        job.save(
            update_fields=[
                "status",
                "finished_at",
                "error_message",
                "updated_at",
            ]
        )
        raise