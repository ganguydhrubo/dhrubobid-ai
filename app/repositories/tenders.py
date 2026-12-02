import re
from datetime import UTC, datetime

from pymongo import TEXT

from app.models.tender import Tender, TenderSource, TenderStatus
from app.repositories.mongo import get_db

COLLECTION = "tenders"
_TED_NUMBER = re.compile(r"(?:ted-)?([0-9]{1,7})-([0-9]{4})\Z", re.ASCII)


def _publication_order(tender: Tender) -> int | None:
    if tender.source != TenderSource.TED:
        return None
    match = _TED_NUMBER.fullmatch(tender.external_id or tender.id)
    if match is None:
        return None
    # TED's year and sequence are an official same-day tiebreaker.
    return int(match[2]) * 10_000_000 + int(match[1])


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _publish_order_time(value: datetime) -> int:
    delta = _as_utc(value) - datetime(1970, 1, 1, tzinfo=UTC)
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _from_doc(doc: dict) -> Tender:
    doc["id"] = doc.pop("_id")
    tender = Tender(**doc)
    if tender.status == TenderStatus.OPEN and _as_utc(tender.deadline) <= datetime.now(UTC):
        tender.status = TenderStatus.CLOSED
    return tender


async def get_tender(tender_id: str) -> Tender | None:
    doc = await get_db()[COLLECTION].find_one({"_id": tender_id})
    if doc is None:
        return None
    return _from_doc(doc)


async def get_tenders_by_ids(tender_ids: list[str]) -> dict[str, Tender]:
    if not tender_ids:
        return {}
    cursor = get_db()[COLLECTION].find({"_id": {"$in": tender_ids}})
    found: dict[str, Tender] = {}
    async for doc in cursor:
        tender = _from_doc(doc)
        found[tender.id] = tender
    return found


async def upsert_tender(tender: Tender, vector: dict | None = None) -> Tender:
    """Replace the tender document. Pass `vector` (embedding fields) to keep it in the same write."""
    doc = tender.model_dump()
    doc["_id"] = doc.pop("id")
    if doc.get("budget") is not None:
        doc["budget"] = str(doc["budget"])
    if doc.get("deadline"):
        doc["deadline"] = _as_utc(tender.deadline).isoformat()
        # numeric copy for the vector search filter, which has no ISO-string range
        doc["deadline_ts"] = int(_as_utc(tender.deadline).timestamp())
    if tender.published_at is not None:
        doc["published_at"] = _as_utc(tender.published_at).isoformat()
        doc["published_at_us"] = _publish_order_time(tender.published_at)
        order = _publication_order(tender)
        if order is not None:
            doc["publication_order"] = order
    if vector:
        doc.update(vector)
    await get_db()[COLLECTION].replace_one({"_id": doc["_id"]}, doc, upsert=True)
    return tender


async def list_tenders(
    status: TenderStatus | None = None,
    cpv: str | None = None,
    limit: int = 100,
    search: str | None = None,
    source: TenderSource | None = None,
    country_code: str | None = None,
) -> list[Tender]:
    query: dict = {}
    if search:
        query["$text"] = {"$search": search}
    now = int(datetime.now(UTC).timestamp())
    if status == TenderStatus.OPEN:
        query["status"] = TenderStatus.OPEN.value
        query["deadline_ts"] = {"$gt": now}
    elif status == TenderStatus.CLOSED:
        query["$or"] = [
            {"status": TenderStatus.CLOSED.value},
            {"status": TenderStatus.OPEN.value, "deadline_ts": {"$lte": now}},
        ]
    elif status:
        query["status"] = status.value
    if source is not None:
        query["source"] = source.value
    if country_code:
        query["country_code"] = country_code
    if cpv:
        query["cpv_codes"] = cpv
    cursor = get_db()[COLLECTION].find(query).limit(limit)
    results = []
    async for doc in cursor:
        results.append(_from_doc(doc))
    return results


async def ensure_tender_search_index() -> None:
    await get_db()[COLLECTION].create_index(
        [("status", 1), ("deadline_ts", 1)], name="tender_status_deadline"
    )
    await get_db()[COLLECTION].create_index(
        [("country_code", 1), ("source", 1)], name="tender_country_source"
    )
    await get_db()[COLLECTION].create_index(
        [("source", 1), ("procedure_id", 1), ("published_at_us", 1)], name="tender_revisions"
    )
    await get_db()[COLLECTION].create_index(
        [("title", TEXT), ("description", TEXT)],
        name="tender_keywords",
        default_language="none",
        weights={"title": 8, "description": 1},
    )


async def delete_superseded(tender: Tender) -> list[str]:
    """Remove older notices of the same procedure. Returns the deleted ids."""
    if not tender.procedure_id or tender.published_at is None:
        return []
    published = _publish_order_time(tender.published_at)
    older: list[dict[str, int | dict[str, int]]] = [{"published_at_us": {"$lt": published}}]
    order = _publication_order(tender)
    if order is not None:
        older.append({"published_at_us": published, "publication_order": {"$lt": order}})
    col = get_db()[COLLECTION]
    filt = {
        "source": tender.source,
        "procedure_id": tender.procedure_id,
        "_id": {"$ne": tender.id},
        "$or": older,
    }
    ids = [doc["_id"] async for doc in col.find(filt, {"_id": 1})]
    if ids:
        # Keep all safety predicates in the deletion, even if a record changed concurrently.
        await col.delete_many({"$and": [filt, {"_id": {"$in": ids}}]})
    return ids


async def find_open_tender_ids(filt: dict, limit: int) -> list[str]:
    # status is set at ingest time and goes stale; the deadline is the truth
    now = int(datetime.now(UTC).timestamp())
    query = {"$and": [{"status": TenderStatus.OPEN.value, "deadline_ts": {"$gt": now}}, filt]}
    cursor = get_db()[COLLECTION].find(query, {"_id": 1}).limit(limit)
    return [doc["_id"] async for doc in cursor]
