import uuid
from datetime import timedelta
from functools import lru_cache

import redis
from django.conf import settings
from django.db.models import Q
from django.db.utils import DatabaseError
from django.utils import timezone

RESERVATION_KEY_SUFFIX = ":job-admission:reservations"

_ACQUIRE_SCRIPT = """
redis.call("ZREMRANGEBYSCORE", KEYS[1], "-inf", ARGV[1])
local sync_count = tonumber(ARGV[2])
local index = 3
for item = 1, sync_count do
    redis.call("ZADD", KEYS[1], ARGV[index + 1], ARGV[index])
    index = index + 2
end
local limit = tonumber(ARGV[index])
local lease_deadline = ARGV[index + 1]
local reservation_id = ARGV[index + 2]
if redis.call("ZCARD", KEYS[1]) >= limit
    or redis.call("LLEN", KEYS[2]) >= limit then
    return 0
end
redis.call("ZADD", KEYS[1], lease_deadline, reservation_id)
return 1
"""

_BIND_SCRIPT = """
local score = redis.call("ZSCORE", KEYS[1], ARGV[1])
if not score then
    return 0
end
redis.call("ZREM", KEYS[1], ARGV[1])
redis.call("ZADD", KEYS[1], score, ARGV[2])
return 1
"""

_EXTEND_SCRIPT = """
if not redis.call("ZSCORE", KEYS[1], ARGV[1]) then
    return 0
end
redis.call("ZADD", KEYS[1], ARGV[2], ARGV[1])
return 1
"""

_ENSURE_JOB_SCRIPT = """
if redis.call("ZSCORE", KEYS[1], ARGV[1]) then
    redis.call("ZADD", KEYS[1], ARGV[3], ARGV[1])
    return 1
end
redis.call("ZREMRANGEBYSCORE", KEYS[1], "-inf", ARGV[2])
if redis.call("ZCARD", KEYS[1]) >= tonumber(ARGV[4]) then
    return 0
end
redis.call("ZADD", KEYS[1], ARGV[3], ARGV[1])
return 1
"""


class AdmissionUnavailable(Exception):
    """Raised when Redis cannot safely reserve job capacity."""


@lru_cache(maxsize=4)
def _client_for_url(url):
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=settings.CELERY_BROKER_CONNECTION_TIMEOUT,
        socket_timeout=settings.CELERY_BROKER_CONNECTION_TIMEOUT,
    )


def admission_client():
    return _client_for_url(settings.CELERY_BROKER_URL)


def reservation_key():
    prefix = getattr(settings, "CACHE_KEY_PREFIX", "upscaleai")
    return f"{prefix}{RESERVATION_KEY_SUFFIX}"


def _job_reservations(now):
    from .models import Job

    upload_lease = settings.GLOBAL_ADMISSION_UPLOAD_LEASE_SECONDS
    processing_lease = (
        settings.CELERY_TASK_TIME_LIMIT
        + settings.JOB_STALE_PROCESSING_GRACE_SECONDS
        + 60
    )
    stale_before = now - timedelta(
        seconds=settings.CELERY_TASK_TIME_LIMIT
        + settings.JOB_STALE_PROCESSING_GRACE_SECONDS
    )
    jobs = Job.objects.filter(
        Q(
            status=Job.Status.QUEUED,
            created_at__gte=now - timedelta(seconds=upload_lease),
        )
        | Q(status=Job.Status.PROCESSING, started_at__gt=stale_before)
        | Q(
            status=Job.Status.CANCELLED,
            started_at__isnull=False,
            finished_at__isnull=True,
            completed_at__gte=now - timedelta(seconds=processing_lease),
        )
        | Q(
            status__in=[Job.Status.EXPIRED, Job.Status.FAILED, Job.Status.CANCELLED],
            started_at__isnull=True,
            created_at__gte=now - timedelta(seconds=upload_lease),
        )
    ).values(
        "id",
        "status",
        "created_at",
        "expires_at",
        "started_at",
        "completed_at",
        "finished_at",
    )

    reservations = []
    for job in jobs:
        if job["status"] == Job.Status.QUEUED:
            if job["expires_at"] <= now:
                # The broker may still hold the expired message; keep its slot
                # for the bounded upload lease or until a worker consumes it.
                deadline = job["created_at"] + timedelta(seconds=upload_lease)
            else:
                deadline = job["created_at"] + timedelta(seconds=upload_lease)
        elif job["status"] == Job.Status.PROCESSING:
            if not job["started_at"] or job["started_at"] <= stale_before:
                continue
            deadline = job["started_at"] + timedelta(seconds=processing_lease)
        elif job["started_at"] is None:
            deadline = job["created_at"] + timedelta(seconds=upload_lease)
        elif job["finished_at"] is None and job["completed_at"]:
            deadline = job["completed_at"] + timedelta(seconds=processing_lease)
        else:
            continue

        if deadline > now:
            reservations.extend((f"job:{job['id']}", deadline.timestamp()))
    return reservations


def reserve_upload_capacity():
    reservation_id = f"upload:{uuid.uuid4().hex}"
    now = timezone.now()
    lease_deadline = now.timestamp() + settings.GLOBAL_ADMISSION_UPLOAD_LEASE_SECONDS
    try:
        synchronized_reservations = _job_reservations(now)
        acquired = admission_client().eval(
            _ACQUIRE_SCRIPT,
            2,
            reservation_key(),
            "processing",
            now.timestamp(),
            len(synchronized_reservations) // 2,
            *synchronized_reservations,
            settings.GLOBAL_ACTIVE_JOB_LIMIT,
            lease_deadline,
            reservation_id,
        )
    except (redis.RedisError, DatabaseError) as exc:
        raise AdmissionUnavailable("Job capacity could not be verified.") from exc

    return reservation_id if acquired else None


