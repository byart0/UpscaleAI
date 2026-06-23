from django.urls import path
from .views import health_check, jobs_collection, job_detail, cancel_job, download_job

urlpatterns = [
    path("health/", health_check, name="health_check"),
    path("jobs/", jobs_collection, name="jobs_collection"),
    path("jobs/<int:job_id>/", job_detail, name="job_detail"),
    path("jobs/<int:job_id>/cancel/", cancel_job, name="cancel_job"),
    path("jobs/<int:job_id>/download/", download_job, name="download_job"),
]