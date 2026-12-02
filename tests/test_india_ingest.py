import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr
from pydantic import ValidationError as RecordError

from app.core.exceptions import SourceUnavailableError, ValidationError
from app.ingestion import india
from app.models.tender import TenderStatus


def _gem(**overrides):
    # Synthetic procurement metadata; these are schema fixtures, not actual bid records.
    return {
        "external_id": "gem/2030/b/1001",
        "title": "   Lab supply example (fixture)   ",
        "buyer": "Fixture Buyer",
        "state": "West Bengal",
        "deadline": "2030-09-14T10:30:00",
        "published_at": "2030-09-01T08:30:00+05:30",
        "categories": ["Supplies", "supplies", "Equipment"],
        "cpv_codes": ["38000000-5", "38000000"],
        "budget": "85000.75",
        "source_url": "https://bidplus.gem.gov.in/fixture-notice/1001",
        "document_url": "https://bidplus.gem.gov.in/fixture-document/1001.pdf",
        **overrides,
    }


def _cppp(**overrides):
    return {
        "external_id": "2020_demo_12345_1",
        "title": "Public procurement example (fixture)",
        "reference_number": "DEMO/WORKS/01",
        "deadline": "2020-10-19T12:05:00Z",
        "source_url": "https://eprocure.gov.in/eprocure/app?page=FixtureNotice",
        **overrides,
    }


def _record(row):
    return india.IndianTenderRecord.model_validate(row)


def test_gem_batch_normalizes_money_source_and_local_deadline():
    (tender,) = india.normalize_indian_batch("GEM", [_record(_gem())])
    assert tender.id == "gem-GEM-2030-B-1001"
    assert tender.external_id == "GEM/2030/B/1001"
    assert tender.procedure_id == tender.reference_number == tender.external_id
    assert tender.title == "Lab supply example (fixture)"
    assert tender.source == "GEM"
    assert tender.country_code == "IN" and tender.currency == "INR"
    assert tender.budget == Decimal("85000.75")
    assert tender.deadline == datetime(2030, 9, 14, 5, tzinfo=UTC)
    assert tender.published_at == datetime(2030, 9, 1, 3, tzinfo=UTC)
    assert tender.status == TenderStatus.OPEN
    assert tender.state == "West Bengal"
    assert tender.categories == ["Supplies", "Equipment"]
    assert tender.cpv_codes == ["38000000"]
    assert tender.raw_doc_uri.endswith(".pdf")


def test_cppp_keeps_reference_and_does_not_reopen_expired_notice():
    (tender,) = india.normalize_indian_batch("CPPP", [_record(_cppp(status="open"))])
    assert tender.id == "cppp-2020_DEMO_12345_1"
    assert tender.source == "CPPP"
    assert tender.reference_number == "DEMO/WORKS/01"
    assert tender.procedure_id == "2020_DEMO_12345_1"
    assert tender.deadline == datetime(2020, 10, 19, 12, 5, tzinfo=UTC)
    assert tender.status == TenderStatus.CLOSED
    assert tender.budget is None


def test_input_rejects_cross_source_wrong_currency_bad_timestamps_and_duplicates():
    with pytest.raises(ValidationError, match="external_id"):
        india.normalize_indian_batch("CPPP", [_record(_gem())])
    with pytest.raises(ValidationError, match="duplicate"):
        india.normalize_indian_batch("GEM", [_record(_gem()), _record(_gem(title="Duplicate"))])
    with pytest.raises(ValidationError, match="official GEM HTTPS host"):
        india.normalize_indian_batch("GEM", [_record(_gem(source_url="https://eprocure.gov.in/"))])
    with pytest.raises(RecordError, match="ISO 8601"):
        _record(_gem(deadline="2030-01-01"))
    with pytest.raises(RecordError, match="later than the deadline"):
        _record(_gem(published_at="2031-01-01T00:00:00+05:30"))
    with pytest.raises(RecordError, match="INR"):
        _record(_gem(currency="USD"))


async def test_configured_source_reads_only_allowlisted_feed_and_accepts_own_contract(monkeypatch):
    calls = []
    client_class = httpx.AsyncClient

    async def serve(request):
        calls.append(request)
        assert request.method == "GET"
        assert request.url.host == "procurement.example.test"
        assert request.headers["authorization"] == "Bearer " + "fixture"
        payload = {"schema_version": 1, "source": "GEM", "records": [_gem()]}
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=httpx.ByteStream(json.dumps(payload).encode()),
        )

    def client_factory(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return client_class(transport=httpx.MockTransport(serve), **kwargs)

    monkeypatch.setattr(india.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(india.settings, "gem_feed_url", "https://procurement.example.test/gem")
    monkeypatch.setattr(india.settings, "gem_feed_token", SecretStr("fixture"))
    monkeypatch.setattr(india.settings, "india_feed_hosts", "procurement.example.test")
    assert len(await india.fetch_indian_feed("GEM")) == 1

    monkeypatch.setattr(india.settings, "india_feed_hosts", "unrelated.example.test")
    with pytest.raises(SourceUnavailableError, match="No approved GEM feed"):
        await india.fetch_indian_feed("GEM")
    assert len(calls) == 1


@pytest.mark.parametrize("scenario", ["redirect", "html", "oversize", "wrong-source"])
async def test_bad_feed_fails_closed(scenario, monkeypatch):
    calls = []
    monkeypatch.setattr(india, "_MAX_FEED_BYTES", 1024)

    async def serve(request):
        calls.append(request.url)
        if scenario == "redirect":
            return httpx.Response(302, headers={"location": "https://elsewhere.example.test/feed"})
        if scenario == "html":
            return httpx.Response(200, headers={"content-type": "text/html"}, text="example page")
        body = (
            b"x" * 1025
            if scenario == "oversize"
            else b'{"schema_version":1,"source":"CPPP","records":[]}'
        )
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=httpx.ByteStream(body),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(serve), follow_redirects=True
    ) as client:
        with pytest.raises(SourceUnavailableError, match="did not return a valid batch"):
            await india._read_feed("GEM", "https://procurement.example.test/feed", client)
    assert len(calls) == 1
