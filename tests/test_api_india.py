from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from app.api.routers import tenders
from app.core.exceptions import SourceUnavailableError, TenderIngestionError
from app.core.settings import settings
from app.ingestion import scheduler
from app.models.tender import Tender
from app.repositories.tenders import delete_superseded, upsert_tender
from tests.api_fixtures import bearer

ROOT = "/api/v1/tenders"


def _record(external_id: str, *, days: int = 45) -> dict:
    return {
        "external_id": external_id,
        "title": "Power distribution equipment",
        "buyer": "Public buyer",
        "state": "West Bengal",
        "deadline": (datetime.now(UTC) + timedelta(days=days)).isoformat(),
        "published_at": (datetime.now(UTC) - timedelta(days=15)).isoformat(),
        "currency": "INR",
        "budget": "150000.00",
        "categories": ["Electricity"],
    }


async def test_india_import_filters_by_portal_and_country(api, make_user, fake_db, monkeypatch):
    operator, operator_token = await make_user("platform", "admin")
    _, tenant_admin = await make_user("supplier", "admin")
    monkeypatch.setattr(settings, "platform_operator_emails", operator.email)
    monkeypatch.setattr(
        scheduler, "vector_fields", AsyncMock(return_value={"embedding": [0.4, 0.8]})
    )
    gem = _record("GEM/2026/B/1001") | {
        "source_url": "https://bidplus.gem.gov.in/bid/example",
    }
    cppp = _record("2026_EXAMPLE_12345_1")
    import_url = f"{ROOT}/india/import"
    no_permission = await api.post(
        import_url, json={"source": "GEM", "records": [gem]}, headers=bearer(tenant_admin)
    )
    assert no_permission.status_code == 403
    assert fake_db["tenders"].docs == []

    for portal, record in [("GEM", gem), ("CPPP", cppp)]:
        imported = await api.post(
            import_url, json={"source": portal, "records": [record]}, headers=bearer(operator_token)
        )
        assert imported.status_code == 200
        assert imported.json() == {"source": portal, "status": "ok", "received": 1, "ingested": 1}

    assert all(isinstance(doc["published_at"], str) for doc in fake_db["tenders"].docs)
    assert all("embedding" in doc for doc in fake_db["tenders"].docs)
    await upsert_tender(
        Tender(
            id="ted-501-2026",
            title="EU tender",
            source="TED",
            country_code="GR",
            deadline=datetime.now(UTC) + timedelta(days=30),
        )
    )
    headers = bearer(tenant_admin)
    india = await api.get(ROOT, params={"country_code": "IN"}, headers=headers)
    assert {item["source"] for item in india.json()} == {"GEM", "CPPP"}
    gem_only = await api.get(
        ROOT, params={"country_code": "IN", "source": "GEM", "status": "open"}, headers=headers
    )
    assert [item["id"] for item in gem_only.json()] == ["gem-GEM-2026-B-1001"]
    detail = await api.get(f"{ROOT}/gem-GEM-2026-B-1001", headers=headers)
    assert detail.status_code == 200
    for field in ("external_id", "buyer", "state", "categories", "source_url"):
        assert detail.json()[field] == gem[field]
    assert detail.json()["currency"] == "INR"


async def test_india_feed_status_discloses_partial_and_total_failure(api, make_user, monkeypatch):
    operator, token = await make_user("platform", "admin")
    monkeypatch.setattr(settings, "platform_operator_emails", operator.email)
    headers = bearer(token)
    url = f"{ROOT}/india/ingest"
    monkeypatch.setattr(settings, "gem_feed_url", "")
    monkeypatch.setattr(settings, "cppp_feed_url", "")
    empty = await api.post(url, headers=headers)
    assert empty.status_code == 503
    assert [entry["status"] for entry in empty.json()["results"]] == ["unavailable", "unavailable"]

    async def individual_feed(source):
        if source == "CPPP":
            raise SourceUnavailableError()
        return []

    monkeypatch.setattr(tenders, "fetch_indian_feed", individual_feed)
    result = await api.post(url, headers=headers)
    assert result.status_code == 200
    assert result.json()["results"] == [
        {"source": "GEM", "status": "ok", "received": 0, "ingested": 0},
        {"source": "CPPP", "status": "unavailable", "received": 0, "ingested": 0},
    ]

    assert (
        await api.post(
            url, params={"source": "GEM", "feed_url": "https://example.test/"}, headers=headers
        )
    ).status_code == 422

    monkeypatch.setattr(tenders, "store_tenders", AsyncMock(side_effect=TenderIngestionError()))
    failed = await api.post(url, params={"source": "GEM"}, headers=headers)
    assert failed.status_code == 503
    assert failed.json()["results"][0]["status"] == "failed"


async def test_expired_notice_does_not_stay_in_open_results(api, make_user):
    _, token = await make_user("supplier", "member")
    await upsert_tender(
        Tender(
            id="gem-expired",
            title="Expired notice",
            country_code="IN",
            source="GEM",
            deadline=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    headers = bearer(token)
    opens = await api.get(ROOT, params={"status": "open", "country_code": "IN"}, headers=headers)
    assert opens.status_code == 200
    assert opens.json() == []
    closed = await api.get(ROOT, params={"status": "closed", "country_code": "IN"}, headers=headers)
    assert closed.json()[0]["status"] == "closed"
    detail = await api.get(f"{ROOT}/gem-expired", headers=headers)
    assert detail.json()["status"] == "closed"


async def test_supersession_keeps_newer_cross_portal_and_unknown_notice_dates(fake_db):
    now = datetime.now(UTC)

    def notice(tid, source, published_at):
        return Tender(
            id=tid,
            title=tid,
            procedure_id="shared-reference",
            source=source,
            published_at=published_at,
            deadline=now + timedelta(days=30),
        )

    old = notice("gem-old", "GEM", now - timedelta(days=3))
    middle = notice("gem-older-arrives-late", "GEM", now - timedelta(days=1))
    newest = notice("gem-newest", "GEM", now)
    other_portal = notice("cppp-same-reference", "CPPP", now - timedelta(days=5))
    unknown = notice("gem-unknown-published", "GEM", None)
    for record in [old, newest, other_portal, unknown, middle]:
        await upsert_tender(record)

    assert await delete_superseded(middle) == ["gem-old"]
    assert {doc["_id"] for doc in fake_db["tenders"].docs} == {
        middle.id,
        newest.id,
        other_portal.id,
        unknown.id,
    }
    assert await delete_superseded(newest) == [middle.id]


async def test_ted_same_day_sequence_is_only_used_in_ted(fake_db):
    now = datetime.now(UTC)

    def notice(tid):
        return Tender(
            id=f"ted-{tid}",
            external_id=tid,
            title=tid,
            procedure_id="p",
            source="TED",
            published_at=now,
            deadline=now + timedelta(days=30),
        )

    early = notice("1-2026")
    latest = notice("2-2026")
    await upsert_tender(latest)
    await upsert_tender(early)

    assert await delete_superseded(early) == []
    assert await delete_superseded(latest) == [early.id]
