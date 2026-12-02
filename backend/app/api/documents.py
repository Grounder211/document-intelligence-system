import hashlib
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, UploadFile, Response
from pydantic import BaseModel

from app.api.deps import current_user, rate_limited
from app.models import DocumentRecord
from app.repositories.documents import DuplicateDocument
from app.services.pipeline import process_document
from app.services.validation import UploadRejected, validate_upload

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: str
    filename: str
    kind: str
    mime_type: str
    size_bytes: int
    status: str
    detected_type: str | None
    page_count: int | None
    error_code: str | None
    error_message: str | None
    warnings: list[str]
    metadata: dict
    created_at: str
    updated_at: str
    duplicate: bool = False

    @classmethod
    def of(cls, d: DocumentRecord, duplicate: bool = False) -> "DocumentOut":
        return cls(
            id=d.id, filename=d.filename, kind=d.kind.value, mime_type=d.mime_type, size_bytes=d.size_bytes,
            status=d.status.value, detected_type=d.detected_type, page_count=d.page_count,
            error_code=d.error_code, error_message=d.error_message, warnings=d.warnings,
            metadata=d.metadata, created_at=d.created_at, updated_at=d.updated_at, duplicate=duplicate,
        )


class PageOut(BaseModel):
    page_number: int
    method: str
    text: str


def _not_found() -> HTTPException:
    # 404 (not 403) for other tenants' documents: don't reveal that the id exists.
    return HTTPException(404, {"code": "not_found", "message": "Document not found."})


@router.post("", response_model=DocumentOut, status_code=202)
async def upload_document(
    request: Request, background: BackgroundTasks, response: Response,
    file: UploadFile = File(...), owner_id: str = Depends(rate_limited("upload")),
):
    state = request.app.state
    data = await file.read(state.settings.max_upload_bytes + 1)  # never buffer more than limit+1
    try:
        valid = validate_upload(file.filename, file.content_type, data, state.settings)
    except UploadRejected as exc:
        raise HTTPException(exc.status_code, {"code": exc.code, "message": exc.message})

    digest = hashlib.sha256(data).hexdigest()
    if len(state.repo.list(owner_id)) >= state.settings.max_documents_per_owner and not state.repo.find_by_hash(owner_id, digest):
        raise HTTPException(409, {"code": "quota_exceeded", "message": "Document limit reached. Delete some documents first."})
    existing = state.repo.find_by_hash(owner_id, digest)
    if existing:  # same owner + same bytes: don't store or process twice
        response.status_code = 200
        return DocumentOut.of(existing, duplicate=True)

    doc_id = uuid.uuid4().hex
    key = state.storage.save(owner_id, doc_id, data)
    record = DocumentRecord(id=doc_id, owner_id=owner_id, filename=valid.filename, kind=valid.kind,
                            mime_type=valid.mime_type, size_bytes=len(data), sha256=digest, storage_key=key)
    try:
        state.repo.create(record)
    except DuplicateDocument:  # lost a race with a concurrent identical upload
        state.storage.delete(key)
        response.status_code = 200
        return DocumentOut.of(state.repo.find_by_hash(owner_id, digest), duplicate=True)

    background.add_task(
        process_document, doc_id, owner_id, repo=state.repo, storage=state.storage,
        settings=state.settings, embedder=state.embedder, ocr=state.ocr, request_id=request.state.request_id,
    )
    return DocumentOut.of(record)


@router.get("", response_model=list[DocumentOut])
def list_documents(request: Request, owner_id: str = Depends(current_user)):
    return [DocumentOut.of(d) for d in request.app.state.repo.list(owner_id)]


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: str, request: Request, owner_id: str = Depends(current_user)):
    doc = request.app.state.repo.get(owner_id, doc_id)
    if doc is None:
        raise _not_found()
    return DocumentOut.of(doc)


@router.get("/{doc_id}/pages", response_model=list[PageOut])
def get_pages(doc_id: str, request: Request, owner_id: str = Depends(current_user)):
    state = request.app.state
    if state.repo.get(owner_id, doc_id) is None:
        raise _not_found()
    return [PageOut(page_number=p.page_number, method=p.method, text=p.text) for p in state.repo.get_pages(owner_id, doc_id)]


@router.delete("/{doc_id}", status_code=204)
def delete_document(doc_id: str, request: Request, owner_id: str = Depends(current_user)):
    state = request.app.state
    doc = state.repo.delete(owner_id, doc_id)
    if doc is None:
        raise _not_found()
    state.storage.delete(doc.storage_key)
    return Response(status_code=204)
