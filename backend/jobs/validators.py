"""
Image validation and processing utilities.
"""

import hashlib
import io
import os
from typing import Tuple

from PIL import Image
from django.conf import settings
from django.core.exceptions import ValidationError


ALLOWED_MIME_TYPES = ["image/jpeg", "image/png"]
ALLOWED_EXTENSIONS = [".jpg", ".jpeg", ".png"]


def validate_uploaded_image(file) -> None:
    """
    Validate an uploaded image file comprehensively.
    
    Checks:
    - File size
    - MIME type
    - File extension
    - Real image validation with Pillow
    - Max resolution
    
    Args:
        file: Django UploadedFile object
        
    Raises:
        ValidationError: If any validation fails
    """
    # Check file size
    max_file_size = getattr(settings, "MAX_FILE_SIZE", 5 * 1024 * 1024)
    if file.size > max_file_size:
        raise ValidationError(f"File too large. Max {max_file_size // (1024 * 1024)}MB allowed.")
    
    # Check MIME type
    if file.content_type not in ALLOWED_MIME_TYPES:
        raise ValidationError(
            f"Invalid MIME type. Allowed: {', '.join(ALLOWED_MIME_TYPES)}"
        )
    
    # Check file extension
    _, ext = os.path.splitext(file.name)
    if ext.lower() not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"Invalid file extension. Allowed: {', '.join(ALLOWED_EXTENSIONS)}"
        )
    
    # Validate it's a real image with Pillow
    try:
        # Reset file pointer
        file.seek(0)
        image = Image.open(file)
        image.verify()
        
        # Get image dimensions
        file.seek(0)
        image = Image.open(file)
        width, height = image.size
        
        # Check max resolution
        max_resolution = getattr(settings, "MAX_RESOLUTION", 8192)
        if width > max_resolution or height > max_resolution:
            raise ValidationError(
                f"Image resolution too large. Max {max_resolution}x{max_resolution}."
            )
        
        # Reset file pointer for later reading
        file.seek(0)
        
    except Exception as e:
        if isinstance(e, ValidationError):
            raise
        raise ValidationError(f"Invalid image file: {str(e)}")


def strip_exif(image_bytes: bytes) -> bytes:
    """
    Remove EXIF metadata from image bytes.
    
    Opens the image, removes all metadata, and returns clean image bytes.
    
    Args:
        image_bytes: Raw image bytes
        
    Returns:
        Image bytes without EXIF metadata
    """
    try:
        image = Image.open(io.BytesIO(image_bytes))
        
        # Create a new image without EXIF data
        data = list(image.getdata())
        image_without_exif = Image.new(image.mode, image.size)
        image_without_exif.putdata(data)
        
        # Save to bytes
        output = io.BytesIO()
        image_format = image.format or "PNG"
        image_without_exif.save(output, format=image_format, optimize=True)
        output.seek(0)
        
        return output.getvalue()
    except Exception as e:
        raise ValueError(f"Failed to strip EXIF metadata: {str(e)}")


def calculate_sha256(file_path: str) -> str:
    """
    Calculate SHA256 hash of a file.
    
    Args:
        file_path: Absolute path to the file
        
    Returns:
        Hexadecimal SHA256 hash
    """
    sha256_hash = hashlib.sha256()
    
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256_hash.update(chunk)
    
    return sha256_hash.hexdigest()


def get_image_dimensions(file_path: str) -> Tuple[int, int]:
    """
    Get image dimensions (width, height).
    
    Args:
        file_path: Absolute path to the image file
        
    Returns:
        Tuple of (width, height)
        
    Raises:
        ValueError: If file is not a valid image
    """
    try:
        with Image.open(file_path) as image:
            return image.size
    except Exception as e:
        raise ValueError(f"Failed to get image dimensions: {str(e)}")
