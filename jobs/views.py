from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Job
from .serializers import JobCreateSerializer, JobSerializer
from .services import process_job as process_job_service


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
def process_job(request, job_id):
    job = get_object_or_404(Job, id=job_id)

    allowed_statuses = [Job.Status.PENDING]
    if hasattr(Job.Status, "QUEUED"):
        allowed_statuses.append(Job.Status.QUEUED)

    if job.status not in allowed_statuses:
        return Response(
            {"error": "Only pending or queued jobs can be processed."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        process_job_service(job.id)
        job.refresh_from_db()
        serializer = JobSerializer(job)
        return Response(serializer.data, status=status.HTTP_200_OK)

    except FileNotFoundError as e:
        job.refresh_from_db()
        return Response(
            {"error": str(e)},
            status=status.HTTP_400_BAD_REQUEST,
        )

    except Exception as e:
        job.refresh_from_db()
        return Response(
            {"error": str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )