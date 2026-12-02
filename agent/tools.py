from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field, ValidationError

from agent.prompt import prompt_loader
from app.core.exceptions import RequirementExtractionError
from app.models.company import CompanyProfile
from app.models.draft import (
    BidDraftSection,
    GapItem,
    GapReport,
    ProposalCitation,
    RequirementChecklist,
    RequirementItem,
)
from app.vectorstore.tender_docs import get_all_tender_chunks, query_tender_docs

logger = logging.getLogger(__name__)


# The model sees no company or tender selector. Closures retain the request's
# authenticated company and selected tender, with no process-global output state.
@dataclass
class DraftRun:
    profile: CompanyProfile
    tender_id: str
    llm: Any
    checklist: RequirementChecklist | None = None
    gap_report: GapReport | None = None
    sections: list[BidDraftSection] = field(default_factory=list)
    checked: set[str] = field(default_factory=set)
    assignments: dict[str, set[str]] = field(default_factory=dict)
    extraction_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_MAX_ANALYSIS_CHARS = 800_000
_MAX_BATCH_CHARS = 48_000

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_json(text: str) -> dict[str, Any]:
    """Parse JSON from raw LLM output, stripping markdown fences if present."""
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        data = json.loads(match.group(1))
    else:
        start, end = text.find("{"), text.rfind("}") + 1
        data = json.loads(text[start:end] if start >= 0 and end > start else text)
    if not isinstance(data, dict):
        raise ValueError("Model output must be a JSON object")
    return data


def _check_requirement(item: RequirementItem, profile: CompanyProfile) -> GapItem:
    text_lower = item.text.lower()
    if item.citation.tender_id.startswith(("gem-", "cppp-")) and item.category != "technical":
        # A notice can describe EMD, GST, exemptions, turnover or filing requirements;
        # a company profile does not independently prove any of those.
        return GapItem(
            requirement_id=item.id,
            status="partial",
            note="Human verification against the official Indian notice and supplier evidence is required.",
        )

    if item.category == "technical":
        matched = [t for t in profile.capacity_tags if t.lower() in text_lower]
        if matched:
            return GapItem(
                requirement_id=item.id,
                status="met",
                evidence=f"matched tags: {', '.join(matched)}",
            )
        if profile.capacity_tags:
            return GapItem(
                requirement_id=item.id,
                status="partial",
                note="no matching capacity tag found",
            )
        return GapItem(
            requirement_id=item.id,
            status="unmet",
            note="company has no capacity tags defined",
        )

    if item.category == "financial":
        numbers = re.findall(r"\d[\d,\.]*", item.text)
        for raw in numbers:
            try:
                threshold = Decimal(re.sub(r"[,\s]", "", raw))
                if threshold <= 0:
                    continue
                if profile.annual_turnover >= threshold:
                    return GapItem(
                        requirement_id=item.id,
                        status="met",
                        evidence=f"turnover {profile.annual_turnover} >= {threshold}",
                    )
                if profile.annual_turnover >= threshold * Decimal("0.5"):
                    return GapItem(
                        requirement_id=item.id,
                        status="partial",
                        evidence=f"turnover {profile.annual_turnover} < {threshold}",
                    )
                return GapItem(
                    requirement_id=item.id,
                    status="unmet",
                    evidence=f"turnover {profile.annual_turnover} < {threshold}",
                )
            except (InvalidOperation, ValueError):
                continue
        return GapItem(
            requirement_id=item.id,
            status="partial",
            note="could not parse financial threshold",
        )

    if item.category == "legal":
        flagged = [f for f in profile.exclusion_flags if f.lower() in text_lower]
        if flagged:
            return GapItem(
                requirement_id=item.id,
                status="unmet",
                evidence=f"exclusion flags triggered: {', '.join(flagged)}",
            )
        return GapItem(
            requirement_id=item.id,
            status="met",
            evidence="no exclusion flags triggered",
        )

    # administrative, submission
    return GapItem(
        requirement_id=item.id,
        status="met",
        evidence="standard compliance assumed",
    )


# ---------------------------------------------------------------------------
# Business logic (separated for testability)
# ---------------------------------------------------------------------------


class _ExtractedRequirement(BaseModel):
    # The server assigns IDs; model IDs are never used to index other resources.
    category: str
    text: str = Field(min_length=1, max_length=3000)
    mandatory: bool
    citation: ProposalCitation


def _grounded(locator: str, snippet: str, sources: dict[str, list[str]]) -> bool:
    normalized = " ".join(snippet.split()).casefold()
    return bool(normalized) and any(
        normalized in " ".join(source.split()).casefold() for source in sources.get(locator, [])
    )


def _response_text(response: Any) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"]
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    return ""


