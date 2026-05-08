# AGH App Backend

A production-ready Django REST API for distributed job processing with Celery workers, Redis message broker, and PostgreSQL database.

## Quick Start

### Prerequisites

- Python 3.11+
- PostgreSQL 16
- Redis 7+
- Docker & Docker Compose (optional)

### Local Development Setup

1. **Clone and navigate to backend:**
   ```bash
   cd backend
   ```

2. **Create virtual environment:**
   ```bash
   python -m venv venv
   source venv/Scripts/activate  # Windows
   # or
   source venv/bin/activate      # macOS/Linux
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Create .env file:**
   ```bash
   cp .env.example .env
   ```

5. **Run migrations:**
   ```bash
   python manage.py migrate
   ```

6. **Create superuser (admin):**
   ```bash
   python manage.py createsuperuser
   ```

7. **Start development server:**
   ```bash
   python manage.py runserver
   ```

8. **In separate terminals, start workers:**
   ```bash
   # Terminal 1: Default worker
   celery -A config worker -Q default -c 4 -l info

   # Terminal 2: Processing worker
   celery -A config worker -Q processing -c 2 -l info

   # Terminal 3: Cleanup worker
   celery -A config worker -Q cleanup -c 1 -l info

   # Terminal 4: Beat scheduler
   celery -A config beat -l info
   ```

### Using Docker Compose

```bash
# Start all services
docker-compose up -d

# View logs
docker-compose logs -f backend
docker-compose logs -f celery-worker-processing

# Stop services
docker-compose down
```

## Project Structure

```
backend/
├── config/                 # Django configuration
│   ├── celery.py          # Celery app and queue configuration
│   ├── settings/
│   │   ├── base.py        # Base settings with Celery config
│   │   ├── local.py       # Local development settings
│   │   └── production.py  # Production settings
│   ├── urls.py            # URL routing
│   └── wsgi.py            # WSGI application
├── jobs/                  # Main app for job processing
│   ├── models.py          # Database models (Job, JobFile, AIModel)
│   ├── views.py           # REST API endpoints
│   ├── serializers.py     # DRF serializers with file handling
│   ├── tasks.py           # Celery tasks with queue routing
│   ├── services.py        # Business logic for job processing
│   ├── admin.py           # Enhanced Django admin interface
│   ├── urls.py            # App-specific URL routing
│   └── management/
│       └── commands/
│           └── cleanup_expired_files.py  # Cleanup management command
├── media/                 # Uploaded files and outputs
│   ├── uploads/          # Input files
│   └── outputs/          # Processed output files
├── docker-compose.yml    # Multi-service Docker setup
├── Dockerfile            # Docker image for app
├── requirements.txt      # Python dependencies
├── .env.example          # Environment variables template
├── WORKER_SETUP.md       # Detailed worker configuration guide
├── API_REFERENCE.md      # API endpoint documentation
└── manage.py             # Django management script
```

## Database Schema

### AIModel
```sql
- id (Primary Key)
- name (String)
- slug (Unique)
- description (Text)
- task_type (String)
- is_active (Boolean)
- is_public (Boolean)
- created_at, updated_at (Timestamps)
```

### Job
```sql
- id (Primary Key)
- ai_model_id (Foreign Key)
- status (Choices: QUEUED, PROCESSING, COMPLETED, FAILED, EXPIRED)
- input_filename (String)
- output_filename (String)
- parameters_json (JSON)
- error_message (Text)
- queue_name (String)
- processing_time_ms (Integer)
- started_at, finished_at (Timestamps)
- expires_at (Timestamp)
- created_at, updated_at (Timestamps)
```

### JobFile
```sql
- id (Primary Key)
- job_id (Foreign Key)
- file_type (Choices: INPUT, OUTPUT, PREVIEW, OTHER)
- storage_path (Text)
- stored_name (String)
- original_name (String)
- mime_type (String)
- size_bytes (BigInteger)
- sha256_hash (String)
- is_temporary (Boolean)
- expires_at (Timestamp)
- created_at, updated_at (Timestamps)
```

## API Endpoints

### Health Check
- **GET** `/api/health/` - Check API status

### Jobs
- **GET** `/api/jobs/` - List all jobs
- **POST** `/api/jobs/` - Create new job with file upload
- **GET** `/api/jobs/{id}/` - Get job details
- **POST** `/api/jobs/{id}/cancel/` - Cancel a job

See [API_REFERENCE.md](API_REFERENCE.md) for detailed documentation.

## Job Processing Flow

1. **File Upload** → Job created with status `QUEUED`
2. **Queue Routing** → Task sent to "processing" queue
3. **Worker Processing** → Worker picks up task, status → `PROCESSING`
4. **Output Generation** → Worker processes file, generates output
5. **Completion** → Job status → `COMPLETED`, output saved
6. **Expiry** → After 10 minutes, job marked `EXPIRED`, files deleted

## Queue Architecture

| Queue | Workers | Purpose | Concurrency |
|-------|---------|---------|-------------|
| default | 1 | General async tasks | 4 |
| processing | 1 | Long-running job processing | 2 |
| cleanup | 1 | File cleanup, maintenance | 1 |

## Monitoring

### Django Admin Panel
- Navigate to `http://localhost:8000/admin`
- View:
  - All jobs with color-coded status
  - Job execution times and processing statistics
  - File metadata and storage information
  - AI model information and job counts

