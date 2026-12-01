# COMPREHENSIVE SECURITY AND PRODUCTION AUDIT
## Django/DRF Job-Based AI Image Enhancement Backend

**Audit Date:** 2026-06-15  
**Overall Verdict:** ⚠️ **NOT PRODUCTION-READY** - Critical security vulnerabilities must be fixed before deployment

---

## SECTION 1: CRITICAL ISSUES (Must Fix Immediately)

### 🔴 CRITICAL-1: Public List Endpoint Exposes All Jobs

**Severity:** CRITICAL  
**Location:** `jobs/views.py`, lines 37-39  
**Issue:**
```python
@api_view(["GET", "POST"])
def jobs_collection(request):
    if request.method == "GET":
        jobs = Job.objects.select_related("ai_model").all().order_by("-created_at")
        serializer = JobSerializer(jobs, many=True)
        return Response(serializer.data)
```

**Problem:**
- ANY unauthenticated user can access `/api/jobs/` and retrieve **all jobs** from the system
- Users can see other users' jobs, their statuses, timestamps, and potentially guess job IDs
- Combined with weak token security, this enables enumeration attacks
- This is a massive GDPR/privacy violation

**Impact:** 
- Privacy breach: users' jobs are publicly visible
- Information disclosure: job timestamps, statuses, metadata
- Enumeration attacks: systematically discover all job IDs

**Fix Required:**
Remove or protect the GET endpoint. If you need a list for unauthenticated users, it should be empty.

---

### 🔴 CRITICAL-2: Access Token Exposed in All API Responses

**Severity:** CRITICAL  
**Location:** `jobs/serializers.py`, lines 102-121  
**Issue:**
```python
class JobSerializer(serializers.ModelSerializer):
    # ...
    class Meta:
        model = Job
        fields = [
            "id",
            # ... many fields ...
            "access_token",  # ← EXPOSED HERE
            # ...
        ]
```

**Problem:**
- `access_token` is included in the `JobSerializer` fields
- Token is exposed in:
  - POST /api/jobs/ response (creation) ✓ **CORRECT**
  - GET /api/jobs/{id}/?token=xxx response (query) ✗ **WRONG**
  - GET /api/jobs/ (list all) - if the critical-1 issue isn't fixed
- Token appears in logs, browser history, API documentation
- Token could be cached by browser, proxy servers, or CDN

**Impact:**
- Tokens can be stolen from HTTP traffic if not HTTPS
- Tokens exposed in browser history
- Tokens in logs accessible to anyone with log access
- Violates principle of least privilege

**Fix Required:**
Create separate serializers:
- `JobCreateResponseSerializer` - includes token (POST response only)
- `JobDetailSerializer` - NO token (GET /api/jobs/{id}/ response)
- Hide token from all responses except immediate POST

---

### 🔴 CRITICAL-3: Race Condition - Job Processed After Cancellation

**Severity:** CRITICAL  
**Location:** `jobs/services.py`, `jobs/tasks.py`  
**Issue:**

Timeline:
1. User uploads job → Status: QUEUED
2. Worker picks up job, calls `process_job_task.delay(job.id)`
3. User cancels job → Status: CANCELLED (view updates DB)
4. Worker reads job, starts `process_job()` → Status: PROCESSING (ignores CANCELLED)
5. Job sends to GPU, saves output, marks COMPLETED ✗

**Problem:**
- `process_job()` never checks if job was cancelled after being picked up
- `process_job_task()` only checks initial status (line 15), not during execution
- No atomic check-and-update of status
- Cancelled job can still be processed

**Current Code:**
```python
# In tasks.py:
if job.status != Job.Status.QUEUED:
    return f"Job {job_id} is not in a queued state (current: {job.status})."

# But then in services.py process_job():
job.status = Job.Status.PROCESSING  # No check if job is CANCELLED
job.save()
# ... proceeds to GPU ...
job.status = Job.Status.COMPLETED  # Could happen despite CANCELLED status
```

**Impact:**
- User cancels job, but GPU still processes it
- User downloads "cancelled" job result
- Processing resources wasted on cancelled jobs
- Inconsistent job state

**Fix Required:**
Check status atomically:
```python
job.refresh_from_db()  # Get current status
if job.status != Job.Status.QUEUED:
    raise JobStatusException(f"Job {job.id} is no longer queued (status: {job.status})")
```

---

### 🔴 CRITICAL-4: No Upload Rate Limiting

**Severity:** CRITICAL  
**Location:** `jobs/views.py`, `jobs/serializers.py`  
**Issue:**
- No rate limiting on `/api/jobs/` POST endpoint
- No throttling per IP address
- No protection against repeated 5MB uploads
- Attacker can upload unlimited files to exhaust disk, bandwidth, storage

**Attack Scenario:**
```bash
for i in {1..1000}; do
  curl -F "file=@5mb_image.jpg" -F "ai_model_id=1" http://api/jobs/
done
```

Result: 5GB of data uploaded in minutes, disk full, DoS

