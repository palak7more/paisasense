"""Reading an uploaded file safely: size limit first, then the real type from its bytes."""

from fastapi import UploadFile

from app.config import MAX_UPLOAD_BYTES
from app.services.bill_reader import ALLOWED_TYPES, sniff_type


async def read_upload(upload: UploadFile | None) -> tuple[bytes, str, str | None]:
    """(bytes, content type, error). Never reads more than the limit plus one byte."""
    if upload is None or not upload.filename:
        return b"", "", "Please choose a file or take a photo."
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return b"", "", f"That file is too big. The limit is {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
    if not data:
        return b"", "", "That file is empty."
    content_type = sniff_type(data)
    if content_type is None:
        return b"", "", f"Only {', '.join(ALLOWED_TYPES.values())} files can be uploaded."
    return data, content_type, None


def safe_filename(name: str) -> str:
    """A tidy file name for display and downloads: no folders, no odd characters."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(c for c in name if c.isalnum() or c in " ._-()").strip(" .")
    return (cleaned or "document")[:150]