### Celery Inspect Commands
```bash
# Active tasks
celery -A config inspect active

# Worker statistics
celery -A config inspect stats

# Active queues
celery -A config inspect active_queues
```

## Admin Features

### Job Admin
- **Color-coded status** visualization
- **Processing time** display in seconds and milliseconds
- **Inline JobFiles** view with metadata
- **Filterable** by status, AI model, queue, date
- **Searchable** by ID, model name, error messages

### AIModel Admin
- **Slug field** auto-population
- **Job count** badge display
- **Active/Public** status indicators

### JobFile Admin
- **File type** classification
- **Size display** in MB
- **SHA256 hash** verification
- **Expiry tracking**

## Configuration

### Environment Variables
See `.env.example` for all available settings.

Key variables:
- `DJANGO_SETTINGS_MODULE` - Settings module to load
- `REDIS_URL` - Redis connection string
- `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` - Database config
- `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` - Celery message broker

### Celery Configuration
See `config/celery.py` for:
- Queue definitions and routing
- Task timeout limits
- Worker prefetch multiplier
- Beat schedule for periodic tasks

### Settings
See `config/settings/base.py` for:
- Installed apps
- Middleware
- Database configuration
- Celery settings
- Logging configuration

## Management Commands

### Run Migrations
```bash
python manage.py migrate
```

### Create Superuser
```bash
python manage.py createsuperuser
```

### Cleanup Expired Files
```bash
python manage.py cleanup_expired_files
```

### Shell
```bash
python manage.py shell
```

## Testing

### Unit Tests
```bash
python manage.py test jobs
```

### Create Test Job
```bash
python manage.py shell
>>> from jobs.models import AIModel, Job
>>> from jobs.tasks import process_job_task
>>> ai_model = AIModel.objects.first()
>>> job = Job.objects.create(ai_model=ai_model, status=Job.Status.QUEUED)
>>> process_job_task.delay(job.id)
```

## Troubleshooting

### Redis Connection Failed
```bash
# Check Redis is running
redis-cli ping  # Should return "PONG"

# Check Redis URL in .env
echo $REDIS_URL
```

### Database Connection Failed
```bash
# Check PostgreSQL is running
psql -h localhost -U postgres -d aghapp_db

# Verify DB_* environment variables
```

### Workers Not Processing Tasks
1. Ensure workers are running: `celery -A config inspect active_queues`
2. Check task routing in `config/celery.py`
3. Verify Redis has messages: `redis-cli KEYS '*'`

### Task Timeout
- Increase `CELERY_TASK_TIME_LIMIT` in settings
- Reduce worker concurrency: `celery -A config worker -c 1`

## Production Deployment

1. **Use systemd or supervisord** for process management
2. **Enable worker autoscaling**
3. **Configure result backend** to PostgreSQL
4. **Set up monitoring** with Prometheus/Grafana
5. **Add authentication** (API keys or OAuth2)
6. **Enable rate limiting**
7. **Configure logging** to persistent storage
8. **Use environment-specific settings**
9. **Set up CI/CD pipeline**
10. **Enable HTTPS**

See [WORKER_SETUP.md](WORKER_SETUP.md) for production worker configuration.

## Dependencies

Key packages:
- **Django 5.2.12** - Web framework
- **djangorestframework 3.16.1** - REST API framework
- **Celery 5.6.3** - Async task queue
- **Redis 7.4.0** - Message broker
- **psycopg2-binary 2.9.11** - PostgreSQL adapter
- **django-cors-headers 4.9.0** - CORS support
- **django-environ 0.13.0** - Environment variable management
- **django-jazzmin 3.0.4** - Admin UI enhancement
- **django-unfold 0.85.0** - Admin UI alternative

## License

Proprietary - All rights reserved

## Support

For issues or questions, check:
- [WORKER_SETUP.md](WORKER_SETUP.md) - Worker configuration
- [API_REFERENCE.md](API_REFERENCE.md) - API documentation
- Django admin panel at `/admin/`