**Fix Required:**
Add DRF throttling or custom rate limiting

---

### 🔴 CRITICAL-5: GPU Output Not Validated Before Saving

**Severity:** CRITICAL  
**Location:** `jobs/services.py`, lines 64-70  
**Issue:**
```python
enhanced_bytes = gpu_client.send_image_to_gpu(input_path)

# ... directly save to disk with NO validation ...

with open(output_path, "wb") as f:
    f.write(enhanced_bytes)  # ← Trust GPU blindly
```

**Problem:**
- GPU response bytes are saved directly without validation
- No check that output is an actual image
- No size limits on output
- No decompression bomb protection on GPU output
- No validation of GPU response headers (Content-Length)
- Malicious or broken GPU could return non-image data

**Attack Scenario:**
- GPU service is compromised, returns malware
- GPU returns 10GB file claiming to be an image
- GPU returns corrupted/invalid image that crashes when user tries to open

**Impact:**
- Malware stored in media directory
- Resource exhaustion (storage, memory)
- Corrupted outputs served to users

**Fix Required:**
Validate GPU output as image before saving

---

## SECTION 2: HIGH-PRIORITY ISSUES (Fix Before Production)

### 🟠 HIGH-1: No Decompression Bomb Protection

**Severity:** HIGH  
**Location:** `jobs/validators.py`, lines 47-66  
**Issue:**
```python
image = Image.open(file)
image.verify()

# Verify called, but PIL's decompression bomb protection not enabled
# Image.MAX_IMAGE_PIXELS should be set first
```

**Problem:**
- Pillow default allows huge image dimensions
- Malicious PNG/JPEG can claim to be 100000x100000 pixels
- Causes memory exhaustion when opened
- `Image.verify()` doesn't validate pixel count
- `Image.open()` on second call will try to load full resolution

**Example Attack:**
```python
# Attacker creates PNG with false dimensions: 1000000x1000000
# File size: 1KB
# Memory needed: 1000000 * 1000000 * 4 = 4TB
```

**Fix Required:**
Set `Image.MAX_IMAGE_PIXELS` before opening

---

### 🟠 HIGH-2: Race Condition in Image Validation

**Severity:** HIGH  
**Location:** `jobs/validators.py`, lines 47-62  
**Issue:**
```python
file.seek(0)
image = Image.open(file)
image.verify()  # ← File pointer moved by verify()

# Then later:
file.seek(0)
image = Image.open(file)  # ← Might get different state
width, height = image.size
```

**Problem:**
- `image.verify()` consumes file and may change file pointer
- Second `Image.open()` might not work as expected
- Validation result might not apply to actual bytes stored

**Fix Required:**
Reuse same image object or validate once with all checks

---

### 🟠 HIGH-3: No Status Check in process_job() Function

**Severity:** HIGH  
**Location:** `jobs/services.py`, line 29  
**Issue:**
- Task checks if `status == QUEUED` before calling `process_job()`
- But `process_job()` itself never re-checks status
- If job is cancelled between task pickup and execution, it's ignored

**Fix Required:**
Add re-check at start of `process_job()`:
```python
job.refresh_from_db()
if job.status != Job.Status.QUEUED:
    raise Exception(f"Job {job.id} status changed to {job.status}")
```

---

### 🟠 HIGH-4: Unsafe Timing Attack on Token Comparison

**Severity:** HIGH  
**Location:** `jobs/views.py`, lines 23-28  
**Issue:**
```python
def verify_access_token(job, token):
    if not token:
        return False
    return token == job.access_token  # ← Vulnerable to timing attack
```

**Problem:**
- String equality `==` uses short-circuit evaluation
- Attacker can measure response time to guess token character by character
- Timing analysis: if first char matches, slightly slower response

**Fix Required:**
Use constant-time comparison:
```python
from hmac import compare_digest
return compare_digest(str(token), str(job.access_token))
```

---

### 🟠 HIGH-5: Path Traversal in File Download

**Severity:** HIGH  
**Location:** `jobs/views.py`, lines 176-180  
**Issue:**
```python
file_path = output_file.storage_path
if not os.path.isabs(file_path):
    file_path = os.path.join(settings.MEDIA_ROOT, file_path)

# No verification that resulting path is within MEDIA_ROOT
```

**Problem:**
- Relative paths like `../../../etc/passwd` can escape MEDIA_ROOT
- `os.path.join()` doesn't prevent path traversal
- Attacker with valid token could download arbitrary files

**Attack Example:**
```
Storage path: outputs/../../../etc/passwd
Resulting path: /app/media/outputs/../../../etc/passwd = /etc/passwd
```

**Fix Required:**
Verify final path is within MEDIA_ROOT:
```python
file_path = os.path.abspath(file_path)
media_root = os.path.abspath(settings.MEDIA_ROOT)
if not file_path.startswith(media_root + os.sep):
    raise PermissionError("Invalid file path")
```

---

### 🟠 HIGH-6: EXIF Stripping Happens After Validation

