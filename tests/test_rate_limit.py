from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError

from app.core import rate_limit


def test_aliases_share_buckets() -> None:
    for path in ("/auth/login", "/tenders/ingest", "/matches/run", "/drafts/generate"):
        assert rate_limit.classify("POST", path) == rate_limit.classify("POST", "/api/v1" + path)
    assert rate_limit.classify("GET", "/api/v1/health/ready") is None
    assert rate_limit.classify("OPTIONS", "/api/v1/drafts/generate") is None


def test_rate_middleware_denies_and_health_still_works(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit.settings, "rate_limit_enabled", True)
    calls = []

    async def fake_charge(category, identifier, maximum, seconds):
        calls.append((category, identifier, maximum, seconds))
        return 12

    monkeypatch.setattr(rate_limit, "charge_limit", fake_charge)
    app = FastAPI()
    app.add_middleware(rate_limit.RateLimitMiddleware)

    @app.post("/api/v1/auth/login")
    def login():
        raise AssertionError("Rate-limited request reached login")

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok"}

    with TestClient(app) as client:
        result = client.post("/api/v1/auth/login")
        assert result.status_code == 429
        assert result.headers["retry-after"] == "12"
        assert client.get("/api/v1/health").json() == {"status": "ok"}

    assert calls == [("ip-auth", "testclient", 12, 60)]


def test_rate_store_outage_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(rate_limit.settings, "rate_limit_enabled", True)

    async def unavailable(*args):
        raise ServerSelectionTimeoutError("internal details")

    monkeypatch.setattr(rate_limit, "charge_limit", unavailable)
    app = FastAPI()
    app.add_middleware(rate_limit.RateLimitMiddleware)
    with TestClient(app) as client:
        result = client.post("/api/v1/drafts/generate")
    assert result.status_code == 503
    assert result.json() == {"detail": "Rate limit service unavailable"}


async def test_atomic_counter_hides_identity_and_sets_expiry(monkeypatch) -> None:
    saved = {}

    class Collection:
        async def find_one_and_update(self, key, update, **kwargs):
            saved.update(key=key, update=update, kwargs=kwargs)
            return {"hits": 3}

    monkeypatch.setattr(rate_limit.time, "time", lambda: 122)
    monkeypatch.setattr(rate_limit, "get_db", lambda: {rate_limit.COLLECTION: Collection()})
    assert await rate_limit.charge_limit("ip-auth", "192.0.2.5", 2, 60) == 58
    assert "192.0.2.5" not in saved["key"]["_id"]
    assert saved["update"]["$inc"]["hits"] == 1
    assert saved["update"]["$setOnInsert"]["expires_at"].timestamp() == 240
    assert saved["kwargs"]["upsert"] is True
