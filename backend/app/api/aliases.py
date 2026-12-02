"""Name aliases: map a brand/trading name to the canonical (legal) name used on invoices."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.api.deps import current_user

router = APIRouter(prefix="/api/v1/aliases", tags=["aliases"])


class AliasIn(BaseModel):
    alias: str = Field(min_length=2, max_length=120)
    canonical: str = Field(min_length=2, max_length=120)

    @field_validator("alias", "canonical")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("too short")
        return v


@router.get("")
def list_aliases(request: Request, owner_id: str = Depends(current_user)):
    return [{"alias": a, "canonical": c} for a, c in request.app.state.repo.list_aliases(owner_id).items()]


@router.put("")
def set_alias(body: AliasIn, request: Request, owner_id: str = Depends(current_user)):
    if body.alias.lower() == body.canonical.lower():
        raise HTTPException(422, {"code": "invalid_alias", "message": "Alias and canonical name are the same."})
    rewritten = request.app.state.repo.set_alias(owner_id, body.alias, body.canonical)
    return {"alias": body.alias.lower(), "canonical": body.canonical, "invoices_updated": rewritten}


@router.delete("/{alias}", status_code=204)
def delete_alias(alias: str, request: Request, owner_id: str = Depends(current_user)):
    if not request.app.state.repo.delete_alias(owner_id, alias):
        raise HTTPException(404, {"code": "not_found", "message": "Alias not found."})