def bind_upload_reservation(reservation_id, job_id):
    try:
        bound = admission_client().eval(
            _BIND_SCRIPT,
            1,
            reservation_key(),
            reservation_id,
            f"job:{job_id}",
        )
    except redis.RedisError as exc:
        raise AdmissionUnavailable(
            "Job capacity reservation could not be saved."
        ) from exc
    if not bound:
        raise AdmissionUnavailable("Job capacity reservation expired before dispatch.")


def extend_job_reservation(job_id, lease_seconds):
    now = timezone.now().timestamp()
    try:
        return bool(
            admission_client().eval(
                _EXTEND_SCRIPT,
                1,
                reservation_key(),
                f"job:{job_id}",
                now + lease_seconds,
            )
        )
    except redis.RedisError as exc:
        raise AdmissionUnavailable(
            "Job capacity reservation could not be extended."
        ) from exc


def ensure_job_reservation(job_id, lease_seconds):
    now = timezone.now().timestamp()
    try:
        return bool(
            admission_client().eval(
                _ENSURE_JOB_SCRIPT,
                1,
                reservation_key(),
                f"job:{job_id}",
                now,
                now + lease_seconds,
                settings.GLOBAL_ACTIVE_JOB_LIMIT,
            )
        )
    except redis.RedisError as exc:
        raise AdmissionUnavailable(
            "Job capacity reservation could not be verified."
        ) from exc


def release_reservation(reservation_id):
    if not reservation_id:
        return
    try:
        admission_client().zrem(reservation_key(), reservation_id)
    except redis.RedisError as exc:
        raise AdmissionUnavailable(
            "Job capacity reservation could not be released."
        ) from exc


def release_job_reservation(job_id):
    release_reservation(f"job:{job_id}")


def active_reservations():
    try:
        return admission_client().zrange(reservation_key(), 0, -1, withscores=True)
    except redis.RedisError as exc:
        raise AdmissionUnavailable(
            "Job capacity reservations could not be read."
        ) from exc


def remove_expired_reservations(now=None):
    now = now or timezone.now()
    try:
        return admission_client().zremrangebyscore(
            reservation_key(),
            "-inf",
            now.timestamp(),
        )
    except redis.RedisError as exc:
        raise AdmissionUnavailable(
            "Expired job reservations could not be removed."
        ) from exc


def reconcile_job_reservations(now=None):
    from .models import Job

    now = now or timezone.now()
    expired_count = remove_expired_reservations(now)
    recovered = 0
    stale_before = now - timedelta(
        seconds=settings.CELERY_TASK_TIME_LIMIT
        + settings.JOB_STALE_PROCESSING_GRACE_SECONDS
    )

    recovered += Job.objects.filter(
        status=Job.Status.QUEUED,
        expires_at__lte=now,
    ).update(
        status=Job.Status.EXPIRED,
        finished_at=now,
        updated_at=now,
    )
    recovered += Job.objects.filter(
        status=Job.Status.PROCESSING,
        started_at__lte=stale_before,
    ).update(
        status=Job.Status.FAILED,
        completed_at=now,
        finished_at=now,
        expires_at=now,
        error_message="Image processing exceeded its maximum runtime.",
        updated_at=now,
    )
    recovered += Job.objects.filter(
        status=Job.Status.CANCELLED,
        started_at__isnull=False,
        finished_at__isnull=True,
        completed_at__lte=stale_before,
    ).update(
        finished_at=now,
        updated_at=now,
    )

    entries = active_reservations()
    job_ids = [
        int(member[4:])
        for member, _score in entries
        if member.startswith("job:") and member[4:].isdigit()
    ]
    jobs = Job.objects.in_bulk(job_ids)
    release_ids = []

    for member, _score in entries:
        if not member.startswith("job:") or not member[4:].isdigit():
            continue
        job_id = int(member[4:])
        job = jobs.get(job_id)
        if job is None:
            release_ids.append(member)
        elif job.status == Job.Status.QUEUED:
            # Celery may still have an expired message in Redis. Its bounded
            # reservation remains until consumed or its lease ends.
            continue
        elif job.status == Job.Status.PROCESSING:
            if job.started_at and job.started_at <= stale_before:
                release_ids.append(member)
        elif job.status == Job.Status.CANCELLED:
            if job.started_at is None:
                # The broker may still contain this cancelled queued message.
                continue
            if (
                job.finished_at is None
                and job.completed_at
                and job.completed_at <= stale_before
            ):
                release_ids.append(member)
            elif job.finished_at is not None:
                release_ids.append(member)
        elif (
            job.status in (Job.Status.EXPIRED, Job.Status.FAILED)
            and job.started_at is None
        ):
            # A dispatch failure or queue expiration may still have a message
            # in Redis. Keep the reservation until it is consumed or expires.
            continue
        else:
            release_ids.append(member)

    if release_ids:
        try:
            admission_client().zrem(reservation_key(), *release_ids)
        except redis.RedisError as exc:
            raise AdmissionUnavailable(
                "Terminal job reservations could not be released."
            ) from exc

    return {
        "expired_reservations": expired_count,
        "recovered_jobs": recovered,
        "released_reservations": len(release_ids),
    }
