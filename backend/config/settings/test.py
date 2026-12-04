
from .base import *

DEBUG = False

# PostgreSQL configuration is inherited from base.py.
# Django creates a separate test database automatically.

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "critical-fixes-tests",
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

MEDIA_ROOT = BASE_DIR / "test-media"