**Severity:** HIGH  
**Location:** `jobs/serializers.py`, lines 48-61  
**Issue:**
```python
def validate_file(self, file):
    # File with EXIF is validated here
    validate_uploaded_image(file)
    return file

def create(self, validated_data):
    # EXIF is stripped AFTER validation
    clean_bytes = strip_exif(original_bytes)
```

**Problem:**
- Validation happens on file WITH EXIF
- EXIF stripping happens on already-validated data
- If EXIF contains exploit, it passes validation
- Validation result might not apply to stripped version

**Fix Required:**
Strip EXIF first, then validate

---

### 🟠 HIGH-7: Resource Exhaustion via Large GPU Output

**Severity:** HIGH  
**Location:** `jobs/services.py`, lines 70-76  
**Issue:**
```python
enhanced_bytes = gpu_client.send_image_to_gpu(input_path)

with open(output_path, "wb") as f:
    f.write(enhanced_bytes)  # No size limit

output_file_size = len(enhanced_bytes)
```

**Problem:**
- GPU could return 10GB file
- All written to disk without validation
- No Content-Length check before download
- Disk space exhaustion possible

**Fix Required:**
Check response size before saving:
```python
content_length = response.headers.get('Content-Length')
if content_length and int(content_length) > MAX_OUTPUT_SIZE:
    raise GPUServiceError("Output too large")
```

---

### 🟠 HIGH-8: No Error Handling for PIL Exceptions

**Severity:** HIGH  
**Location:** `jobs/validators.py`, lines 56-62  
**Issue:**
```python
except Exception as e:
    if isinstance(e, ValidationError):
        raise
    raise ValidationError(f"Invalid image file: {str(e)}")
```

**Problem:**
- Catches broad `Exception` class
- Pillow raises specific exceptions:
  - `PIL.Image.UnidentifiedImageError` (not an image)
  - `PIL.Image.DecompressionBombError` (decompression bomb)
  - `OSError` (file issues)
- Generic error handling might miss security issues
- Error messages expose implementation details

**Fix Required:**
Catch specific exceptions:
```python
from PIL.Image import UnidentifiedImageError, DecompressionBombError
try:
    # validation code
except DecompressionBombError:
    raise ValidationError("Image resolution too large")
except UnidentifiedImageError:
    raise ValidationError("Invalid image format")
```

---

### 🟠 HIGH-9: Celery Retries Permanent Errors

**Severity:** HIGH  
**Location:** `jobs/tasks.py`, lines 17-23  
**Issue:**
```python
@shared_task(
    name="jobs.tasks.process_job_task",
    bind=True,
    queue="processing",
    max_retries=3,  # Will retry all exceptions
    default_retry_delay=60,
)
def process_job_task(self, job_id: int):
    # ...
    try:
        return process_job(job.id)
    except Exception as exc:  # Catches EVERYTHING
        raise self.retry(exc=exc, countdown=60 * (2 ** self.request.retries))
```

**Problem:**
- ALL exceptions are retried, including permanent errors
- Cancelled job will keep retrying
- Invalid input file will keep retrying
- Failed GPU output will keep retrying
- Wastes resources on jobs that can't succeed

**Impact:**
- Resource waste
- Cancelled jobs never actually stop
- User might think job is still being retried

**Fix Required:**
Only retry temporary errors:
```python
except GPUServiceError:
    raise self.retry(exc=exc, countdown=60 * (2 ** self.request.retries))
except (FileNotFoundError, JobStatusException, ValidationError):
    # Don't retry - permanent errors
    raise
```

---

### 🟠 HIGH-10: Admin Panel Exposes Access Tokens

**Severity:** HIGH  
**Location:** `jobs/admin.py`, lines 54  
**Issue:**
```python
search_fields = ("id", "ai_model__name", "error_message", "access_token")
# and line 40:
readonly_fields = (
    "id",
    "ai_model",
    "status",
    "access_token",  # ← Displayed in full
    # ...
)
```

**Problem:**
- Full access token displayed in admin detail view
- Token searchable in admin
- Admin users could see and steal tokens
- Violates principle of least privilege

**Impact:**
- Admin users can extract tokens
- Tokens exposed to anyone with admin access
- No audit trail of token access

**Fix Required:**
Never display tokens in admin; show masked version only

---

## SECTION 3: MEDIUM-PRIORITY ISSUES (Improve Before Production)

### 🟡 MEDIUM-1: File Handle Not Properly Closed in Download

**Severity:** MEDIUM  
**Location:** `jobs/views.py`, lines 182-185  
**Issue:**
```python
response = FileResponse(open(file_path, "rb"))
response["Content-Type"] = output_file.mime_type
response["Content-Disposition"] = f'attachment; filename="{output_file.original_name}"'
return response
```

**Problem:**
- File opened but never explicitly closed
- If download is interrupted, file handle may leak
- FileResponse doesn't guarantee proper cleanup
- Large number of open handles could exhaust system limits

**Fix Required:**
Use context manager or ensure proper cleanup:
```python
file_obj = open(file_path, "rb")
response = FileResponse(file_obj, content_type=output_file.mime_type)
response['Content-Disposition'] = f'attachment; filename="{output_file.original_name}"'
return response
```

