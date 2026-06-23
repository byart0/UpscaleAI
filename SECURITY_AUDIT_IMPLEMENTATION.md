# Security Audit - Implementation Checklist

## Critical Issues - MUST FIX

### [ ] CRITICAL-1: Remove Public Jobs List Endpoint
**File:** `jobs/views.py`  
**Lines:** 30-45  
**Task:** Remove GET method from jobs_collection  
**Time:** 15 minutes  

```python
# BEFORE:
@api_view(["GET", "POST"])
def jobs_collection(request):
    if request.method == "GET":
        # ... list all jobs ...

# AFTER:
@api_view(["POST"])
def jobs_collection(request):
    # Only POST (create) allowed
```

---

### [ ] CRITICAL-2: Separate Access Token from Responses
**File:** `jobs/serializers.py`  
**Task:** Create JobCreateResponseSerializer vs JobDetailSerializer  
**Time:** 30 minutes  

Checklist:
- [ ] Create `JobCreateResponseSerializer` with token (for POST response)
- [ ] Update `JobSerializer` to remove token field (for GET response)
- [ ] Update `jobs_collection` view to use `JobCreateResponseSerializer`
- [ ] Update `job_detail` view to use `JobSerializer` (no token)
- [ ] Verify token not exposed in any GET endpoints

---

### [ ] CRITICAL-3: Add Cancel Check in process_job()
**File:** `jobs/services.py`  
**Lines:** 29-45  
**Task:** Check job status before processing starts  
**Time:** 15 minutes  

```python
def process_job(job_id: int):
    job = Job.objects.get(id=job_id)
    job.refresh_from_db()
    
    # NEW: Check if cancelled
    if job.status != Job.Status.QUEUED:
        raise Exception(f"Job {job.id} status is {job.status}, expected QUEUED")
```

---

### [ ] CRITICAL-4: Validate GPU Output Before Saving
**File:** `jobs/services.py`  
**Lines:** 64-76  
**Task:** Validate GPU response is actual image  
**Time:** 30 minutes  

Checklist:
- [ ] Import PIL Image
- [ ] Set `Image.MAX_IMAGE_PIXELS` before validation
- [ ] Open enhanced_bytes with PIL to verify it's an image
- [ ] Check output size limits (MAX_OUTPUT_SIZE)
- [ ] Catch and log invalid GPU responses
- [ ] Only save if validation passes

---

### [ ] CRITICAL-5: Fix Path Traversal in Download
**File:** `jobs/views.py`  
**Lines:** 176-180  
**Task:** Verify file path is within MEDIA_ROOT  
**Time:** 20 minutes  

```python
# Add after getting file_path:
file_path = os.path.abspath(file_path)
media_root = os.path.abspath(settings.MEDIA_ROOT)

if not file_path.startswith(media_root + os.sep):
    return Response({"error": "Invalid file path"}, status=403)
```

---

### [ ] CRITICAL-6: Implement Upload Rate Limiting
**File:** `config/settings/base.py`  
**Task:** Add DRF throttling configuration  
**Time:** 20 minutes  

Checklist:
- [ ] Add REST_FRAMEWORK throttle classes
- [ ] Set anon rate to 10/hour
- [ ] Add @throttle_classes decorator to jobs_collection POST
- [ ] Test rate limiting works

---

## High Priority Issues - CRITICAL FOR SECURITY

### [ ] HIGH-1: Add Decompression Bomb Protection
**File:** `jobs/validators.py`  
**Lines:** 47-62  
**Task:** Set Image.MAX_IMAGE_PIXELS before opening  
**Time:** 15 minutes  

```python
# At module level:
MAX_IMAGE_PIXELS = 20000 * 20000  # Set limit

# In validate_uploaded_image:
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
image = Image.open(file)
```

---

### [ ] HIGH-2: Use Constant-Time Token Comparison
**File:** `jobs/views.py`  
**Lines:** 23-28  
**Task:** Replace == with hmac.compare_digest  
**Time:** 10 minutes  

```python
from hmac import compare_digest

def verify_access_token(job, token):
    return compare_digest(str(token or ""), str(job.access_token or ""))
```

---

