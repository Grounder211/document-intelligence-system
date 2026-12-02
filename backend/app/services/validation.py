"""Upload validation. Trust file *content*, not the extension or the client-declared MIME type."""
import io
import os
import re
import zipfile
from dataclasses import dataclass

from app.config import Settings
from app.models import FileKind


class UploadRejected(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code, self.code, self.message = status_code, code, message


_EXT_TO_KIND = {".pdf": FileKind.PDF, ".docx": FileKind.DOCX, ".txt": FileKind.TXT, ".csv": FileKind.CSV}

# Client-declared MIME types we accept per kind. application/octet-stream is common from curl/some browsers.
_ALLOWED_MIME = {
    FileKind.PDF: {"application/pdf", "application/octet-stream"},
    FileKind.DOCX: {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    },
    FileKind.TXT: {"text/plain", "application/octet-stream"},
    FileKind.CSV: {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain",
                   "application/octet-stream"},
}

_CTRL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str
    kind: FileKind
    mime_type: str


def sanitize_filename(name: str | None) -> str:
    base = os.path.basename((name or "").replace("\\", "/"))
    base = _CTRL.sub("", base).strip()
    return base[:255] or "unnamed"


def decode_text(data: bytes) -> str:
    """Decode text uploads. Rejects binary (NUL bytes); falls back to cp1252 for legacy exports."""
    if b"\x00" in data:
        raise ValueError("binary content")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("undecodable text")


def validate_upload(filename: str | None, declared_mime: str | None, data: bytes, settings: Settings) -> ValidatedUpload:
    name = sanitize_filename(filename)
    ext = os.path.splitext(name)[1].lower()
    kind = _EXT_TO_KIND.get(ext)
    if kind is None:
        raise UploadRejected(415, "unsupported_type", f"Unsupported file type '{ext or 'none'}'. Allowed: PDF, DOCX, TXT, CSV.")
    if not data:
        raise UploadRejected(400, "empty_file", "The uploaded file is empty.")
    if len(data) > settings.max_upload_bytes:
        raise UploadRejected(413, "file_too_large", f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB limit.")

    mime = (declared_mime or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in _ALLOWED_MIME[kind]:
        raise UploadRejected(415, "mime_mismatch", f"Declared content type '{mime}' is not valid for a .{kind.value} file.")

    _check_signature(kind, data, settings)
    return ValidatedUpload(filename=name, kind=kind, mime_type=mime)


def _check_signature(kind: FileKind, data: bytes, settings: Settings) -> None:
    if kind is FileKind.PDF:
        if b"%PDF-" not in data[:1024]:
            raise UploadRejected(415, "content_mismatch", "File content is not a PDF.")
    elif kind is FileKind.DOCX:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
                if "word/document.xml" not in names or "[Content_Types].xml" not in names:
                    raise UploadRejected(415, "content_mismatch", "File content is not a DOCX document.")
                if sum(i.file_size for i in z.infolist()) > settings.max_docx_uncompressed_bytes:
                    raise UploadRejected(413, "decompression_limit", "DOCX expands beyond the allowed size.")
        except zipfile.BadZipFile:
            raise UploadRejected(415, "content_mismatch", "File content is not a DOCX document.")
    else:
        try:
            decode_text(data)
        except ValueError:
            raise UploadRejected(415, "content_mismatch", f"File is not valid text for a .{kind.value} file.")
