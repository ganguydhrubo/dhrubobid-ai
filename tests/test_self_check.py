from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.company import CompanyProfile
from app.models.draft import (
    BidDraftSection,
    ProposalCitation,
    RequirementChecklist,
    RequirementItem,
)


def _citation(tender_id: str = "t1") -> ProposalCitation:
    return ProposalCitation(tender_id=tender_id, locator="Art.1", snippet="x")


@pytest.mark.asyncio
async def test_self_check_ok_when_all_covered():
    from agent.tools import DraftRun, _self_check_logic

    tender_id = "t-sc-ok"
    company_id = "c-sc-ok"

    items = [
        RequirementItem(
            id="req-1",
            category="technical",
            text="Civil engineering required.",
            mandatory=True,
            citation=_citation(tender_id),
        ),
    ]
    checklist = RequirementChecklist(tender_id=tender_id, items=items, prompt_version="v1")
    section = BidDraftSection(
        title="Technical Approach",
        content="We have extensive civil engineering experience [Art.1].",
        citations=[_citation(tender_id)],
        covers_requirements=["req-1"],
        self_check_status="ok",
    )

    mock_llm = AsyncMock()
    mock_response = MagicMock()
    mock_response.content = json.dumps(
        {"status": "ok", "missing_requirement_ids": [], "notes": "All covered."}
    )
    mock_llm.ainvoke = AsyncMock(return_value=mock_response)

    run = DraftRun(
        CompanyProfile(id=company_id, name="Example"),
        tender_id,
        mock_llm,
        checklist=checklist,
        sections=[section],
        assignments={section.title: {"req-1"}},
    )
    result = await _self_check_logic(run, "Technical Approach")

    assert result["status"] == "ok"
    assert result["missing_requirement_ids"] == []


@pytest.mark.asyncio
async def test_self_check_gaps_when_mandatory_missing():
    from agent.tools import DraftRun, _self_check_logic

    tender_id = "t-sc-gap"
    company_id = "c-sc-gap"

    items = [
        RequirementItem(
            id="req-m1",
            category="technical",
            text="Must have ISO 9001 certification.",
            mandatory=True,
            citation=_citation(tender_id),
        ),
        RequirementItem(
            id="req-m2",
            category="financial",
            text="Annual turnover above 1000000 EUR.",
            mandatory=True,
            citation=_citation(tender_id),
        ),
    ]
    checklist = RequirementChecklist(tender_id=tender_id, items=items, prompt_version="v1")
    section = BidDraftSection(
        title="Compliance",
        content="We meet financial requirements.",
        citations=[_citation(tender_id)],
        covers_requirements=["req-m2"],
        self_check_status="ok",
    )

    mock_llm = AsyncMock()
    mock_response = MagicMock()
    mock_response.content = json.dumps(
        {
            "status": "gaps",
            "missing_requirement_ids": ["req-m1"],
            "notes": "ISO 9001 certification not addressed.",
        }
    )
    mock_llm.ainvoke = AsyncMock(return_value=mock_response)

    run = DraftRun(
        CompanyProfile(id=company_id, name="Example"),
        tender_id,
        mock_llm,
        checklist=checklist,
        sections=[section],
        assignments={section.title: {"req-m1", "req-m2"}},
    )
    result = await _self_check_logic(run, "Compliance")

    assert result["status"] == "gaps"
    assert "req-m1" in result["missing_requirement_ids"]


@pytest.mark.asyncio
async def test_self_check_section_not_in_cache_returns_gaps():
    from agent.tools import DraftRun, _self_check_logic

    run = DraftRun(CompanyProfile(id="c-missing", name="Example"), "t-missing", AsyncMock())
    result = await _self_check_logic(run, "Nonexistent Section")
    assert result["status"] == "gaps"
