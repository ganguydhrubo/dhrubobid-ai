from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user
from app.models.award import PricingStats, SupplierWinRate, TrendSeries
from app.models.user import User
from app.repositories.awards import list_awards
from app.services.analytics import compute_pricing_stats, compute_trends, compute_win_rates

router = APIRouter(prefix="/analytics", tags=["analytics"])

# Stats run in Python over the full filtered set; the default 500 would silently sample.
ANALYTICS_LIMIT = 20_000


@router.get("/pricing", response_model=PricingStats)
async def pricing_stats(
    cpv: str | None = Query(default=None, max_length=20),
    from_date: datetime | None = Query(default=None, alias="from"),
    to_date: datetime | None = Query(default=None, alias="to"),
    currency: str | None = Query(default=None, pattern=r"^[A-Z]{3}$"),
    _: User = Depends(get_current_user),
) -> PricingStats:
    awards = await list_awards(cpv=cpv, from_date=from_date, to_date=to_date, limit=ANALYTICS_LIMIT)
    return compute_pricing_stats(awards, cpv=cpv, currency=currency)


@router.get("/win-rates", response_model=list[SupplierWinRate])
async def win_rates(
    cpv: str | None = Query(default=None, max_length=20),
    authority: str | None = Query(default=None, max_length=200),
    from_date: datetime | None = Query(default=None, alias="from"),
    to_date: datetime | None = Query(default=None, alias="to"),
    top_n: int | None = Query(default=None, ge=1, le=100),
    currency: str | None = Query(default=None, pattern=r"^[A-Z]{3}$"),
    _: User = Depends(get_current_user),
) -> list[SupplierWinRate]:
    awards = await list_awards(
        cpv=cpv,
        contracting_authority=authority,
        from_date=from_date,
        to_date=to_date,
        limit=ANALYTICS_LIMIT,
    )
    return compute_win_rates(awards, top_n=top_n, currency=currency)


@router.get("/trends", response_model=TrendSeries)
async def trends(
    cpv: str | None = Query(default=None, max_length=20),
    authority: str | None = Query(default=None, max_length=200),
    interval: Literal["month", "quarter", "year"] = Query(default="month"),
    from_date: datetime | None = Query(default=None, alias="from"),
    to_date: datetime | None = Query(default=None, alias="to"),
    currency: str | None = Query(default=None, pattern=r"^[A-Z]{3}$"),
    _: User = Depends(get_current_user),
) -> TrendSeries:
    awards = await list_awards(
        cpv=cpv,
        contracting_authority=authority,
        from_date=from_date,
        to_date=to_date,
        limit=ANALYTICS_LIMIT,
    )
    return compute_trends(awards, interval=interval, currency=currency)
