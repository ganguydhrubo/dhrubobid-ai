"""Authenticated production smoke against actual tender/award data; no submission."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    """Do not forward credentials to redirected hosts."""

    def redirect_request(self, *args, **kwargs):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="Bare production origin, for example https://your-domain")
    parser.add_argument("--email", required=True, help="Isolated smoke tenant's admin email")
    parser.add_argument("--exercise-model", action="store_true", help="Run real billable AI drafting")
    parser.add_argument("--tender-id", help="Existing approved-source PDF tender for model smoke")
    args = parser.parse_args()
    parsed = urlparse(args.origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or parsed.path not in ("", "/")
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        parser.error("origin must be a bare HTTPS origin on port 443")
    if args.exercise_model and not args.tender_id:
        parser.error("--exercise-model requires --tender-id")
    origin = args.origin.rstrip("/")
    opener = build_opener(NoRedirect)
    token = None

    def request(path: str, body: dict | None = None, method: str | None = None):
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        query = Request(f"{origin}{path}", data=data, headers=headers, method=method)
        try:
            with opener.open(query, timeout=600 if args.exercise_model else 60) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"{method or query.get_method()} {path} returned {exc.code}") from exc
        except URLError as exc:
            raise RuntimeError(f"{method or query.get_method()} {path} could not connect") from exc

    def check(condition, detail: str) -> None:
        if not condition:
            raise RuntimeError(detail)
        print(f"PASS {detail}")

    try:
        check(request("/api/v1/health/ready").get("mongo") == "ok", "MongoDB readiness")
        paths = request("/openapi.json")["paths"]
        check(
            all(
                path in paths
                for path in (
                    "/api/v1/tenders",
                    "/api/v1/matches/run",
                    "/api/v1/analytics/pricing",
                    "/api/v1/drafts/generate",
                )
            ),
            "versioned routes are advertised",
        )
        password = getpass.getpass("Smoke account password: ")
        token = request("/api/v1/auth/login", {"email": args.email, "password": password})[
            "access_token"
        ]
        del password
        profile = request("/api/v1/companies/me")
        check(bool(profile.get("id")), "authenticated company profile")
        tenders = request("/api/v1/tenders?status=open&limit=10")
        check(bool(tenders), "real open tenders present; run initial TED ingestion if absent")
        awards = request("/api/v1/analytics/pricing")
        check(awards.get("count", 0) > 0, "real awards contribute to pricing statistics")
        matches = request("/api/v1/matches/run", method="POST")
        check(
            bool(matches) and all(m["company_id"] == profile["id"] for m in matches),
            "matching returned same-tenant results; use a realistic CPV/profile",
        )
        tender_id = args.tender_id or matches[0]["tender_id"]
        encoded_id = quote(tender_id, safe="")
        eligibility = request(f"/api/v1/tenders/{encoded_id}/eligibility", method="POST")
        check(bool(eligibility), "eligibility response")
        if args.exercise_model:
            draft = request("/api/v1/drafts/generate", {"tender_id": tender_id})
            check(
                draft["company_id"] == profile["id"]
                and draft["tender_id"] == tender_id
                and draft["status"] == "needs_review"
                and bool(draft["sections"]),
                "real model draft persisted for human review, not submitted",
            )
            stored = request(f"/api/v1/drafts/{quote(draft['id'], safe='')}")
            check(stored["id"] == draft["id"], "tenant can retrieve the persisted draft")
    except (RuntimeError, KeyError, TypeError, ValueError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
