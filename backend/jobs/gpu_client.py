"""
GPU Service Client - Interface for communicating with the GPU inference service.
"""

import logging
from typing import Optional

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class GPUServiceError(Exception):
    """Exception for GPU service communication errors."""
    pass


class GPUServiceClient:
    """Client for communicating with the GPU inference service."""
    
    def __init__(self):
        self.service_url = getattr(settings, "GPU_SERVICE_URL", "http://localhost:9000")
        self.timeout = self.get_positive_int_setting("GPU_SERVICE_TIMEOUT", 300)

    def get_positive_int_setting(self, name, default):
        value = getattr(settings, name, default)
        try:
            value = int(value)
        except (TypeError, ValueError) as exc:
            raise GPUServiceError(f"{name} must be an integer; got {value!r}") from exc

        if value < 1:
            raise GPUServiceError(f"{name} must be greater than or equal to 1; got {value}")

        return value
    
    def send_image_to_gpu(self, input_path: str) -> bytes:
        """
        Send an input image to the GPU inference service and receive enhanced result.
        
        Args:
            input_path: Absolute path to the input image
            
        Returns:
            Enhanced image bytes from the GPU service
            
        Raises:
            GPUServiceError: If the GPU service fails or times out
        """
        try:
            logger.info(f"Sending image to GPU service: {input_path}")
            
            with open(input_path, "rb") as f:
                files = {"image": f}
                
                # Send request to GPU service
                response = requests.post(
                    f"{self.service_url}/process",
                    files=files,
                    timeout=self.timeout,
                )
            
            # Check response status
            if response.status_code != 200:
                error_msg = response.text or f"Status {response.status_code}"
                raise GPUServiceError(f"GPU service error: {error_msg}")
            
            # Return enhanced image bytes
            enhanced_bytes = response.content
            logger.info(f"Received enhanced image from GPU service ({len(enhanced_bytes)} bytes)")
            
            return enhanced_bytes
            
        except requests.Timeout:
            raise GPUServiceError(f"GPU service timeout (>{self.timeout}s)")
        except requests.ConnectionError as e:
            raise GPUServiceError(f"Failed to connect to GPU service: {str(e)}")
        except Exception as e:
            raise GPUServiceError(f"Error communicating with GPU service: {str(e)}")
    
    def health_check(self) -> bool:
        """
        Check if the GPU service is available.
        
        Returns:
            True if service is available, False otherwise
        """
        try:
            response = requests.get(
                f"{self.service_url}/health",
                timeout=5,
            )
            return response.status_code == 200
        except Exception as e:
            logger.error(f"GPU service health check failed: {str(e)}")
            return False


# Singleton instance
_gpu_client = None


def get_gpu_client() -> GPUServiceClient:
    """
    Get the GPU client singleton instance.
    
    Returns:
        GPUServiceClient instance
    """
    global _gpu_client
    if _gpu_client is None:
        _gpu_client = GPUServiceClient()
    return _gpu_client