### [ ] HIGH-3: Handle Specific PIL Exceptions
**File:** `jobs/validators.py`  
**Lines:** 56-62  
**Task:** Catch PIL-specific exceptions  
**Time:** 20 minutes  

```python
from PIL.Image import UnidentifiedImageError, DecompressionBombError

try:
    # validation code
except DecompressionBombError:
    raise ValidationError("Image too large (decompression bomb detected)")
except UnidentifiedImageError:
    raise ValidationError("Not a valid image file")
```

---

### [ ] HIGH-4: Strip EXIF Before Validation
**File:** `jobs/serializers.py`  
**Task:** Reorder: strip EXIF first, validate second  
**Time:** 20 minutes  

Current flow:
1. Read file
2. Validate (on file WITH EXIF)
3. Strip EXIF
4. Save

New flow:
1. Read file
2. Strip EXIF ← FIRST
3. Validate (on stripped bytes)
4. Save

---

### [ ] HIGH-5: Only Retry GPU Errors in Celery
**File:** `jobs/tasks.py`  
**Lines:** 17-23  
**Task:** Don't retry permanent errors  
**Time:** 20 minutes  

```python
try:
    return process_job(job.id)
except GPUServiceError as exc:
    # Retry GPU errors
    raise self.retry(exc=exc, countdown=...)
except (FileNotFoundError, JobStatusException):
    # Don't retry - permanent errors
    raise
```

---

### [ ] HIGH-6: Mask Access Tokens in Admin
**File:** `jobs/admin.py`  
**Task:** Hide full token, show masked version  
**Time:** 20 minutes  

```python
def display_access_token(self, obj):
    if obj.access_token:
        masked = obj.access_token[:8] + "..." + obj.access_token[-4:]
        return format_html('<code>{}</code>', masked)
    return "—"

# Remove "access_token" from:
# - readonly_fields
# - search_fields
```

---

### [ ] HIGH-7: Fix File Handle Cleanup in Download
**File:** `jobs/views.py`  
**Lines:** 182-185  
**Task:** Ensure file is properly closed  
**Time:** 15 minutes  

```python
# Use FileResponse with proper parameters
file_obj = open(file_path, "rb")
response = FileResponse(
    file_obj,
    content_type=output_file.mime_type,
    as_attachment=True,
    filename=output_file.original_name
)
return response
```

---

### [ ] HIGH-8: Delete Input File on GPU Error
**File:** `jobs/services.py`  
**Lines:** 137-150  
**Task:** Clean up input file even on error  
**Time:** 15 minutes  

```python
except GPUServiceError as e:
    # Delete input file on error
    try:
        if os.path.exists(input_path):
            os.remove(input_path)
    except Exception as cleanup_err:
        logger.warning(f"Cleanup failed: {cleanup_err}")
    
    job.status = Job.Status.FAILED
    # ... rest of error handling ...
```

---

### [ ] HIGH-9: Check Job Status Before Completing
**File:** `jobs/services.py`  
**Lines:** 145-165  
**Task:** Prevent completing cancelled jobs  
**Time:** 15 minutes  

```python
# Before marking as COMPLETED:
job.refresh_from_db()
if job.status == Job.Status.CANCELLED:
    logger.info(f"Job {job.id} was cancelled during processing")
    return "Job cancelled during processing"

# Only then mark as COMPLETED
job.status = Job.Status.COMPLETED
```

---

### [ ] HIGH-10: Validate GPU Output Size Limit
**File:** `jobs/services.py`  
**Task:** Check output size before saving  
**Time:** 15 minutes  

```python
# Add to settings:
MAX_OUTPUT_IMAGE_SIZE = 50 * 1024 * 1024  # 50MB

# In services.py:
if len(enhanced_bytes) > MAX_OUTPUT_IMAGE_SIZE:
    raise GPUServiceError(f"Output too large: {len(enhanced_bytes)} bytes")
```

---

## Medium Priority Issues - IMPROVE BEFORE PRODUCTION

### [ ] MEDIUM-1: Separate Input/Output File Retention
**File:** `jobs/management/commands/cleanup_expired_files.py`  
**Task:** Allow different retention times  
**Time:** 30 minutes  

Checklist:
- [ ] Add INPUT_RETENTION_MINUTES setting
- [ ] Add OUTPUT_RETENTION_MINUTES setting (longer)
- [ ] Update cleanup logic to check file type
- [ ] Update tests

