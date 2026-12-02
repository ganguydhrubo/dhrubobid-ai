"""Shared fixed-window quotas for HTTP clients and authenticated actors."""

from __future__ import annotations

import hmac
import logging
import time
from datetime import UTC, datetime

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.settings import settings
from app.repositories.mongo import get_db

logger = logging.getLogger(__name__)
COLLECTION = "http_rate_limits"


async def ensure_rate_limit_index() -> None:
    await get_db()[COLLECTION].create_index("expires_at", expireAfterSeconds=0)


async def charge_limit(category: str, identifier: str, maximum: int, seconds: int) -> int:
    """Return delay before retry, or zero if allowed. Never store raw client identifiers."""
    now = int(time.time())
    window = now // seconds
    digest = hmac.digest(settings.secret_key.encode(), identifier.encode(), "sha256").hex()
    key = f"{category}:{digest}:{window}"
    coll = get_db()[COLLECTION]
    update = {
        "$inc": {"hits": 1},
        "$setOnInsert": {"expires_at": datetime.fromtimestamp((window + 2) * seconds, tz=UTC)},
    }
    try:
        row = await coll.find_one_and_update(
            {"_id": key}, update, upsert=True, return_document=ReturnDocument.AFTER
        )
    except DuplicateKeyError:
        # Another worker won the first upsert for this window.
        row = await coll.find_one_and_update(
            {"_id": key}, update, return_document=ReturnDocument.AFTER
        )
    return seconds - now % seconds if row is None or row["hits"] > maximum else 0


def classify(method: str, path: str) -> tuple[str, int, int] | None:
    path = path.removeprefix("/api/v1").rstrip("/") or "/"
    if method == "OPTIONS" or path in {"/health", "/health/ready"}:
        return None
    if method == "POST":
        if path in {"/auth/login", "/auth/demo"}:
            return ("auth", 12, 60)
        if path == "/companies/register":
            return ("register", 5, 3600)
        if path in {"/tenders/ingest", "/awards/ingest"}:
            return ("ingest", 5, 3600)
        if path.startswith(("/drafts/", "/matches/", "/tenders/")):
            return ("compute", 30, 60)
    return ("api", 180, 60)


async def enforce_actor_limit(category: str, identifier: str, maximum: int, seconds: int) -> None:
    if not settings.rate_limit_enabled:
        return
    try:
        cooldown = await charge_limit(category, identifier, maximum, seconds)
    except PyMongoError:
        raise HTTPException(status_code=503, detail="Rate limit service unavailable") from None
    if cooldown:
        raise HTTPException(
            status_code=429, detail="Request limit reached", headers={"Retry-After": str(cooldown)}
        )


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not settings.rate_limit_enabled:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        rule = classify(request.method, request.url.path)
        if rule is None:
            await self.app(scope, receive, send)
            return

        category, maximum, seconds = rule
        host = request.client.host if request.client else "unknown"
        try:
            cooldown = await charge_limit("ip-" + category, host, maximum, seconds)
        except PyMongoError:
            logger.warning("Rate limiter datastore unavailable")
            response = JSONResponse(
                {
                    "detail": "Rate limit service unavailable",
                },
                status_code=503,
                headers={"Retry-After": "10"},
            )
            await response(scope, receive, send)
            return
        if cooldown:
            response = JSONResponse(
                {"detail": "Request limit reached"},
                status_code=429,
                headers={"Retry-After": str(cooldown)},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