Or use streaming:
```python
def file_iterator(file_path, chunk_size=8192):
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            yield chunk
```

---

### 🟡 MEDIUM-2: SHA256 Hashes Enable Re-identification

**Severity:** MEDIUM  
**Location:** `jobs/models.py`, `jobs/services.py`  
**Issue:**
```python
class JobMetric(models.Model):
    input_sha256 = models.CharField(max_length=64, blank=True)
    output_sha256 = models.CharField(max_length=64, blank=True)
```

**Problem:**
- SHA256 hashes stored permanently in JobMetric
- Hashes are deterministic - same input always produces same hash
- If image appears again, hash matches previous image
- Enables re-identification if hashes become public
- Violates user privacy for "academic analysis"
- Could identify individuals if images contain personal characteristics

**Example Attack:**
1. Attacker downloads all JobMetric records (SQL injection or data breach)
2. Hashes remain even after images deleted
3. Attacker can identify users by re-uploading same images
4. Hash comparison: "This is the same image as job #1234"

**Fix Required:**
- Consider whether hashes are necessary for "academic analysis"
- If yes, ensure they're protected and anonymized
- Don't expose hashes in public API
- Consider deleting hashes along with images
- Document privacy implications

---

### 🟡 MEDIUM-3: Cleanup Deletes Output Too Soon

**Severity:** MEDIUM  
**Location:** `jobs/management/commands/cleanup_expired_files.py`, line 18  
**Issue:**
```python
expired_jobs = Job.objects.filter(
    expires_at__lt=now  # Same expiration for input and output
).exclude(status=Job.Status.EXPIRED)
```

**Problem:**
- Output file deleted 10 minutes after upload (default)
- User might want to download longer
- User could be downloading when cleanup runs
- Input and output should have separate retention

**Scenario:**
1. Job completed after 2 minutes
2. User starts downloading at minute 9
3. Cleanup runs at minute 10
4. File deleted while downloading → user gets 404

**Fix Required:**
- Separate input and output retention times
- Output retention should be longer (e.g., 24 hours)
- Input can be deleted immediately after processing

---

### 🟡 MEDIUM-4: No Request Body Size Limit

**Severity:** MEDIUM  
**Location:** `config/settings/base.py`  
**Issue:**
Missing Django settings:
```python
DATA_UPLOAD_MAX_MEMORY_SIZE = 5242880  # 5MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 5242880
```

**Problem:**
- Attacker could upload beyond 5MB via multipart form-data
- Django file upload handling not configured
- Could consume all server memory

**Fix Required:**
Add to settings:
```python
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 100  # Prevent field enumeration
```

---

### 🟡 MEDIUM-5: Download Race Condition with Cleanup

**Severity:** MEDIUM  
**Location:** `jobs/views.py` (download_job) vs `cleanup_expired_files.py`  
**Issue:**
```python
# download_job (views.py):
output_file = job.files.filter(...).first()  # Query 1
if output_file.is_deleted:
    return error

# ... some code ...

if not os.path.exists(file_path):  # Query 2
    return error

# Between Query 2 and file open, cleanup could run
response = FileResponse(open(file_path, "rb"))  # File might be deleted
```

**Problem:**
- Time-of-check / time-of-use (TOCTOU) race condition
- Between checking existence and opening, file could be deleted
- User gets error during download

**Fix Required:**
- Use database transaction or lock
- Try to open file; handle FileNotFoundError

---

### 🟡 MEDIUM-6: Token Exposure in Logs

**Severity:** MEDIUM  
**Location:** `jobs/services.py`, `jobs/gpu_client.py`  
**Issue:**
```python
logger.info(f"Sending image to GPU service: {input_path}")
```

**Problem:**
- Input file path might contain token or other sensitive info
- Logs accessible to developers, admins, monitoring systems
- Token could be leaked in error messages

**Fix Required:**
- Don't log file paths that contain tokens
- Sanitize error messages before logging
- Use structured logging with separate secret fields

---

### 🟡 MEDIUM-7: Input File Not Cleaned on GPU Failure

**Severity:** MEDIUM  
**Location:** `jobs/services.py`, line 137  
**Issue:**
```python
except GPUServiceError as e:
    job.status = Job.Status.FAILED
    job.error_message = f"GPU service error: {str(e)}"
    job.save(...)
    raise  # ← Input file still in storage
```

**Problem:**
- Input file is deleted only on SUCCESS
- On GPU error, input file remains in media/uploads
- Accumulates over time
- Could exhaust storage

**Fix Required:**
- Delete input file even on error
- Or mark for cleanup by cleanup_expired_files

---

### 🟡 MEDIUM-8: Missing No-Cache Headers on API

**Severity:** MEDIUM  
**Location:** Global settings  
**Issue:**
- API responses not marked as non-cacheable
- Tokens could be cached by proxies, CDN, browser
- Shared cache could serve stale job status

