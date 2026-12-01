from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.core.files.uploadhandler import FileUploadHandler


class BoundedUploadHandler(FileUploadHandler):
    """Reject multipart requests with aggregate file bytes above the request cap."""

    def __init__(self, request=None):
        super().__init__(request)
        self.received_bytes = 0

    def receive_data_chunk(self, raw_data, start):
        self.received_bytes += len(raw_data)
        if self.received_bytes > settings.MAX_REQUEST_BODY_BYTES:
            raise RequestDataTooBig("Upload request exceeds the configured size limit.")
        return raw_data

    def file_complete(self, file_size):
        return None
