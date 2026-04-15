from django.urls import path

from .views import health_check, jobs_collection, job_detail, process_job

urlpatterns = [
    path("health/", health_check, name="health_check"),
    path("jobs/", jobs_collection, name="jobs_collection"),
    path("jobs/<int:job_id>/", job_detail, name="job_detail"),
    path("jobs/<int:job_id>/process/", process_job, name="process_job"),
]