**Fix Required:**
Add cache control headers:
```python
response['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
response['Pragma'] = 'no-cache'
response['Expires'] = '0'
```

---

### 🟡 MEDIUM-9: GPU Service URL Hardcoded to HTTP

**Severity:** MEDIUM  
**Location:** `config/settings/base.py`, `.env.example`  
**Issue:**
```python
GPU_SERVICE_URL = env('GPU_SERVICE_URL', default='http://localhost:9000')
```

**Problem:**
- GPU communication via HTTP (unencrypted)
- Images sent to GPU in plain text
- Could be intercepted
- GPU service exposed to network

**Fix Required:**
- Use HTTPS for GPU communication
- Make GPU service internal-only (not publicly routable)
- Add TLS certificate validation

---

### 🟡 MEDIUM-10: No HTTPS Enforcement

**Severity:** MEDIUM  
**Location:** `config/settings/base.py`  
**Issue:**
Missing in Django settings:
```python
SECURE_SSL_REDIRECT = True
```

**Problem:**
- In production, users could access via HTTP
- Tokens transmitted in plain text
- MITM attacks possible

**Fix Required:**
Add to production settings:
```python
SECURE_SSL_REDIRECT = True
```

---

## SECTION 4: FILE-BY-FILE REQUIRED CHANGES

### File 1: `jobs/views.py`

**Change 1.1: Remove public jobs list endpoint**
```python
# CURRENT (WRONG):
@api_view(["GET", "POST"])
def jobs_collection(request):
    if request.method == "GET":
        jobs = Job.objects.select_related("ai_model").all().order_by("-created_at")
        serializer = JobSerializer(jobs, many=True)
        return Response(serializer.data)

# FIXED:
@api_view(["POST"])  # Only allow POST (create)
def jobs_collection(request):
    # Remove GET endpoint entirely
```

**Change 1.2: Use constant-time token comparison**
```python
# CURRENT:
def verify_access_token(job, token):
    if not token:
        return False
    return token == job.access_token

# FIXED:
from hmac import compare_digest

def verify_access_token(job, token):
    if not token:
        return False
    return compare_digest(str(token or ""), str(job.access_token or ""))
```

**Change 1.3: Fix path traversal vulnerability**
```python
# CURRENT:
file_path = output_file.storage_path
if not os.path.isabs(file_path):
    file_path = os.path.join(settings.MEDIA_ROOT, file_path)

# FIXED:
import pathlib
file_path = output_file.storage_path
if not os.path.isabs(file_path):
    file_path = os.path.join(settings.MEDIA_ROOT, file_path)

# Normalize and verify it's within MEDIA_ROOT
file_path = os.path.abspath(file_path)
media_root = os.path.abspath(settings.MEDIA_ROOT)
if not file_path.startswith(media_root + os.sep):
    return Response(
        {"error": "Invalid file path."},
        status=status.HTTP_403_FORBIDDEN,
    )
```

**Change 1.4: Fix file handle cleanup**
```python
# CURRENT:
response = FileResponse(open(file_path, "rb"))
response["Content-Type"] = output_file.mime_type
response["Content-Disposition"] = f'attachment; filename="{output_file.original_name}"'
return response

# FIXED:
try:
    file_obj = open(file_path, "rb")
    response = FileResponse(
        file_obj,
        content_type=output_file.mime_type,
        as_attachment=True,
        filename=output_file.original_name
    )
    return response
except FileNotFoundError:
    return Response(
        {"error": "File not found on server."},
        status=status.HTTP_404_NOT_FOUND,
    )
```

**Change 1.5: Add cache control headers**
```python
# In all API responses, add:
response['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
response['Pragma'] = 'no-cache'
response['Expires'] = '0'
```

---

### File 2: `jobs/serializers.py`

**Change 2.1: Create separate serializers for different responses**
```python
# Add new serializer for POST response (includes token):
class JobCreateResponseSerializer(serializers.ModelSerializer):
    ai_model_name = serializers.CharField(source="ai_model.name", read_only=True)
    status_url = serializers.SerializerMethodField()
    
    class Meta:
        model = Job
        fields = [
            "id",
            "status",
            "access_token",  # OK here - POST response only
            "expires_at",
            "status_url",
            "created_at",
        ]
    
    def get_status_url(self, obj):
        return f"/api/jobs/{obj.id}/?token={obj.access_token}"

# Keep existing JobSerializer but REMOVE access_token:
class JobSerializer(serializers.ModelSerializer):
    ai_model_name = serializers.CharField(source="ai_model.name", read_only=True)
    display_output_name = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = [
            "id",
            "ai_model",
            "ai_model_name",
            "status",
            # "access_token",  # ← REMOVED
            "input_filename",
            "output_filename",
            "display_output_name",
            "parameters_json",
            "error_message",
            "queue_name",
            "processing_time_ms",
            "started_at",
            "completed_at",
            "finished_at",
            "expires_at",
            "download_url",
            "created_at",
            "updated_at",
        ]
```

