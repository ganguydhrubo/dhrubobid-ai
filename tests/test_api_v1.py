from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

from pydantic import SecretStr

from app.api.routers import companies, drafts, tenders
from app.core.context import current_tenant
from app.core.settings import settings
from app.models.draft import BidDraft, GapReport, RequirementChecklist
from app.models.tender import Tender
from app.repositories.companies import upsert_company
from app.repositories.drafts import save_trace, upsert_draft
from app.repositories.tenders import upsert_tender
from app.repositories.users import create_user
from tests.api_fixtures import PASSWORD, bearer

V1 = "/api/v1"


async def test_openapi_only_lists_explicitly_versioned_operations(api):
    spec = (await api.get("/openapi.json")).json()
    assert spec["info"]["title"] == "DhruboBid AI"
    for method, path in [
        ("post", "/companies"),
        ("post", "/companies/register"),
        ("get", "/companies/me"),
        ("get", "/tenders"),
        ("post", "/tenders/ingest"),
        ("post", "/tenders/{tender_id}/eligibility"),
        ("post", "/tenders/{tender_id}/analyze"),
        ("post", "/matches/run"),
        ("post", "/drafts/generate"),
        ("post", "/drafts/{draft_id}/review"),
        ("get", "/analytics/pricing"),
        ("get", "/health"),
        ("get", "/health/ready"),
    ]:
        assert method in spec["paths"][V1 + path]
    assert all(path.startswith(V1 + "/") for path in spec["paths"])
    assert not any("/submit" in path for path in spec["paths"])
    assert (await api.get(f"{V1}/health")).json() == {"status": "ok"}


async def test_registration_provisions_unique_tenant_and_first_admin(api, monkeypatch):
    async def fake_transaction(company, admin):
        await upsert_company(company)
        await create_user(admin)

    monkeypatch.setattr(companies, "create_company_with_admin", fake_transaction)
    registration_key = "r" * 36
    payload = {
        "company": {"name": "Lumen Office", "id": "ignored-client-id"},
        "admin_email": "owner@lumen.test",
        "admin_password": PASSWORD,
    }
    url = f"{V1}/companies/register"

    assert (await api.post(url, json=payload)).status_code == 404
    monkeypatch.setattr(settings, "company_registration_key", SecretStr(registration_key))
    assert (await api.post(url, json=payload)).status_code == 403
    headers = {"X-Registration-Key": registration_key}

    result = await api.post(url, json=payload, headers=headers)
    assert result.status_code == 201
    company, admin = result.json()["company"], result.json()["admin"]
    assert company["id"] == admin["company_id"] != payload["company"]["id"]
    assert admin["role"] == "admin"
    assert "hashed_password" not in admin
    assert (await api.post(url, json=payload, headers=headers)).status_code == 409

    session = await api.post(
        f"{V1}/auth/login",
        json={"email": admin["email"], "password": PASSWORD},
    )
    assert session.status_code == 200
    own = await api.get(f"{V1}/companies/me", headers=bearer(session.json()["access_token"]))
    assert own.json()["id"] == company["id"]


async def test_validation_errors_do_not_echo_password_or_registration_key(api):
    secret = "not-shared-" + "z" * 300  # pragma: allowlist secret
    result = await api.post(
        f"{V1}/auth/login", json={"email": "owner@lumen.test", "password": secret}
    )
    assert result.status_code == 422
    assert secret not in result.text
    assert all("input" not in detail for detail in result.json()["detail"])

    result = await api.post(f"{V1}/companies/register", headers={"X-Registration-Key": secret})
    assert result.status_code == 422
    assert secret not in result.text


async def test_eligibility_uses_caller_profile_and_existing_rules(api, make_user):
    tender = Tender(
        id="example-notice",
        source="TED",
        title="Infrastructure project",
        budget=Decimal("100000"),
        deadline=datetime.now(UTC) + timedelta(days=30),
    )
    await upsert_tender(tender)
    _, token_low = await make_user("low", "admin")
    _, token_high = await make_user("high", "admin")
    update = await api.put(
        f"{V1}/companies/me",
        json={"name": "High Turnover", "annual_turnover": "200000.00"},
        headers=bearer(token_high),
    )
    assert update.status_code == 200
    url = f"{V1}/tenders/{tender.id}/eligibility"
    assert (await api.post(url, headers=bearer(token_low))).json()["passed"] is False
    assert (await api.post(url, headers=bearer(token_high))).json()["passed"] is True


