from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.context import current_tenant
from app.models.company import CompanyProfile
from app.models.draft import (
    BidDraft,
    BidDraftSection,
    GapItem,
    GapReport,
    ProposalCitation,
    RequirementChecklist,
    RequirementItem,
)


def _citation(tid: str = "t1") -> ProposalCitation:
    return ProposalCitation(tender_id=tid, locator="Art.1", snippet="x")


@pytest.mark.asyncio
async def test_ingest_guard_raises_drafting_error():
    from agent.executor import run_drafting_agent
    from app.core.exceptions import DraftingError

    current_tenant.set("comp-001")
    with (
        patch(
            "agent.executor.get_company", return_value=CompanyProfile(id="comp-001", name="Example")
        ),
        patch("agent.executor.has_tender_docs", return_value=False),
    ):
        with pytest.raises(DraftingError, match="no ingested document") as exc_info:
            await run_drafting_agent(company_id="comp-001", tender_id="tender-001")
    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_draft_pipeline_assembles_bid_draft_needs_review():
    from agent.executor import run_drafting_agent

    tender_id = "tender-pipe"
    company_id = "comp-pipe"

    citation = _citation(tender_id)
    checklist = RequirementChecklist(
        tender_id=tender_id,
        items=[
            RequirementItem(
                id="r1",
                category="technical",
                text="Civil engineering required.",
                mandatory=True,
                citation=citation,
            )
        ],
        prompt_version="requirement_extraction/v1",
    )
    gap_report = GapReport(
        company_id=company_id,
        tender_id=tender_id,
        items=[GapItem(requirement_id="r1", status="met")],
        coverage_ratio=1.0,
    )
    section = BidDraftSection(
        title="Technical Approach",
        content="We have extensive civil engineering experience.",
        citations=[citation],
        covers_requirements=["r1"],
        self_check_status="ok",
    )

    current_tenant.set(company_id)

    def mock_tools(run):
        run.checklist = checklist
        run.gap_report = gap_report
        run.sections = [section]
        run.checked = {section.title}
        return []

    mock_agent = AsyncMock()
    mock_agent.ainvoke = AsyncMock(return_value={"messages": []})

    with (
        patch("agent.executor.has_tender_docs", return_value=True),
        patch("agent.executor.get_drafting_llm", return_value=MagicMock()),
        patch("agent.executor.create_agent", return_value=mock_agent),
        patch("agent.executor.upsert_draft", AsyncMock()),
        patch(
            "agent.executor.get_company", return_value=CompanyProfile(id=company_id, name="Example")
        ),
        patch("agent.executor.build_run_tools", side_effect=mock_tools),
        patch("agent.executor.save_trace", AsyncMock()),
        patch("agent.executor.fire_and_forget", lambda *a, **kw: None),
    ):
        draft = await run_drafting_agent(company_id=company_id, tender_id=tender_id)

    assert isinstance(draft, BidDraft)
    assert draft.status == "needs_review"
    assert draft.company_id == company_id
    assert draft.tender_id == tender_id
    assert len(draft.sections) == 1
    assert draft.sections[0].title == "Technical Approach"
    assert draft.checklist.tender_id == tender_id
    assert draft.gap_report.coverage_ratio == 1.0


@pytest.mark.asyncio
async def test_draft_pipeline_fails_when_steps_incomplete():
    from agent.executor import run_drafting_agent
    from app.core.exceptions import DraftingError

    mock_agent = AsyncMock()
    mock_agent.ainvoke = AsyncMock(return_value={"messages": []})

    current_tenant.set("comp-x")
    with (
        patch(
            "agent.executor.get_company", return_value=CompanyProfile(id="comp-x", name="Example")
        ),
        patch("agent.executor.has_tender_docs", return_value=True),
        patch("agent.executor.get_drafting_llm", return_value=MagicMock()),
        patch("agent.executor.create_agent", return_value=mock_agent),
    ):
        with pytest.raises(DraftingError, match="did not complete all required steps"):
            await run_drafting_agent(company_id="comp-x", tender_id="tender-x")


@pytest.mark.asyncio
async def test_draft_rejects_scope_mismatch_before_reading_company():
    from agent.executor import run_drafting_agent
    from app.core.exceptions import NotFoundError

    current_tenant.set("company-own")
    with patch("agent.executor.get_company", new_callable=AsyncMock) as get_company:
        with pytest.raises(NotFoundError):
            await run_drafting_agent("company-other", "tender")
    get_company.assert_not_awaited()


