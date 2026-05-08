from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Job
from .serializers import JobCreateSerializer, JobSerializer
from .tasks import process_job_task


@api_view(["GET"])
def health_check(request):
    return Response({"status": "ok"})


@api_view(["GET", "POST"])
def jobs_collection(request):
    if request.method == "GET":
        jobs = Job.objects.select_related("ai_model").all().order_by("-created_at")
        serializer = JobSerializer(jobs, many=True)
        return Response(serializer.data)

    serializer = JobCreateSerializer(data=request.data)
    if serializer.is_valid():
        job = serializer.save()
        process_job_task.delay(job.id)
        response_serializer = JobSerializer(job)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
def job_detail(request, job_id):
    job = get_object_or_404(
        Job.objects.select_related("ai_model"),
        id=job_id,
    )
    serializer = JobSerializer(job)
    return Response(serializer.data)


@api_view(["POST"])
def cancel_job(request, job_id):
    """Cancel a queued or processing job."""
    job = get_object_or_404(Job, id=job_id)

    if job.status not in [Job.Status.QUEUED, Job.Status.PROCESSING]:
        return Response(
            {"error": f"Cannot cancel job with status: {job.status}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    job.status = Job.Status.FAILED
    job.error_message = "Job cancelled by user"
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "error_message", "finished_at", "updated_at"])

    serializer = JobSerializer(job)
    return Response(
        {
            "message": "Job cancelled successfully.",
            "job": serializer.data,
        },
        status=status.HTTP_200_OK,
    )