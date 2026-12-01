"""
Image validation and processing utilities.
"""

import hashlib
import io
import os
import warnings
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
        file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(file)
            width, height = image.size
            image_format = image.format

        expected_content_types = {
            "JPEG": ("image/jpeg", {".jpg", ".jpeg"}),
            "PNG": ("image/png", {".png"}),
        }
        expected = expected_content_types.get(image_format)
        if expected is None or file.content_type != expected[0] or ext.lower() not in expected[1]:
            raise ValidationError("Image content does not match its declared type.")

        max_resolution = getattr(settings, "MAX_RESOLUTION", 8192)
        if width > max_resolution or height > max_resolution:
            raise ValidationError(
                f"Image resolution too large. Max {max_resolution}x{max_resolution}."
            )

        pulse_max_resolution = getattr(settings, "PULSE_MAX_INPUT_RESOLUTION", None)
        if pulse_max_resolution and (
            width > pulse_max_resolution or height > pulse_max_resolution
        ):
            raise ValidationError(
                f"Image dimensions {width}x{height} exceed the PULSE processing "
                f"limit of {pulse_max_resolution}x{pulse_max_resolution} pixels."
            )
        max_pixels = getattr(settings, "MAX_IMAGE_PIXELS", 20000 * 20000)
        if width * height > max_pixels:
            raise ValidationError(
                f"Image pixel count exceeds the configured limit of {max_pixels}."
            )

        image.verify()
        file.seek(0)

    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValidationError("Image dimensions exceed the safe decoding limit.")
    except Exception as e:
        if isinstance(e, ValidationError):
            raise
        raise ValidationError("Invalid image file.") from e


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
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(image_bytes))
            image.load()
        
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