@pytest.mark.asyncio
async def test_tool_state_does_not_cross_runs_for_the_same_tender():
    import asyncio
    import json

    from agent.tools import DraftRun, build_run_tools

    company_a = CompanyProfile(id="a", name="A", capacity_tags=["surveying"])
    company_b = CompanyProfile(id="b", name="B")
    tender_id = "same-tender"
    checklist = RequirementChecklist(
        tender_id=tender_id,
        items=[
            RequirementItem(
                id="r1",
                category="technical",
                text="Surveying is required.",
                mandatory=True,
                citation=_citation(tender_id),
            )
        ],
        prompt_version="test",
    )
    a = DraftRun(company_a, tender_id, MagicMock())
    b = DraftRun(company_b, tender_id, MagicMock())
    a_tools = {t.name: t for t in build_run_tools(a)}
    b_tools = {t.name: t for t in build_run_tools(b)}
    for tool in a_tools.values():
        schema = tool.get_input_schema().model_json_schema()
        assert not {"company_id", "tender_id"}.intersection(schema["properties"])
    mock_extract = AsyncMock(side_effect=lambda *_: checklist.model_copy(deep=True))
    with patch("agent.tools._extract_requirements_logic", mock_extract):
        await asyncio.gather(
            a_tools["extract_requirements"].ainvoke({}),
            b_tools["extract_requirements"].ainvoke({}),
        )
        gaps_a, gaps_b = await asyncio.gather(
            a_tools["analyze_gaps"].ainvoke({}),
            b_tools["analyze_gaps"].ainvoke({}),
        )

    assert a.checklist is not b.checklist
    assert json.loads(gaps_a)["company_id"] == "a"
    assert json.loads(gaps_a)["items"][0]["status"] == "met"
    assert json.loads(gaps_b)["company_id"] == "b"
    assert json.loads(gaps_b)["items"][0]["status"] == "unmet"


@pytest.mark.asyncio
async def test_real_graph_runs_tools_and_persists_checked_draft(fake_db):
    import json
    from typing import Any

    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import AIMessage, BaseMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from agent.executor import run_drafting_agent
    from app.repositories.drafts import get_draft

    company_id = "tenant-example"
    tender_id = "tender-example"
    current_tenant.set(company_id)
    source = "Annual turnover must exceed 5000000 EUR as a mandatory financial requirement."
    chunks = [{"text": source, "metadata": {"locator": "p.1", "tender_id": tender_id}}]

    class FixtureModel(BaseChatModel):
        step: int = 0

        @property
        def _llm_type(self) -> str:
            return "local-test-fixture"

        def bind_tools(self, tools, **kwargs: Any):
            assert [t.name for t in tools] == [
                "extract_requirements",
                "analyze_gaps",
                "retrieve_clauses",
                "draft_section",
                "self_check",
            ]
            return self

        def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
            text = str(messages[0].content)
            if "Extract all procurement requirements" in text:
                payload = {
                    "items": [
                        {
                            "category": "financial",
                            "text": "Annual turnover must exceed 5000000 EUR.",
                            "mandatory": True,
                            "citation": {
                                "locator": "p.1",
                                "snippet": "Annual turnover must exceed 5000000 EUR",
                            },
                        }
                    ],
                }
            elif "Draft a section" in text:
                payload = {
                    "title": "Financial Capacity",
                    "content": "The tender requires turnover above EUR 5,000,000 [p.1].",
                    "citations": [
                        {"locator": "p.1", "snippet": "Annual turnover must exceed 5000000 EUR"}
                    ],
                    "covers_requirements": ["req-001"],
                }
            elif "Review the following draft section" in text:
                payload = {"status": "ok", "missing_requirement_ids": [], "notes": ""}
            else:
                steps: list[tuple[str, dict[str, Any]]] = [
                    ("extract_requirements", {}),
                    ("analyze_gaps", {}),
                    (
                        "draft_section",
                        {"section_title": "Financial Capacity", "requirement_ids": ["req-001"]},
                    ),
                    ("self_check", {"section_title": "Financial Capacity"}),
                ]
                if self.step >= len(steps):
                    return ChatResult(
                        generations=[ChatGeneration(message=AIMessage(content="Draft ready."))]
                    )
                name, arguments = steps[self.step]
                self.step += 1
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                tool_calls=[
                                    {"name": name, "args": arguments, "id": str(self.step)}
                                ],
                            )
                        )
                    ]
                )
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content=json.dumps(payload)))]
            )

    with (
        patch(
            "agent.executor.get_company", return_value=CompanyProfile(id=company_id, name="Example")
        ),
        patch("agent.executor.has_tender_docs", return_value=True),
        patch("agent.executor.get_drafting_llm", return_value=FixtureModel()),
        patch("agent.tools.get_all_tender_chunks", return_value=chunks),
        patch("agent.tools.query_tender_docs", return_value=chunks),
        patch("agent.executor.fire_and_forget"),
    ):
        draft = await run_drafting_agent(company_id, tender_id)

    assert draft.status == "needs_review"
    assert draft.sections[0].self_check_status == "ok"
    assert draft.sections[0].citations[0].locator == "p.1"
    assert draft.gap_report.items[0].status == "unmet"
    stored = await get_draft(draft.id)
    assert stored is not None and stored.id == draft.id
