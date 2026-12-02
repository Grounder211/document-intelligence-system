import logging
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import rate_limited
from app.services.llm import LLMError

log = logging.getLogger("docint.ask")
router = APIRouter(prefix="/api/v1", tags=["ask"])


class AskIn(BaseModel):
    question: str = Field(min_length=1)
    document_ids: list[str] | None = Field(default=None, max_length=100)


class CitationOut(BaseModel):
    ref: int
    document_id: str
    filename: str
    page_number: int
    snippet: str
    similarity: float


class AskOut(BaseModel):
    answer: str
    abstained: bool
    abstain_reason: str | None
    citations: list[CitationOut]
    model: str | None
    usage: dict
    timings_ms: dict
    request_id: str
    method: str


@router.post("/ask", response_model=AskOut)
def ask(body: AskIn, request: Request, owner_id: str = Depends(rate_limited("ask"))):
    state = request.app.state
    question = body.question.strip()
    if not question or len(question) > state.settings.rag_max_question_chars:
        raise HTTPException(422, {"code": "invalid_question",
                                  "message": f"Question must be 1-{state.settings.rag_max_question_chars} characters."})
    try:
        result = state.rag.answer(owner_id, question, body.document_ids, request_id=request.state.request_id)
    except LLMError as exc:
        log.warning("llm_error request_id=%s code=%s", request.state.request_id, exc)  # code only, never prompt text
        raise HTTPException(503, {"code": "llm_unavailable", "message": "The language model is currently unavailable."})
    return AskOut(
        answer=result.answer, abstained=result.abstained, abstain_reason=result.abstain_reason,
        citations=[CitationOut(**asdict(c)) for c in result.citations], model=result.model,
        usage=result.usage, timings_ms={k: round(v, 1) for k, v in result.timings_ms.items()},
        request_id=request.state.request_id, method=result.method,
    )