---

### [ ] MEDIUM-2: Add Request Size Limits
**File:** `config/settings/base.py`  
**Task:** Add Django upload limits  
**Time:** 10 minutes  

```python
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 100
```

---

### [ ] MEDIUM-3: Add Cache Control Headers
**File:** `jobs/views.py`  
**Task:** Prevent caching of API responses  
**Time:** 20 minutes  

Add to all API responses:
```python
response['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
response['Pragma'] = 'no-cache'
response['Expires'] = '0'
```

---

### [ ] MEDIUM-4: Enforce HTTPS in Production
**File:** `config/settings/base.py`  
**Task:** Add HTTPS redirect  
**Time:** 10 minutes  

```python
if not DEBUG:
    SECURE_SSL_REDIRECT = True
```

---

### [ ] MEDIUM-5: Use HTTPS for GPU Service
**File:** `.env.example`  
**Task:** Change GPU service URL to HTTPS  
**Time:** 10 minutes  

```bash
# BEFORE:
GPU_SERVICE_URL=http://localhost:9000

# AFTER:
GPU_SERVICE_URL=https://gpu-service:9000
```

---

## Testing Requirements

### [ ] Unit Tests
Create `jobs/tests/test_security.py`:
- [ ] Test GET /api/jobs/ returns 403 or empty
- [ ] Test token not in GET responses
- [ ] Test cancelled job not processed
- [ ] Test path traversal prevented
- [ ] Test invalid GPU output rejected
- [ ] Test decompression bomb rejected
- [ ] Test timing attack not possible

**Time:** 3-4 hours

---

### [ ] Integration Tests
- [ ] Test full upload flow with rate limiting
- [ ] Test download with token validation
- [ ] Test cleanup with separate retention
- [ ] Test GPU error recovery
- [ ] Test concurrent processing

**Time:** 2-3 hours

---

### [ ] Security Tests
- [ ] Penetration test file upload
- [ ] Penetration test token handling
- [ ] Penetration test path traversal
- [ ] Rate limit enforcement test
- [ ] Token timing attack test

**Time:** 4-5 hours (hire security team)

---

## Deployment Checklist

### Before Production:

- [ ] All CRITICAL issues fixed and tested
- [ ] All HIGH issues fixed and tested
- [ ] Unit test coverage > 80%
- [ ] Integration tests passing
- [ ] Security audit passed
- [ ] Load testing with rate limits
- [ ] Staging environment mirrors production
- [ ] HTTPS/TLS configured
- [ ] Database backups automated
- [ ] Logging and monitoring set up
- [ ] Incident response plan documented
- [ ] User privacy policy updated
- [ ] Access control/roles defined
- [ ] Admin panel access restricted
- [ ] GPU service hardened
- [ ] Final security review by external team

---

## Timeline Estimate

**Week 1 (Critical):** 8-10 hours
- CRITICAL-1 through CRITICAL-6
- HIGH-1, HIGH-2, HIGH-3

**Week 2 (High Priority):** 6-8 hours
- HIGH-4 through HIGH-10

**Week 3 (Medium Priority):** 3-4 hours
- MEDIUM-1 through MEDIUM-5

**Week 4-5 (Testing):** 8-10 hours
- Unit tests
- Integration tests
- Bug fixes from testing

**Week 6 (Security Review):** 10-15 hours
- External security audit
- Penetration testing
- Fix audit findings

**Total:** 4-6 weeks with professional security review

---

## File-by-File Changes Summary

| File | Changes | Priority | Time |
|------|---------|----------|------|
| views.py | 5 changes | CRITICAL | 1.5h |
| serializers.py | 3 changes | CRITICAL | 1h |
| services.py | 4 changes | CRITICAL | 1h |
| validators.py | 3 changes | HIGH | 1h |
| tasks.py | 1 change | HIGH | 0.5h |
| admin.py | 1 change | HIGH | 0.5h |
| settings/base.py | 4 changes | MEDIUM | 0.5h |
| cleanup_expired_files.py | 1 change | MEDIUM | 0.5h |
| Tests | New file | HIGH | 5h |

**Total Implementation Time:** ~11-12 hours  
**With Testing and Review:** 30-40 hours
