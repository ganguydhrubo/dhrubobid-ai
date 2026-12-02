from datetime import UTC, datetime, timedelta
from decimal import Decimal

from agent.tools import _check_requirement
from app.matching.eligibility import engine
from app.matching.matcher import _meta_to_tender, _rule_score_and_reasons
from app.models.company import CompanyProfile
from app.models.draft import ProposalCitation, RequirementItem


def test_india_screen_does_not_impose_eu_turnover_rule():
    supplier = CompanyProfile(
        name="Example", annual_turnover=Decimal("500"), turnover_currency="INR"
    )
    meta = {
        "source": "GEM",
        "currency": "INR",
        "budget": "1000",
        "deadline": (datetime.now(UTC) + timedelta(days=10)).isoformat(),
        "status": "open",
    }
    tender = _meta_to_tender("gem-example", meta)
    check = engine.check(supplier, tender)
    assert check.passed
    assert any("Preliminary screen only" in warning for warning in check.warnings)
    _, _, matches = _rule_score_and_reasons(supplier, meta)
    assert matches.passed
    assert any("CPV evidence" in warning for warning in matches.warnings)


def test_india_financial_and_admin_requirements_are_not_assumed_met():
    supplier = CompanyProfile(name="Example", annual_turnover=Decimal("500000000"))
    for category in ("financial", "legal", "administrative", "submission"):
        item = RequirementItem(
            category=category,
            text="Provide documentation and pay the bid security of ₹1,00,000",
            mandatory=True,
            citation=ProposalCitation(
                tender_id="cppp-example", locator="page 2", snippet="Bid security"
            ),
        )
        assert _check_requirement(item, supplier).status == "partial"
