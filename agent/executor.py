from __future__ import annotations

import asyncio
import logging
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import HumanMessage

from agent.prompt import prompt_loader
from agent.tools import DraftRun, _analyze_gaps_logic, _extract_requirements_logic, build_run_tools
from app.core.context import current_tenant
from app.core.exceptions import DocumentNotIngestedError, DraftingError, NotFoundError
from app.core.settings import settings
from app.models.company import CompanyProfile
from app.models.draft import BidDraft, GapReport, RequirementChecklist
from app.repositories.audit import fire_and_forget
from app.repositories.companies import get_company
from app.repositories.drafts import save_trace, upsert_draft
from app.vectorstore.tender_docs import has_tender_docs
from llm.callbacks import TokenCostCallback
from llm.clients import get_drafting_llm

logger = logging.getLogger(__name__)


def _build_trace(messages: list[Any]) -> list[dict[str, Any]]:
    """Convert a LangGraph messages list into a thought/action/observation trace."""
    from langchain_core.messages import AIMessage, ToolMessage

    trace: list[dict[str, Any]] = []
    pending: dict[str, dict[str, Any]] = {}

    for msg in messages:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            thought = msg.content if isinstance(msg.content, str) else ""
            for tc in msg.tool_calls:
                step: dict[str, Any] = {
                    "thought": thought,
                    "action": tc["name"],
                    "action_input": tc["args"],
                    "observation": "",
                }
                trace.append(step)
                if tc["id"] is not None:
                    pending[tc["id"]] = step
        elif isinstance(msg, ToolMessage):
            step_ref = pending.pop(msg.tool_call_id, None)
            if step_ref is not None:
                step_ref["observation"] = str(msg.content)

    return trace


async def _get_scope(company_id: str, tender_id: str) -> CompanyProfile:
    if current_tenant.get() != company_id:
        raise NotFoundError("Company not found")
    profile = await get_company(company_id)
    if not await has_tender_docs(tender_id):
        raise DocumentNotIngestedError(
            f"tender {tender_id} has no ingested document; "
            f"POST /api/v1/tenders/{tender_id}/ingest-doc first"
        )
    return profile


async def analyze_tender_document(
    company_id: str, tender_id: str
) -> tuple[RequirementChecklist, GapReport]:
    """Run the canonical checklist extraction and assess the caller's own company."""
    profile = await _get_scope(company_id, tender_id)
    callback = TokenCostCallback(model=settings.agent_model)
    try:
        async with asyncio.timeout(180):
            checklist = await _extract_requirements_logic(
                tender_id, get_drafting_llm(callbacks=[callback])
            )
    except TimeoutError as exc:
        raise DraftingError("Tender analysis timed out") from exc
    report = _analyze_gaps_logic(profile, checklist)
    usage = callback.usage
    fire_and_forget(
        "drafts.document_analysis",
        {
            "tenant": company_id,
            "company_id": company_id,
            "tender_id": tender_id,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cost_usd": usage.cost_usd,
        },
    )
    return checklist, report


async def run_drafting_agent(company_id: str, tender_id: str) -> BidDraft:
    """Run the ReAct agent using the authenticated company and chosen public tender."""
    profile = await _get_scope(company_id, tender_id)
    callback = TokenCostCallback(model=settings.agent_model)
    llm = get_drafting_llm(callbacks=[callback])
    run = DraftRun(profile, tender_id, llm)
    agent = create_agent(llm, build_run_tools(run), system_prompt=prompt_loader.load("system"))
    input_text = (
        "Draft a complete proposal for this session's tender and company. "
        "Extract requirements, analyze gaps, plan sections, draft each section, and check each one."
    )
    try:
        async with asyncio.timeout(180):
            result: dict[str, Any] = await agent.ainvoke(
                {"messages": [HumanMessage(content=input_text)]},
                config={"recursion_limit": 36},
            )
    except TimeoutError as exc:
        raise DraftingError("Bid drafting timed out") from exc
    except Exception as exc:
        raise DraftingError("Bid drafting agent did not complete") from exc

    trace = _build_trace(result.get("messages", []))
    checklist, gap_report, sections = run.checklist, run.gap_report, run.sections
    if checklist is None or gap_report is None or not sections:
        raise DraftingError(
            "agent did not complete all required steps "
            "(extract_requirements, analyze_gaps, and at least one draft_section)"
        )
    for section in sections:
        if section.title not in run.checked:
            section.self_check_status = "gaps"

    draft = BidDraft(
        company_id=company_id,
        tender_id=tender_id,
        sections=sections,
        checklist=checklist,
        gap_report=gap_report,
        status="needs_review",
        prompt_version=checklist.prompt_version,
    )

    await upsert_draft(draft)
    await save_trace(draft.id, trace)

    usage = callback.usage
    fire_and_forget(
        "drafts.agent_run",
        {
            "tenant": current_tenant.get(),
            "company_id": company_id,
            "tender_id": tender_id,
            "draft_id": draft.id,
            "prompt_version": draft.prompt_version,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cost_usd": usage.cost_usd,
        },
    )

    return draft