**Change 2.2: Update views.py to use correct serializer**
```python
# In jobs_collection POST:
response_serializer = JobCreateResponseSerializer(job)  # Changed from JobSerializer

# In job_detail GET:
serializer = JobSerializer(job)  # Still uses JobSerializer (no token)
```

**Change 2.3: Strip EXIF before validation**
```python
def create(self, validated_data):
    ai_model = AIModel.objects.get(id=validated_data["ai_model_id"])
    uploaded_file = validated_data["file"]

    # Read file and strip EXIF FIRST
    uploaded_file.seek(0)
    original_bytes = uploaded_file.read()
    
    try:
        clean_bytes = strip_exif(original_bytes)
    except Exception as e:
        raise serializers.ValidationError(f"Failed to process image: {str(e)}")
    
    # Then validate the cleaned bytes
    try:
        validate_uploaded_image_bytes(clean_bytes, uploaded_file.name)
    except Exception as e:
        raise serializers.ValidationError(str(e))
    
    # Rest of the code...
```

---

### File 3: `jobs/validators.py`

**Change 3.1: Add decompression bomb protection**
```python
from PIL import Image

# At module level:
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB
ALLOWED_MIME_TYPES = ["image/jpeg", "image/png"]
ALLOWED_EXTENSIONS = [".jpg", ".jpeg", ".png"]
MAX_RESOLUTION = 8192
MAX_IMAGE_PIXELS = 20000 * 20000  # Prevent decompression bombs

def validate_uploaded_image(file) -> None:
    # Set decompression bomb limit BEFORE opening image
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    
    # ... rest of validation ...
```

**Change 3.2: Handle PIL exceptions specifically**
```python
from PIL.Image import UnidentifiedImageError, DecompressionBombError

def validate_uploaded_image(file) -> None:
    # ... size and MIME checks ...
    
    try:
        file.seek(0)
        with Image.open(file) as image:
            # Single image object usage
            width, height = image.size
            
            # All checks on same object
            if width > MAX_RESOLUTION or height > MAX_RESOLUTION:
                raise ValidationError(
                    f"Image resolution too large. Max {MAX_RESOLUTION}x{MAX_RESOLUTION}."
                )
            
            # Verify image is valid
            image.verify()
        
        file.seek(0)
        
    except DecompressionBombError:
        raise ValidationError("Image dimensions too large (possible decompression bomb)")
    except UnidentifiedImageError:
        raise ValidationError("File is not a valid image")
    except ValidationError:
        raise
    except Exception as e:
        raise ValidationError(f"Invalid image: {str(e)}")
```

**Change 3.3: Add size limit validation after loading**
```python
def validate_uploaded_image(file) -> None:
    # ... existing checks ...
    
    try:
        file.seek(0)
        with Image.open(file) as image:
            width, height = image.size
            
            # Check dimensions BEFORE verify
            if width > MAX_RESOLUTION or height > MAX_RESOLUTION:
                raise ValidationError(...)
            
            # Get size in bytes estimate
            image_bytes = width * height * 4  # Rough estimate
            if image_bytes > MAX_FILE_SIZE:
                raise ValidationError("Image data too large")
            
            image.verify()
        
        file.seek(0)
```

---

### File 4: `jobs/services.py`

**Change 4.1: Add cancel check at start of process_job**
```python
def process_job(job_id: int):
    job = Job.objects.get(id=job_id)
    
    # ← ADD THIS CHECK
    job.refresh_from_db()
    if job.status != Job.Status.QUEUED:
        raise Exception(
            f"Job {job.id} cannot be processed. "
            f"Current status: {job.status} (expected: queued)"
        )
    
    started_time = time.time()
    try:
        # Mark job as processing
        job.status = Job.Status.PROCESSING
        # ... rest of code ...
```

**Change 4.2: Validate GPU output before saving**
```python
enhanced_bytes = gpu_client.send_image_to_gpu(input_path)

# ← ADD VALIDATION
try:
    # Validate output is an image
    from PIL import Image
    import io
    
    Image.MAX_IMAGE_PIXELS = 20000 * 20000
    test_image = Image.open(io.BytesIO(enhanced_bytes))
    test_image.verify()
    
    # Check output size
    if len(enhanced_bytes) > MAX_OUTPUT_SIZE:
        raise ValueError(f"Output image too large: {len(enhanced_bytes)} bytes")
    
except Exception as e:
    raise GPUServiceError(f"Invalid GPU output: {str(e)}")

# Now safe to save
with open(output_path, "wb") as f:
    f.write(enhanced_bytes)
```

**Change 4.3: Delete input file on error too**
```python
except GPUServiceError as e:
    # ... error handling ...
    
    # ← ADD FILE CLEANUP
    try:
        if os.path.exists(input_path):
            os.remove(input_path)
    except Exception as cleanup_err:
        logger.warning(f"Failed to delete input file after GPU error: {cleanup_err}")
    
    job.status = Job.Status.FAILED
    # ... rest of error handling ...
```

