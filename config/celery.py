import os
from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "cleanup-expired-jobs-every-minute": {
        "task": "jobs.tasks.cleanup_expired_jobs_task",
        "schedule": 60.0,
    },
}