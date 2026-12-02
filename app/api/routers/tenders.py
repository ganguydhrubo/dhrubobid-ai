from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from agent import executor
from app.api.deps import get_current_user, require_member, require_platform_operator
from app.core.exceptions import (
    DocumentParsingError,
    NotFoundError,
    SourceUnavailableError,
    TenderIngestionError,
)
from app.core.rate_limit import enforce_actor_limit
from app.ingestion.doc_parser import download_tender_pdf, parse_pdf_to_chunks
from app.ingestion.india import (
    MAX_INDIAN_BATCH,
    IndianSource,
    IndianTenderRecord,
    fetch_indian_feed,
    normalize_indian_batch,
)
from app.ingestion.scheduler import ingest_pipeline, store_tenders
from app.matching.eligibility import engine
from app.models.draft import GapReport, RequirementChecklist
from app.models.match import EligibilityCheck
from app.models.tender import Tender, TenderSource, TenderStatus
from app.models.user import User
from app.repositories.audit import fire_and_forget
from app.repositories.companies import get_company
from app.repositories.tenders import get_tender, list_tenders
from app.vectorstore.tender_docs import has_tender_docs, upsert_chunks

router = APIRouter(prefix="/tenders", tags=["tenders"])

TenderId = Annotated[str, Path(min_length=1, max_length=150)]


class IndiaImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: IndianSource
    records: list[IndianTenderRecord] = Field(min_length=1, max_length=MAX_INDIAN_BATCH)


class IndiaFeedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: IndianSource | None = None


class IndiaIngestResult(BaseModel):
    source: IndianSource
    status: Literal["ok", "partial", "unavailable", "failed"]
    received: int
    ingested: int


class IndiaFeedResponse(BaseModel):
    results: list[IndiaIngestResult]


class TenderDocumentAnalysis(BaseModel):
    checklist: RequirementChecklist
    gap_report: GapReport


async def _read_tender(tender_id: str) -> Tender:
    result = await get_tender(tender_id)
    if result is None:
        raise NotFoundError("tender not found")
    return result


async def _index_tender_document(tender: Tender) -> int:
    if not tender.raw_doc_uri:
        raise HTTPException(
            status_code=409, detail="This notice does not provide a supported source PDF"
        )
    pdf_bytes = await download_tender_pdf(tender.raw_doc_uri)
    try:
        chunks = await run_in_threadpool(parse_pdf_to_chunks, pdf_bytes, tender.id)
    except Exception as exc:
        raise DocumentParsingError() from exc
    if not chunks:
        raise HTTPException(
            status_code=422, detail="No extractable text was found in the source PDF"
        )
    await upsert_chunks(chunks)
    fire_and_forget("tenders.ingest_doc", {"tender_id": tender.id, "chunks": len(chunks)})
    return len(chunks)


async def ensure_tender_document(tender_id: str) -> None:
    """Index only a stored official tender PDF, never a URL supplied by an API caller."""
    if not await has_tender_docs(tender_id):
        await _index_tender_document(await _read_tender(tender_id))


@router.post("/ingest", status_code=202)
async def trigger_ingest(
    days: int = Query(default=1, ge=1, le=60, description="How many days back to fetch"),
    _: User = Depends(require_platform_operator),
) -> dict:
    """Fetch real notices into the shared catalogue; platform operators only."""
    await enforce_actor_limit("ingest", "platform", 5, 3600)
    count = await ingest_pipeline(since=datetime.now(UTC) - timedelta(days=days))
    fire_and_forget("tenders.ingest", {"count": count, "days": days})
    return {"ingested": count}


async def _store_india_batch(source: IndianSource, records: list[Tender]) -> IndiaIngestResult:
    count = await store_tenders(records)
    return IndiaIngestResult(
        source=source,
        status="ok" if count == len(records) else "partial",
        received=len(records),
        ingested=count,
    )


