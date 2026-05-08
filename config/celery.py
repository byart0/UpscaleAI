import os
from celery import Celery
from celery.schedules import schedule

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

# Configure Celery queues
app.conf.task_queues = {
    "default": {"exchange": "tasks", "routing_key": "task.#"},
    "processing": {"exchange": "processing", "routing_key": "processing.#"},
    "cleanup": {"exchange": "cleanup", "routing_key": "cleanup.#"},
}

# Default queue
app.conf.task_default_queue = "default"
app.conf.task_default_exchange = "tasks"
app.conf.task_default_routing_key = "task.default"

# Task routing
app.conf.task_routes = {
    "jobs.tasks.process_job_task": {"queue": "processing"},
    "jobs.tasks.cleanup_expired_jobs_task": {"queue": "cleanup"},
    "jobs.tasks.check_job_expiry": {"queue": "cleanup"},
}

# Celery beat schedule for periodic tasks
app.conf.beat_schedule = {
    "cleanup-expired-jobs-every-minute": {
        "task": "jobs.tasks.cleanup_expired_jobs_task",
        "schedule": 60.0,  # Every 60 seconds
    },
    "check-job-expiry-every-5-minutes": {
        "task": "jobs.tasks.check_job_expiry",
        "schedule": 300.0,  # Every 5 minutes
    },
}