def _batches(chunks: list[dict[str, Any]]) -> list[list[tuple[str, str]]]:
    batches: list[list[tuple[str, str]]] = []
    batch: list[tuple[str, str]] = []
    used = 0
    total = sum(len(c["text"]) for c in chunks)
    if total > _MAX_ANALYSIS_CHARS:
        raise RequirementExtractionError("Tender text exceeds the analysis limit")
    for chunk in chunks:
        locator = chunk["metadata"]["locator"]
        text = chunk["text"]
        for start in range(0, len(text), _MAX_BATCH_CHARS // 2):
            portion = text[start : start + _MAX_BATCH_CHARS // 2]
            cost = len(portion) + len(locator) + 16
            if batch and used + cost > _MAX_BATCH_CHARS:
                batches.append(batch)
                batch, used = [], 0
            batch.append((locator, portion))
            used += cost
    if batch:
        batches.append(batch)
    return batches


async def _extract_requirements_logic(tender_id: str, llm: Any = None) -> RequirementChecklist:
    from llm.clients import get_drafting_llm

    chunks = await get_all_tender_chunks(tender_id)
    if not chunks:
        raise RequirementExtractionError(
            f"no document chunks for tender {tender_id}; ingest the document first"
        )
    if llm is None:
        llm = get_drafting_llm()

    items: list[RequirementItem] = []
    seen: set[tuple[str, str, str]] = set()
    template = prompt_loader.load("requirement_extraction")
    for batch in _batches(chunks):
        sources: dict[str, list[str]] = {}
        for locator, text in batch:
            sources.setdefault(locator, []).append(text)
        chunks_text = "\n\n---\n\n".join(f"[{locator}]\n{text}" for locator, text in batch)
        response = await llm.ainvoke(
            [HumanMessage(content=template.format(chunks=chunks_text, tender_id=tender_id))]
        )
        try:
            raw_items = _extract_json(_response_text(response))["items"]
            if not isinstance(raw_items, list):
                raise TypeError("items must be a list")
            for raw in raw_items:
                raw = {**raw, "citation": {**raw.get("citation", {}), "tender_id": tender_id}}
                item = _ExtractedRequirement.model_validate(raw)
                cit = item.citation
                if not _grounded(cit.locator, cit.snippet, sources):
                    raise ValueError("requirement citation did not match the source text")
                key = (item.category, item.text.strip().casefold(), cit.locator)
                if key not in seen:
                    items.append(
                        RequirementItem.model_validate(
                            {**item.model_dump(), "id": f"req-{len(items) + 1:03d}"}
                        )
                    )
                    seen.add(key)
        except (ValueError, TypeError, KeyError, AttributeError, ValidationError) as exc:
            raise RequirementExtractionError(
                "Model returned invalid or ungrounded requirements"
            ) from exc

    return RequirementChecklist(
        tender_id=tender_id,
        items=items,
        prompt_version="requirement_extraction/v1",
    )


def _analyze_gaps_logic(profile: CompanyProfile, checklist: RequirementChecklist) -> GapReport:
    gap_items = [_check_requirement(item, profile) for item in checklist.items]

    total = len(gap_items)
    met = sum(1 for g in gap_items if g.status == "met")
    coverage_ratio = met / total if total > 0 else 0.0

    report = GapReport(
        company_id=profile.id,
        tender_id=checklist.tender_id,
        items=gap_items,
        coverage_ratio=coverage_ratio,
    )
    return report


async def _draft_section_logic(
    run: DraftRun,
    section_title: str,
    requirement_ids: list[str],
) -> BidDraftSection:
    if run.checklist is None or run.gap_report is None:
        raise RequirementExtractionError("Extract requirements and analyze gaps before drafting")
    known_ids = {item.id for item in run.checklist.items}
    if not set(requirement_ids) <= known_ids:
        raise RequirementExtractionError("Unknown requirement ID")
    relevant = [item for item in run.checklist.items if item.id in requirement_ids]
    requirements_text = "\n".join(
        f"- [{item.id}] ({item.category}, {'mandatory' if item.mandatory else 'optional'}): {item.text}"
        for item in relevant
    )

    clauses = await query_tender_docs(run.tender_id, section_title, top_k=5)
    clauses_text = "\n\n".join(f"[{c['metadata']['locator']}]: {c['text'][:400]}" for c in clauses)

    profile = run.profile
    company_caps = (
        f"Capacity tags: {', '.join(profile.capacity_tags)}; Turnover: {profile.annual_turnover}"
    )

    template = prompt_loader.load("draft_section")
    prompt_text = template.format(
        section_title=section_title,
        requirements=requirements_text or "(none specified)",
        clauses=clauses_text or "(no clauses retrieved)",
        company_capabilities=company_caps,
    )

    response = await run.llm.ainvoke([HumanMessage(content=prompt_text)])
    content = _response_text(response)

    try:
        data = _extract_json(content)
    except Exception:
        data = {}

    sources: dict[str, list[str]] = {}
    for clause in clauses:
        sources.setdefault(clause["metadata"]["locator"], []).append(clause["text"][:400])
    raw_citations = data.get("citations", [])
    citations = (
        [
            ProposalCitation(tender_id=run.tender_id, locator=c["locator"], snippet=c["snippet"])
            for c in raw_citations
            if isinstance(c, dict)
            and isinstance(c.get("locator"), str)
            and isinstance(c.get("snippet"), str)
            and _grounded(c["locator"], c["snippet"], sources)
        ]
        if isinstance(raw_citations, list)
        else []
    )

    supplied = data.get("covers_requirements", requirement_ids)
    covers = (
        [i for i in supplied if isinstance(i, str) and i in requirement_ids]
        if isinstance(supplied, list)
        else []
    )
    return BidDraftSection(
        title=section_title,
        content=data["content"] if isinstance(data.get("content"), str) else content,
        citations=citations,
        covers_requirements=covers,
        self_check_status="gaps",
    )


async def _self_check_logic(run: DraftRun, section_title: str) -> dict[str, Any]:
    section = next((s for s in run.sections if s.title == section_title), None)
    if section is None:
        return {"status": "gaps", "missing_requirement_ids": [], "notes": "section not found"}

    # A section is checked against the mandatory requirements it was assigned.
    mandatory_reqs = [
        item
        for item in (run.checklist.items if run.checklist else [])
        if item.mandatory and item.id in run.assignments.get(section_title, set())
    ]
    mandatory_text = "\n".join(f"- [{item.id}]: {item.text}" for item in mandatory_reqs)
    template = prompt_loader.load("self_check")
    prompt_text = template.format(
        section_content=section.content,
        mandatory_requirements=mandatory_text or "(none)",
    )
    response = await run.llm.ainvoke([HumanMessage(content=prompt_text)])
    try:
        result = _extract_json(_response_text(response))
    except (ValueError, TypeError):
        result = {"status": "gaps", "missing_requirement_ids": [], "notes": "Self-check failed"}

    if (
        result.get("status") != "ok"
        or result.get("missing_requirement_ids") != []
        or not section.citations
    ):
        result["status"] = "gaps"
    section.self_check_status = result["status"]
    run.checked.add(section_title)
    return result


class _DraftSectionInput(BaseModel):
    section_title: str = Field(min_length=1, max_length=160, description="Title of the section")
    requirement_ids: list[str] = Field(max_length=250, description="Requirement IDs to cover")


class _RetrieveInput(BaseModel):
    query: str = Field(min_length=1, max_length=500, description="Relevant clause search query")


class _SelfCheckInput(BaseModel):
    section_title: str = Field(
        min_length=1, max_length=160, description="Title of the drafted section to check"
    )


def build_run_tools(run: DraftRun) -> list[BaseTool]:
    @tool
    async def extract_requirements() -> str:
        """Extract structured requirements from this run's tender document. Call first."""
        async with run.extraction_lock:
            if run.checklist is None:
                run.checklist = await _extract_requirements_logic(run.tender_id, run.llm)
            return run.checklist.model_dump_json()

    @tool
    async def analyze_gaps() -> str:
        """Check this company's capabilities against the extracted requirements."""
        if run.checklist is None:
            raise RequirementExtractionError("Extract requirements before analyzing gaps")
        if run.gap_report is None:
            run.gap_report = _analyze_gaps_logic(run.profile, run.checklist)
        return run.gap_report.model_dump_json()

    @tool(args_schema=_RetrieveInput)
    async def retrieve_clauses(query: str) -> str:
        """Find relevant cited clauses in the current tender document."""
        results = await query_tender_docs(run.tender_id, query, top_k=5)
        citations = [
            ProposalCitation(
                tender_id=run.tender_id,
                locator=r["metadata"].get("locator", f"p.{i + 1}"),
                snippet=r["text"][:300],
            )
            for i, r in enumerate(results)
        ]
        return json.dumps([c.model_dump() for c in citations])

    @tool(args_schema=_DraftSectionInput)
    async def draft_section(section_title: str, requirement_ids: list[str]) -> str:
        """Draft a cited technical proposal section for the supplied requirements."""
        if len(run.sections) >= 16:
            raise RequirementExtractionError("Maximum number of draft sections reached")
        section = await _draft_section_logic(run, section_title, requirement_ids)
        run.sections = [s for s in run.sections if s.title != section_title]
        run.sections.append(section)
        run.assignments[section_title] = set(requirement_ids)
        run.checked.discard(section_title)
        return section.model_dump_json()

    @tool(args_schema=_SelfCheckInput)
    async def self_check(section_title: str) -> str:
        """Check that a drafted section addresses its assigned mandatory requirements."""
        return json.dumps(await _self_check_logic(run, section_title))

    return [extract_requirements, analyze_gaps, retrieve_clauses, draft_section, self_check]