@router.post("/india/import", response_model=IndiaIngestResult)
async def import_india_tenders(
    payload: IndiaImportRequest, _: User = Depends(require_platform_operator)
) -> IndiaIngestResult:
    """Import records from an authorized GeM or CPPP export (normalized JSON only)."""
    await enforce_actor_limit("india-import", "platform", 12, 3600)
    batch = normalize_indian_batch(payload.source, payload.records)
    result = await _store_india_batch(payload.source, batch)
    fire_and_forget("tenders.india_import", result.model_dump())
    return result


@router.post(
    "/india/ingest",
    response_model=IndiaFeedResponse,
    responses={503: {"model": IndiaFeedResponse, "description": "No requested feed could run"}},
)
async def ingest_india_feeds(
    query: Annotated[IndiaFeedQuery, Query()],
    _: User = Depends(require_platform_operator),
) -> JSONResponse:
    """Fetch only deployment-configured authorized India feeds; omitted source tries both."""
    await enforce_actor_limit("india-feed", "platform", 5, 3600)
    sources: tuple[IndianSource, ...] = (query.source,) if query.source else ("GEM", "CPPP")
    results: list[IndiaIngestResult] = []
    for chosen in sources:
        count = 0
        status: Literal["unavailable", "failed"]
        try:
            batch = await fetch_indian_feed(chosen)
            count = len(batch)
            result = await _store_india_batch(chosen, batch)
        except SourceUnavailableError:
            status = "unavailable"
        except TenderIngestionError:
            status = "failed"
        else:
            results.append(result)
            continue
        results.append(IndiaIngestResult(source=chosen, status=status, received=count, ingested=0))

    response = IndiaFeedResponse(results=results)
    fire_and_forget("tenders.india_ingest", response.model_dump())
    any_completed = any(result.status in {"ok", "partial"} for result in results)
    return JSONResponse(status_code=200 if any_completed else 503, content=response.model_dump())


@router.get("", response_model=list[Tender])
async def list_tenders_endpoint(
    status: TenderStatus | None = Query(default=None),
    cpv: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=100, ge=1, le=500),
    q: str | None = Query(default=None, max_length=150, pattern=r"\S"),
    source: TenderSource | None = Query(default=None),
    country_code: str | None = Query(default=None, pattern=r"^[A-Z]{2}$"),
    _: User = Depends(get_current_user),
) -> list[Tender]:
    return await list_tenders(
        status=status, cpv=cpv, limit=limit, search=q, source=source, country_code=country_code
    )


@router.get("/{tender_id}", response_model=Tender)
async def read_tender(tender_id: TenderId, _: User = Depends(get_current_user)) -> Tender:
    return await _read_tender(tender_id)


@router.post("/{tender_id}/eligibility", response_model=EligibilityCheck)
async def check_eligibility(
    tender_id: TenderId, user: User = Depends(get_current_user)
) -> EligibilityCheck:
    """Apply the configured rules to the authenticated tenant's profile."""
    tender = await _read_tender(tender_id)
    return engine.check(await get_company(user.company_id), tender)


@router.post("/{tender_id}/analyze", response_model=TenderDocumentAnalysis)
async def analyze_document(
    tender_id: TenderId, user: User = Depends(require_member)
) -> TenderDocumentAnalysis:
    """Extract cited requirements and assess gaps against the caller's own company."""
    await enforce_actor_limit("ai", user.company_id, 12, 3600)
    await ensure_tender_document(tender_id)
    checklist, gaps = await executor.analyze_tender_document(user.company_id, tender_id)
    fire_and_forget("tenders.analyze", {"tender_id": tender_id, "company_id": user.company_id})
    return TenderDocumentAnalysis(checklist=checklist, gap_report=gaps)


@router.post("/{tender_id}/ingest-doc", status_code=202)
async def ingest_doc(
    tender_id: TenderId,
    _: User = Depends(require_platform_operator),
) -> dict:
    """Force indexing of an approved official document in the shared corpus."""
    await enforce_actor_limit("ingest-doc", "platform", 30, 3600)
    count = await _index_tender_document(await _read_tender(tender_id))
    return {"tender_id": tender_id, "chunks_ingested": count}
