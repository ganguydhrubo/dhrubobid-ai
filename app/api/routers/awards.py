from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user, require_platform_operator
from app.core.rate_limit import enforce_actor_limit
from app.ingestion.scheduler import ingest_awards_pipeline
from app.models.award import Award, AwardPublic
from app.models.user import User
from app.repositories.audit import fire_and_forget
from app.repositories.awards import list_awards

router = APIRouter(prefix="/awards", tags=["awards"])


@router.post("/ingest", status_code=202)
async def trigger_award_ingest(_: User = Depends(require_platform_operator)) -> dict:
    await enforce_actor_limit("ingest", "platform", 5, 3600)
    count = await ingest_awards_pipeline()
    fire_and_forget("awards.ingest", {"count": count})
    return {"ingested": count}


@router.get("", response_model=list[AwardPublic])
async def list_awards_endpoint(
    cpv: str | None = Query(default=None, max_length=20),
    authority: str | None = Query(default=None, max_length=200),
    supplier: str | None = Query(default=None, max_length=200),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    _: User = Depends(get_current_user),
) -> list[Award]:
    return await list_awards(
        cpv=cpv,
        contracting_authority=authority,
        supplier_name=supplier,
        from_date=from_date,
        to_date=to_date,
    )
