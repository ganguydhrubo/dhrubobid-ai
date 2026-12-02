from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field

from agent.executor import run_drafting_agent
from app.api.deps import ensure_own_company, get_current_user, require_admin, require_writer
from app.api.routers.tenders import ensure_tender_document
from app.core.exceptions import NotFoundError
from app.core.rate_limit import enforce_actor_limit
from app.models.draft import BidDraft, DraftReview, ReviewDecision
from app.models.user import User
from app.repositories.audit import fire_and_forget
from app.repositories.drafts import get_draft, get_trace, review_draft
from app.services.demo_quota import consume_draft_quota, refund_draft_quota

router = APIRouter(prefix="/drafts", tags=["drafts"])

_REVIEW_NOTICE = "Decision support only. Human review is required. This API never submits bids."
DraftId = Annotated[str, Path(min_length=1, max_length=150)]


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: str | None = Field(default=None, min_length=1, max_length=150)
    tender_id: str = Field(min_length=1, max_length=150)


class DraftResponse(BidDraft):
    notice: str = _REVIEW_NOTICE


class DraftReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ReviewDecision
    note: str | None = Field(default=None, max_length=2000)


async def _run(req: DraftRequest, user: User, *, auto_index: bool) -> DraftResponse:
    company_id = req.company_id if req.company_id is not None else user.company_id
    ensure_own_company(company_id, user)
    await enforce_actor_limit("ai", user.company_id, 12, 3600)
    charged_day = await consume_draft_quota(user)
    try:
        # A public demo must never force a write into the shared corpus.
        if auto_index and not user.is_demo:
            await ensure_tender_document(req.tender_id)
        draft = await run_drafting_agent(company_id=company_id, tender_id=req.tender_id)
    except Exception:
        # A failed run shouldn't burn one of the demo's few daily drafts.
        if charged_day is not None:
            await refund_draft_quota(user, charged_day)
        raise
    fire_and_forget(
        "drafts.run",
        {"company_id": company_id, "tender_id": req.tender_id, "draft_id": draft.id},
    )
    return DraftResponse(**draft.model_dump())


@router.post("/generate", response_model=DraftResponse, status_code=201)
async def generate_draft(req: DraftRequest, user: User = Depends(require_writer)) -> DraftResponse:
    """Run the actual citation, gap analysis, drafting and checking pipeline."""
    return await _run(req, user, auto_index=True)


@router.post("/run", response_model=DraftResponse, status_code=201, deprecated=True)
async def run_draft(req: DraftRequest, user: User = Depends(require_writer)) -> DraftResponse:
    """Compatibility path for already-indexed documents."""
    return await _run(req, user, auto_index=False)


@router.get("/{draft_id}", response_model=DraftResponse)
async def get_draft_endpoint(
    draft_id: DraftId,
    _: User = Depends(get_current_user),
) -> DraftResponse:
    draft = await get_draft(draft_id)
    if draft is None:
        raise NotFoundError("draft not found")
    return DraftResponse(**draft.model_dump())


@router.get("/{draft_id}/trace")
async def get_draft_trace(
    draft_id: DraftId,
    _: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    trace = await get_trace(draft_id)
    if trace is None:
        raise NotFoundError("draft not found")
    return trace


@router.post("/{draft_id}/review", response_model=DraftResponse)
async def record_draft_review(
    draft_id: DraftId, request: DraftReviewRequest, user: User = Depends(require_admin)
) -> DraftResponse:
    """Record a human admin's approval or rejection. Approval does not submit a bid."""
    draft = await review_draft(
        draft_id, DraftReview(decision=request.decision, reviewer_id=user.id, note=request.note)
    )
    if draft is None:
        if await get_draft(draft_id) is None:
            raise NotFoundError("draft not found")
        raise HTTPException(status_code=409, detail="Draft has already been reviewed")
    fire_and_forget("drafts.review", {"draft_id": draft.id, "decision": request.decision})
    return DraftResponse(**draft.model_dump())