**Change 4.4: Refresh job status before marking completed**
```python
# Calculate processing time
finished_time = time.time()
processing_time_ms = int((finished_time - started_time) * 1000)

# Refresh to make sure job wasn't cancelled
job.refresh_from_db()
if job.status == Job.Status.CANCELLED:
    # Don't mark as completed if cancelled
    logger.info(f"Job {job.id} was cancelled during processing")
    return f"Job {job.id} processing completed but job was cancelled"

# Mark job as completed
job.output_filename = output_relative_path
job.status = Job.Status.COMPLETED
job.completed_at = timezone.now()
job.processing_time_ms = processing_time_ms
job.save(...)
```

---

### File 5: `jobs/tasks.py`

**Change 5.1: Only retry temporary errors**
```python
@shared_task(
    name="jobs.tasks.process_job_task",
    bind=True,
    queue="processing",
    max_retries=3,
    default_retry_delay=60,
)
def process_job_task(self, job_id: int):
    """Process a job with retries."""
    try:
        job = Job.objects.get(id=job_id)
    except Job.DoesNotExist:
        return f"Job {job_id} does not exist."

    if job.status != Job.Status.QUEUED:
        return f"Job {job_id} is not in a queued state (current: {job.status})."

    try:
        return process_job(job.id)
    except GPUServiceError as exc:
        # Only retry GPU errors (temporary)
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=60 * (2 ** self.request.retries))
        else:
            # Max retries reached
            raise
    except (FileNotFoundError, Exception) as exc:
        # Don't retry other errors - they're permanent
        logger.error(f"Job {job_id} failed permanently: {str(exc)}")
        raise
```

---

### File 6: `config/settings/base.py`

**Change 6.1: Add request size limits**
```python
# File upload limits (after DATABASES section):
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5MB
DATA_UPLOAD_MAX_NUMBER_FIELDS = 100

# Max output size for GPU (in bytes)
MAX_OUTPUT_IMAGE_SIZE = 50 * 1024 * 1024  # 50MB
```

**Change 6.2: Add rate limiting configuration**
```python
# Add DRF throttling (in REST_FRAMEWORK section):
REST_FRAMEWORK = {
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '10/hour',  # 10 uploads per hour per IP
    }
}
```

**Change 6.3: Enforce HTTPS in production**
```python
# In production settings (after existing security settings):
if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
```

**Change 6.4: GPU service should use HTTPS**
```python
# In .env.example and defaults:
GPU_SERVICE_URL = env('GPU_SERVICE_URL', default='https://gpu-service:9000')
```

---

### File 7: `jobs/admin.py`

**Change 7.1: Mask access tokens in admin**
```python
# Add this method to JobAdmin class:
def display_access_token(self, obj):
    """Display masked access token."""
    if obj.access_token:
        masked = obj.access_token[:8] + "..." + obj.access_token[-4:]
        return format_html(
            '<code style="background: #f0f0f0; padding: 2px 6px;">{}</code> (use API)',
            masked
        )
    return "—"

display_access_token.short_description = "Access Token (masked)"

# Update JobAdmin:
readonly_fields = (
    # Remove "access_token" from here
    # Add "display_access_token" instead
)

search_fields = (
    "id", 
    "ai_model__name", 
    "error_message",
    # Remove "access_token" from search
)
```

---

### File 8: `jobs/management/commands/cleanup_expired_files.py`

**Change 8.1: Separate input and output retention**
```python
# At top, add configurable retention:
from django.conf import settings

INPUT_RETENTION_MINUTES = getattr(settings, 'INPUT_FILE_RETENTION_MINUTES', 60)
OUTPUT_RETENTION_MINUTES = getattr(settings, 'OUTPUT_FILE_RETENTION_MINUTES', 1440)  # 24 hours

def handle(self, *args, **kwargs):
    now = timezone.now()
    
    # Input files expire earlier
    input_expiry = now - timedelta(minutes=INPUT_RETENTION_MINUTES)
    input_files = JobFile.objects.filter(
        file_type=JobFile.FileType.INPUT,
        created_at__lt=input_expiry,
        is_deleted=False
    )
    
    # Output files expire later
    output_expiry = now - timedelta(minutes=OUTPUT_RETENTION_MINUTES)
    output_files = JobFile.objects.filter(
        file_type=JobFile.FileType.OUTPUT,
        created_at__lt=output_expiry,
        is_deleted=False
    )
```

---

### File 9: `.env.example`

**Change 9.1: Add all required configuration**
```bash
# ... existing config ...

# File size limits
MAX_FILE_SIZE_MB=5
MAX_OUTPUT_SIZE_MB=50

# File retention (in minutes)
INPUT_FILE_RETENTION_MINUTES=60
OUTPUT_FILE_RETENTION_MINUTES=1440  # 24 hours

# GPU Service (use HTTPS)
GPU_SERVICE_URL=https://gpu-service:9000
GPU_SERVICE_TIMEOUT=300

# CORS (restrict to actual domain)
CORS_ALLOWED_ORIGINS=https://yourdomain.com
CSRF_TRUSTED_ORIGINS=https://yourdomain.com

# HTTPS enforcement
SECURE_SSL_REDIRECT=True

# Rate limiting
RATE_LIMIT_UPLOADS=10/hour

# Logging
LOG_LEVEL=INFO
```

