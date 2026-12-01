# Celery Worker Setup Guide

This guide explains how to run the job processing system with separate worker processes.

## Architecture Overview

The system uses Celery with Redis as the message broker and result backend. Jobs are routed to different queues for specialized processing:

- **default**: General tasks (default queue)
- **processing**: Long-running job processing tasks (max 30 min timeout)
- **cleanup**: Periodic cleanup and maintenance tasks

## Prerequisites

1. **Redis** - Running on `localhost:6379` (or configure `REDIS_URL` env var)
2. **PostgreSQL** - Database for Django models
3. **Virtual Environment** - Python 3.11+ with dependencies installed
4. **Environment Variables** - `.env` file configured with database and Redis settings

## Running Workers Locally

### 1. Default Worker (General Tasks)

```bash
celery -A config worker --loglevel=info -Q default -c 4
```

**Options:**
- `-A config`: Celery app module
- `--loglevel=info`: Log level (debug, info, warning, error)
- `-Q default`: Only process tasks from "default" queue
- `-c 4`: Concurrency level (4 worker processes)

### 2. Processing Worker (Job Processing)

```bash
celery -A config worker --loglevel=info -Q processing -c 2 -n processing@%h
```

**Options:**
- `-Q processing`: Only process "processing" queue tasks
- `-c 2`: Lower concurrency for CPU-heavy tasks
- `-n processing@%h`: Worker name (for identification)

### 3. Cleanup Worker (Maintenance Tasks)

```bash
celery -A config worker --loglevel=info -Q cleanup -c 1 -n cleanup@%h
```

**Options:**
- `-Q cleanup`: Only process "cleanup" queue tasks
- `-c 1`: Single process (no concurrency needed)

### 4. Celery Beat (Scheduler)

Run this in a separate terminal to schedule periodic tasks:

```bash
celery -A config beat --loglevel=info
```

**Periodic Tasks:**
- `cleanup-expired-jobs-every-minute` - Cleans up expired file references (every 60 seconds)
- `check-job-expiry-every-5-minutes` - Marks expired queued jobs as expired (every 5 minutes)

## Docker Deployment

### Using Docker Compose (Recommended)

Create separate services in `docker-compose.yml`:

```yaml
services:
  # ... existing db, redis, backend services ...

  celery-worker-default:
    build: .
    container_name: aghapp_celery_worker_default
    command: celery -A config worker --loglevel=info -Q default -c 4
    environment:
      DJANGO_SETTINGS_MODULE: config.settings.production
      REDIS_URL: redis://redis:6379/0
      DB_HOST: db
    depends_on:
      - db
      - redis
    volumes:
      - ./media:/app/media

  celery-worker-processing:
    build: .
    container_name: aghapp_celery_worker_processing
    command: celery -A config worker --loglevel=info -Q processing -c 2 -n processing@%h
    environment:
      DJANGO_SETTINGS_MODULE: config.settings.production
      REDIS_URL: redis://redis:6379/0
      DB_HOST: db
    depends_on:
      - db
      - redis
    volumes:
      - ./media:/app/media

  celery-worker-cleanup:
    build: .
    container_name: aghapp_celery_worker_cleanup
    command: celery -A config worker --loglevel=info -Q cleanup -c 1 -n cleanup@%h
    environment:
      DJANGO_SETTINGS_MODULE: config.settings.production
      REDIS_URL: redis://redis:6379/0
      DB_HOST: db
    depends_on:
      - db
      - redis
    volumes:
      - ./media:/app/media

  celery-beat:
    build: .
    container_name: aghapp_celery_beat
    command: celery -A config beat --loglevel=info --scheduler django_celery_beat.schedulers:DatabaseScheduler
    environment:
      DJANGO_SETTINGS_MODULE: config.settings.production
      REDIS_URL: redis://redis:6379/0
      DB_HOST: db
    depends_on:
      - db
      - redis
      - celery-worker-default
```

### Running Docker Services

```bash
# Start all services including workers
docker-compose up -d

# View worker logs
docker-compose logs -f celery-worker-default
docker-compose logs -f celery-worker-processing
docker-compose logs -f celery-worker-cleanup
docker-compose logs -f celery-beat

# Stop workers
docker-compose down
```

## Configuration Reference

### Worker Concurrency Settings

| Worker | Queue | Concurrency | Use Case |
|--------|-------|-------------|----------|
| Default | default | 4 | General async tasks |
| Processing | processing | 2 | CPU/Memory intensive jobs |
| Cleanup | cleanup | 1 | Sequential cleanup tasks |

### Environment Variables

```
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
CELERY_TIMEZONE=UTC
LOG_LEVEL=INFO
```

## Monitoring and Debugging

### Check Active Tasks

```bash
celery -A config inspect active
```

### Check Worker Stats

```bash
celery -A config inspect stats
```

### Purge Queue (Dangerous - Clears all queued tasks)

```bash
# Purge specific queue
celery -A config purge -Q processing

# Purge all queues
celery -A config purge
```

### View Celery Logs in Django Admin

Navigate to the Django admin panel to view:
- Job statuses and history
- Task execution times
- Error messages and failed jobs

## Common Issues

### Workers Not Picking Up Tasks

1. Check Redis connection:
   ```bash
   redis-cli ping
   ```

2. Verify worker is listening to correct queue:
   ```bash
   celery -A config inspect active_queues
   ```

3. Check task routing configuration in `config/celery.py`

### Tasks Not Being Scheduled

1. Ensure Celery Beat is running
2. Check database for scheduled tasks (if using django-celery-beat)
3. Verify beat schedule in `config/celery.py`

### Memory Issues with Processing Worker

- Reduce concurrency: `-c 1`
- Reduce prefetch multiplier: `--prefetch-multiplier=1`
- Increase task time limit: `--time-limit=900`

## Production Considerations

1. **Use systemd or supervisord** to manage worker processes
2. **Enable worker autoscaling** for dynamic load handling
3. **Set up monitoring** with Prometheus/Grafana
4. **Use persistent result backend** (PostgreSQL instead of Redis for results)
5. **Configure dead-letter queues** for failed tasks
6. **Set up alerts** for worker failures and queue backlogs

## Testing Workers Locally

Create a test job:

```bash
# In Django shell
python manage.py shell
>>> from jobs.models import Job, AIModel
>>> from jobs.tasks import process_job_task
>>> 
>>> # Get an AI model
>>> ai_model = AIModel.objects.first()
>>> 
>>> # Create a test job
>>> job = Job.objects.create(ai_model=ai_model, status=Job.Status.QUEUED)
>>> 
>>> # Send to queue
>>> process_job_task.delay(job.id)
```

Monitor worker output for task execution.
