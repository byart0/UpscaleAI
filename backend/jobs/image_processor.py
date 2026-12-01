import hashlib
import io
import os
import warnings

import numpy as np
import onnxruntime as ort
from django.conf import settings
from PIL import Image, UnidentifiedImageError


MODEL_SHA256 = "66c8905a7671901623a1f74333a259c39e4b6238069b1fc2c64036672d8421fc"


class ImageProcessingError(Exception):
    """Raised when image processing cannot be completed."""


class ImageProcessor:
    """CPU-only PULSE Fast 2x image processor."""

    def __init__(
        self,
        model_path=None,
        max_input_resolution=None,
        intra_op_num_threads=None,
        inter_op_num_threads=None,
    ):
        self.model_path = os.fspath(
            model_path if model_path is not None else settings.PULSE_MODEL_PATH
        )
        self.max_input_resolution = (
            max_input_resolution
            if max_input_resolution is not None
            else settings.PULSE_MAX_INPUT_RESOLUTION
        )
        self.intra_op_num_threads = (
            intra_op_num_threads
            if intra_op_num_threads is not None
            else settings.PULSE_INTRA_OP_NUM_THREADS
        )
        self.inter_op_num_threads = (
            inter_op_num_threads
            if inter_op_num_threads is not None
            else settings.PULSE_INTER_OP_NUM_THREADS
        )
        self._session = None

    def _load_session(self):
        if self._session is not None:
            return self._session

        try:
            with open(self.model_path, "rb") as model_file:
                model_hash = hashlib.file_digest(model_file, "sha256").hexdigest()
        except FileNotFoundError as exc:
            raise ImageProcessingError(
                f"PULSE model file was not found: {self.model_path}"
            ) from exc
        except OSError as exc:
            raise ImageProcessingError(
                f"PULSE model file could not be read: {self.model_path}: {exc}"
            ) from exc

        if model_hash != MODEL_SHA256:
            raise ImageProcessingError(
                "PULSE model SHA-256 checksum mismatch; refusing to load the model."
            )

        options = ort.SessionOptions()
        options.intra_op_num_threads = self.intra_op_num_threads
        options.inter_op_num_threads = self.inter_op_num_threads

        try:
            session = ort.InferenceSession(
                self.model_path,
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise ImageProcessingError(
                f"PULSE ONNX model could not be loaded: {exc}"
            ) from exc

        providers = session.get_providers()
        if providers != ["CPUExecutionProvider"]:
            raise ImageProcessingError(
                f"Expected CPUExecutionProvider only, got {providers!r}."
            )

        self._session = session
        return session

    def process_image(self, input_path: str) -> bytes:
        max_input_resolution = int(self.max_input_resolution)
        if max_input_resolution < 1:
            raise ImageProcessingError(
                "PULSE_MAX_INPUT_RESOLUTION must be greater than or equal to 1."
            )

        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(input_path) as source:
                    width, height = source.size
                    if width > max_input_resolution or height > max_input_resolution:
                        raise ImageProcessingError(
                            "Image dimensions "
                            f"{width}x{height} exceed the PULSE processing limit "
                            f"of {max_input_resolution}x{max_input_resolution} pixels."
                        )
                    image = source.convert("RGB")
                    image.load()
        except ImageProcessingError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ImageProcessingError(
                f"Input image exceeds the safe pixel limit: {exc}"
            ) from exc
        except (UnidentifiedImageError, OSError) as exc:
            raise ImageProcessingError(f"Invalid input image: {exc}") from exc

        input_tensor = np.ascontiguousarray(
            np.asarray(image, dtype=np.float32).transpose(2, 0, 1)[None, ...]
            / 255.0
        )
        session = self._load_session()

        try:
            input_name = session.get_inputs()[0].name
            output_name = session.get_outputs()[0].name
            output_tensor = session.run(
                [output_name],
                {input_name: input_tensor},
            )[0]
        except Exception as exc:
            raise ImageProcessingError(f"PULSE inference failed: {exc}") from exc

        expected_shape = (1, 3, height * 2, width * 2)
        if output_tensor.shape != expected_shape:
            raise ImageProcessingError(
                f"PULSE returned shape {output_tensor.shape}; expected {expected_shape}."
            )
        if not np.isfinite(output_tensor).all():
            raise ImageProcessingError("PULSE returned non-finite pixel values.")

        output_pixels = np.clip(output_tensor[0].transpose(1, 2, 0), 0.0, 1.0)
        output_image = Image.fromarray(np.round(output_pixels * 255).astype(np.uint8))
        output_buffer = io.BytesIO()
        output_image.save(output_buffer, format="PNG", optimize=True)
        output_bytes = output_buffer.getvalue()

        max_output_size = int(settings.MAX_OUTPUT_IMAGE_SIZE)
        if len(output_bytes) > max_output_size:
            raise ImageProcessingError(
                f"Image output too large: {len(output_bytes)} bytes "
                f"(max: {max_output_size})"
            )
        return output_bytes


_image_processor = None
_image_processor_pid = None


def get_image_processor() -> ImageProcessor:
    """Return one lazily initialized processor per Celery worker process."""
    global _image_processor, _image_processor_pid
    process_id = os.getpid()
    if _image_processor is None or _image_processor_pid != process_id:
        _image_processor = ImageProcessor()
        _image_processor_pid = process_id
    return _image_processor