async def test_analysis_routes_bind_token_company_and_reuse_agent(api, monkeypatch, make_user):
    _, member = await make_user("acme", "member")
    _, viewer = await make_user("other", "viewer")
    checklist = RequirementChecklist(tender_id="t1", items=[], prompt_version="test")
    gap_report = GapReport(company_id="acme", tender_id="t1", items=[], coverage_ratio=0.0)
    monkeypatch.setattr(tenders, "ensure_tender_document", AsyncMock())

    async def analyze(company_id, tender_id):
        assert company_id == current_tenant.get() == "acme"
        assert tender_id == "t1"
        return checklist, gap_report

    monkeypatch.setattr(tenders.executor, "analyze_tender_document", analyze)
    url = f"{V1}/tenders/t1/analyze"
    assert (await api.post(url, headers=bearer(viewer))).status_code == 403
    outcome = await api.post(url, headers=bearer(member))
    assert outcome.status_code == 200
    assert outcome.json()["gap_report"]["company_id"] == "acme"
    tenders.ensure_tender_document.assert_awaited_once_with("t1")


async def test_generate_and_review_are_tenant_bound_without_submitting(api, monkeypatch, make_user):
    _, member = await make_user("acme", "member")
    admin, owner = await make_user("acme", "admin")
    _, outsider = await make_user("elsewhere", "admin")
    monkeypatch.setattr(drafts, "ensure_tender_document", AsyncMock())

    async def generate(company_id, tender_id):
        assert company_id == current_tenant.get() == "acme"
        new = BidDraft(
            company_id=company_id,
            tender_id=tender_id,
            sections=[],
            checklist=RequirementChecklist(tender_id=tender_id, items=[], prompt_version="test"),
            gap_report=GapReport(
                company_id=company_id, tender_id=tender_id, items=[], coverage_ratio=0.0
            ),
            prompt_version="test",
        )
        await upsert_draft(new)
        await save_trace(new.id, [{"action": "extract_requirements"}])
        return new

    monkeypatch.setattr(drafts, "run_drafting_agent", generate)
    created = await api.post(
        f"{V1}/drafts/generate", json={"tender_id": "t1"}, headers=bearer(member)
    )
    assert created.status_code == 201
    assert created.json()["status"] == "needs_review"
    assert created.json()["review"] is None
    assert "never submits" in created.json()["notice"]
    drafts.ensure_tender_document.assert_awaited_once_with("t1")

    base = f"{V1}/drafts/{created.json()['id']}"
    url = f"{base}/review"
    payload = {"decision": "approved", "note": "Checked against original documents."}
    assert (await api.post(url, json=payload, headers=bearer(member))).status_code == 403
    assert (await api.post(url, json=payload, headers=bearer(outsider))).status_code == 404
    approve = await api.post(url, json=payload, headers=bearer(owner))
    assert approve.status_code == 200
    assert approve.json()["status"] == "approved"
    assert approve.json()["review"]["reviewer_id"] == admin.id
    assert (
        await api.post(url, json={"decision": "rejected"}, headers=bearer(owner))
    ).status_code == 409
    assert (await api.get(base, headers=bearer(member))).json()["status"] == "approved"
    assert (await api.get(base, headers=bearer(outsider))).status_code == 404
    assert (await api.get(f"{base}/trace", headers=bearer(outsider))).status_code == 404


async def test_tender_keyword_search_passes_queries_to_mongo(api, make_user, fake_db, monkeypatch):
    _, member = await make_user("acme")
    collection = fake_db["tenders"]
    find = collection.find
    filters = []

    def capture(query):
        filters.append(query)
        return find({})

    monkeypatch.setattr(collection, "find", capture)
    result = await api.get(
        f"{V1}/tenders",
        params={"q": "civil engineering", "status": "open", "limit": 15},
        headers=bearer(member),
    )
    assert result.status_code == 200
    assert len(filters) == 1
    assert filters[0]["$text"] == {"$search": "civil engineering"}
    assert filters[0]["status"] == "open"
    assert set(filters[0]["deadline_ts"]) == {"$gt"}
    assert abs(filters[0]["deadline_ts"]["$gt"] - datetime.now(UTC).timestamp()) < 60
    bad_query = await api.get(f"{V1}/tenders", params={"q": "  "}, headers=bearer(member))
    assert bad_query.status_code == 422


async def test_award_analytics_do_not_expose_supplier_tax_ids(api, make_user, monkeypatch):
    from app.api.routers import analytics, awards
    from app.models.award import Award

    _, member = await make_user("acme")
    raw = Award(
        source="DIAVGEIA",
        contracting_authority="Public Authority",
        supplier_name="Example Supplier",
        supplier_vat="987654321",
        award_date=datetime.now(UTC),
        award_value=Decimal("100"),
        currency="USD",
    )
    monkeypatch.setattr(awards, "list_awards", AsyncMock(return_value=[raw]))
    monkeypatch.setattr(analytics, "list_awards", AsyncMock(return_value=[raw]))
    result = await api.get(f"{V1}/awards", headers=bearer(member))
    assert result.status_code == 200
    assert "supplier_vat" not in result.json()[0]
    rates = await api.get(
        f"{V1}/analytics/win-rates", params={"currency": "USD"}, headers=bearer(member)
    )
    assert rates.status_code == 200
    assert rates.json()[0]["supplier_name"] == raw.supplier_name
    assert "supplier_vat" not in rates.json()[0]
