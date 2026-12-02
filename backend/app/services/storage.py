"""Blob storage for original uploads. Local disk now; Supabase Storage can implement the same Protocol."""
import re
from pathlib import Path
from typing import Protocol

_SAFE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class FileStorage(Protocol):
    def save(self, owner_id: str, doc_id: str, data: bytes) -> str: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalFileStorage:
    """Files are stored under <root>/<owner>/<doc_id>.bin. User-supplied filenames never touch the path."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:  # defence in depth against traversal
            raise ValueError("invalid storage key")
        return p

    def save(self, owner_id: str, doc_id: str, data: bytes) -> str:
        if not _SAFE.match(owner_id) or not _SAFE.match(doc_id):
            raise ValueError("invalid owner or document id")
        key = f"{owner_id}/{doc_id}.bin"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)