---

## SECTION 5: RATE LIMITING IMPLEMENTATION

Add simple rate limiting to `jobs/views.py`:

```python
from rest_framework.throttling import AnonRateThrottle

class UploadThrottle(AnonRateThrottle):
    """Limit uploads per IP address."""
    scope = 'uploads'
    rate = '10/hour'  # 10 uploads per hour per IP

@api_view(["POST"])
@throttle_classes([UploadThrottle])
def jobs_collection(request):
    # ... existing code ...
```

Or in settings for global rate limiting:

```python
REST_FRAMEWORK = {
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '10/hour',
    }
}
```

---

## SECTION 6: TEST COVERAGE REQUIREMENTS

Create `jobs/tests.py` with tests for:

```python
import pytest
from django.test import TestCase
from rest_framework.test import APIClient

class ImageUploadTests(TestCase):
    def test_reject_oversized_image(self):
        """Test that images >5MB are rejected"""
        
    def test_reject_non_image_file(self):
        """Test that non-image files are rejected"""
        
    def test_reject_decompression_bomb(self):
        """Test that decompression bombs are rejected"""
        
    def test_exif_stripped_from_upload(self):
        """Test that EXIF metadata is removed"""

class AccessTokenTests(TestCase):
    def test_token_generated_on_create(self):
        """Test that unique token is generated"""
        
    def test_token_required_for_detail(self):
        """Test that GET /api/jobs/{id}/ requires token"""
        
    def test_invalid_token_rejected(self):
        """Test that wrong token is rejected"""
        
    def test_token_not_in_detail_response(self):
        """Test that token not returned in GET response"""

class JobCancellationTests(TestCase):
    def test_cancelled_job_not_processed(self):
        """Test that cancelled job doesn't run GPU processing"""
        
    def test_cancel_prevents_completion(self):
        """Test that job stays cancelled even if processing finishes"""

class CleanupTests(TestCase):
    def test_cleanup_deletes_expired_files(self):
        """Test that expired files are deleted"""
        
    def test_cleanup_preserves_metrics(self):
        """Test that JobMetric survives cleanup"""
        
    def test_separate_input_output_retention(self):
        """Test that input and output have different retention times"""

class DownloadTests(TestCase):
    def test_download_requires_token(self):
        """Test that download requires valid token"""
        
    def test_download_completed_only(self):
        """Test that only COMPLETED jobs can be downloaded"""
        
    def test_download_fails_after_expiration(self):
        """Test that expired jobs cannot be downloaded"""
        
    def test_no_path_traversal(self):
        """Test that path traversal attacks are blocked"""
```

---

## SECTION 7: FINAL VERDICT

### ⚠️ NOT PRODUCTION-READY

**Reason:** Critical security vulnerabilities that allow:
- Enumeration of all jobs (privacy breach)
- Token theft from API responses
- Race condition where cancelled jobs still process
- Unrestricted file uploads (DoS)
- Arbitrary file downloads via path traversal
- GPU output blindly trusted and saved

**Estimated Fix Time:** 4-6 weeks of careful development and testing

**Risk if Deployed Now:** CRITICAL - Will experience:
- Data breaches (job enumeration)
- Storage exhaustion (unlimited uploads)
- Privacy violations (all jobs visible)
- Inconsistent job states (cancelled jobs completing)

### Fix Priority:

1. **WEEK 1 (Critical):**
   - Remove public jobs list endpoint
   - Separate access_token from serializer responses
   - Add cancel status check in process_job()
   - Validate GPU output
   - Fix path traversal

2. **WEEK 2 (High):**
   - Add decompression bomb protection
   - Fix timing attack on tokens
   - Implement rate limiting
   - Separate input/output retention
   - Fix Celery retry logic

3. **WEEK 3-4 (Medium):**
   - Add HTTPS enforcement
   - Implement proper tests
   - Mask admin tokens
   - Add cache headers
   - Security audit review

4. **WEEK 5-6 (Hardening):**
   - Penetration testing
   - Performance testing
   - Load testing with rate limits
   - Staging deployment
   - Final security review

---

## FINAL RECOMMENDATIONS

1. **Do not deploy to production** until all CRITICAL and HIGH issues are fixed
2. **Conduct security audit** with external security team before launch
3. **Implement all tests** before considering production-ready
4. **Set up staging environment** that mirrors production exactly
5. **Enable comprehensive logging** for audit trail
6. **Use HTTPS everywhere** (API, GPU service, Redis, Postgres)
7. **Implement API monitoring** to detect suspicious patterns
8. **Set up automated backups** for academic data (JobMetric)
9. **Document security model** clearly for users and admins
10. **Plan incident response** procedure for data breaches

---

**This audit document should be reviewed with your team and used as a roadmap for hardening the backend before any production deployment.**
