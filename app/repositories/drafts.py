from __future__ import annotations

from typing import Any

from pymongo import ReturnDocument

from app.core.context import current_tenant
from app.models.draft import BidDraft, DraftReview
from app.repositories.mongo import get_db

COLLECTION = "bid_drafts"


def _filter(draft_id: str) -> dict[str, str] | None:
    tenant = current_tenant.get()
    return {"id": draft_id, "tenant": tenant, "company_id": tenant} if tenant else None


def _from_doc(doc: dict[str, Any]) -> BidDraft:
    doc.pop("_id", None)
    doc.pop("tenant", None)
    return BidDraft.model_validate(doc)


async def upsert_draft(draft: BidDraft) -> None:
    query = _filter(draft.id)
    if query is None or draft.company_id != query["tenant"]:
        raise ValueError("draft must be written within its own authenticated tenant")
    doc: dict[str, Any] = draft.model_dump(mode="json")
    doc["tenant"] = query["tenant"]
    # A retry must not overwrite a draft after it has been reviewed.
    await get_db()[COLLECTION].update_one(query, {"$setOnInsert": doc}, upsert=True)


async def get_draft(draft_id: str) -> BidDraft | None:
    query = _filter(draft_id)
    if query is None:
        return None
    doc = await get_db()[COLLECTION].find_one(query)
    return _from_doc(doc) if doc is not None else None


async def save_trace(draft_id: str, trace: list[dict[str, Any]]) -> None:
    query = _filter(draft_id)
    if query is None:
        raise ValueError("trace must be written within an authenticated tenant")
    await get_db()[COLLECTION].update_one(query, {"$set": {"_trace": trace}})


async def get_trace(draft_id: str) -> list[dict[str, Any]] | None:
    query = _filter(draft_id)
    if query is None:
        return None
    doc = await get_db()[COLLECTION].find_one(query, {"_trace": 1})
    return doc.get("_trace", []) if doc is not None else None


async def review_draft(draft_id: str, review: DraftReview) -> BidDraft | None:
    query = _filter(draft_id)
    if query is None:
        return None
    updated = await get_db()[COLLECTION].find_one_and_update(
        {**query, "status": "needs_review"},
        {"$set": {"status": review.decision, "review": review.model_dump(mode="json")}},
        return_document=ReturnDocument.AFTER,
    )
    return _from_doc(updated) if updated is not None else None
