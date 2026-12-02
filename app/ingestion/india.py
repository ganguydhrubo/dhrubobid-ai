"""Import India tender data from operator-verified records or an approved JSON feed.

The JSON schema is ours, not an official GeM or CPPP API. Neither adapter
scrapes a website, authenticates to a procurement portal, or bypasses a challenge.
"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic import ValidationError as RecordError

from app.core.exceptions import SourceUnavailableError, ValidationError
from app.core.settings import settings
from app.models.tender import Tender, TenderStatus

IndianSource = Literal["GEM", "CPPP"]
MAX_INDIAN_BATCH = 200
_MAX_FEED_BYTES = 2 * 1024 * 1024
_SOURCE_HOSTS: dict[IndianSource, frozenset[str]] = {
    "GEM": frozenset(
        {"gem.gov.in", "www.gem.gov.in", "bidplus.gem.gov.in", "bidplus-global.gem.gov.in"}
    ),
    "CPPP": frozenset(
        {"eprocure.gov.in", "www.eprocure.gov.in", "etenders.gov.in", "www.etenders.gov.in"}
    ),
}
_ID_PATTERNS: dict[IndianSource, re.Pattern[str]] = {
    "GEM": re.compile(r"GEM/[0-9]{4}/[BR]/[0-9]{1,14}", re.ASCII),
    "CPPP": re.compile(r"[0-9]{4}_[A-Z0-9]+(?:_[A-Z0-9]+)*_[0-9]+_[0-9]+", re.ASCII),
}
_ISO_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-9]{2})?",
    re.ASCII,
)
try:
    _IST: tzinfo = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    # Minimal deployment images may omit the system database; modern India uses UTC+05:30.
    _IST = timezone(timedelta(hours=5, minutes=30), "IST")


def _iso_to_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str) and _ISO_TIMESTAMP.fullmatch(value):
        parsed = datetime.fromisoformat(value)
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise ValueError("Use a date and time in ISO 8601 format (not a date or epoch alone)")
    if not 1990 <= parsed.year <= 2200:
        raise ValueError("Tender timestamp year must be between 1990 and 2200")
    offset = parsed.utcoffset()
    if offset is None:
        parsed = parsed.replace(tzinfo=_IST)
    elif abs(offset) > timedelta(hours=14):
        raise ValueError("Invalid UTC offset")
    return parsed.astimezone(UTC)


class IndianTenderRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    external_id: str = Field(min_length=6, max_length=96)
    title: str = Field(min_length=2, max_length=512)
    deadline: datetime
    published_at: datetime | None = None
    reference_number: str = Field(default="", max_length=200)
    buyer: str = Field(default="", max_length=250)
    state: str = Field(default="", max_length=128)
    categories: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=32
    )
    cpv_codes: list[Annotated[str, Field(pattern=r"^[0-9]{8}(?:-[0-9])?$")]] = Field(
        default_factory=list, max_length=40
    )
    budget: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    currency: Literal["INR"] = "INR"
    description: str = Field(default="", max_length=15000)
    source_url: str = Field(default="", max_length=1500)
    document_url: str = Field(default="", max_length=1500)
    status: TenderStatus | None = None

    @field_validator("deadline", "published_at", mode="before")
    @classmethod
    def normalize_datetimes(cls, value: Any) -> datetime | None:
        return _iso_to_utc(value)

    @field_validator("external_id")
    @classmethod
    def require_ascii_id(cls, value: str) -> str:
        if not value.isascii():
            raise ValueError("Use the ASCII identifier printed on the source portal")
        return value.upper()

    @model_validator(mode="after")
    def validate_dates(self) -> IndianTenderRecord:
        if self.published_at is not None and self.published_at > self.deadline:
            raise ValueError("The published time cannot be later than the deadline")
        return self


class _IndianFeed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    source: IndianSource
    records: list[IndianTenderRecord] = Field(max_length=MAX_INDIAN_BATCH)


def _is_approved_https(url: str, hosts: frozenset[str]) -> bool:
    if not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url) or "\\" in url:
        return False
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname in hosts
            and parts.port in (None, 443)
            and parts.username is None
            and parts.password is None
            and parts.netloc.lower() in {parts.hostname, f"{parts.hostname}:443"}
        )
    except ValueError:
        return False


def _unique(values: list[str]) -> list[str]:
    unique: dict[str, str] = {}
    for value in values:
        unique.setdefault(value.casefold(), value)
    return list(unique.values())


def normalize_indian_batch(source: IndianSource, records: list[IndianTenderRecord]) -> list[Tender]:
    """Normalize one bounded batch atomically with respect to validation (no writes)."""
    if len(records) > MAX_INDIAN_BATCH:
        raise ValidationError(f"At most {MAX_INDIAN_BATCH} records are permitted per batch")
    ids: set[str] = set()
    normalized: list[Tender] = []
    now = datetime.now(UTC)
    hosts = _SOURCE_HOSTS[source]
    for row, record in enumerate(records, start=1):
        ref = record.external_id
        if not _ID_PATTERNS[source].fullmatch(ref):
            expected = (
                "GEM/YYYY/B/number or GEM/YYYY/R/number"
                if source == "GEM"
                else "YYYY_ORG_SEQUENCE_LOT"
            )
            raise ValidationError(f"Record {row}: {source} external_id must follow {expected}")
        if ref in ids:
            raise ValidationError(f"Record {row}: duplicate {source} external_id in this batch")
        ids.add(ref)
        for kind, url in (("notice", record.source_url), ("document", record.document_url)):
            if url and not _is_approved_https(url, hosts):
                raise ValidationError(
                    f"Record {row}: {kind} URL must use an official {source} HTTPS host"
                )

        status: TenderStatus
        if record.status in (TenderStatus.CLOSED, TenderStatus.AWARDED):
            status = record.status
        else:
            status = TenderStatus.OPEN if record.deadline > now else TenderStatus.CLOSED
        external_path = ref.replace("/", "-")
        normalized.append(
            Tender(
                id=f"{source.lower()}-{external_path}",
                source=source,
                # The published portal ID is stable across deadline/description amendments.
                # A buyer's reference number is not assumed unique, and is retained separately.
                procedure_id=ref,
                external_id=ref,
                reference_number=record.reference_number or ref,
                title=record.title,
                description=record.description,
                buyer=record.buyer,
                state=record.state,
                categories=_unique(record.categories),
                cpv_codes=_unique([code[:8] for code in record.cpv_codes]),
                country_code="IN",
                currency=record.currency,
                budget=record.budget,
                published_at=record.published_at,
                deadline=record.deadline,
                status=status,
                source_url=record.source_url,
                raw_doc_uri=record.document_url,
            )
        )
    return normalized


async def _read_feed(
    source: IndianSource,
    url: str,
    client: httpx.AsyncClient,
    *,
    token: str = "",
) -> list[Tender]:
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with asyncio.timeout(25):
            async with client.stream(
                "GET", url, headers=headers, follow_redirects=False
            ) as response:
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError("Expected HTTP 200")
                content_type = (
                    response.headers.get("content-type", "").partition(";")[0].strip().lower()
                )
                if content_type != "application/json" and not content_type.endswith("+json"):
                    raise ValueError("Expected JSON")
                if (
                    response.headers.get("content-encoding", "identity").lower().strip()
                    != "identity"
                ):
                    raise ValueError("Unexpected encoding")
                declared = response.headers.get("content-length")
                if declared is not None and not 0 <= int(declared) <= _MAX_FEED_BYTES:
                    raise ValueError("Feed exceeds file limit")
                data = bytearray()
                async for block in response.aiter_raw(chunk_size=64 * 1024):
                    if len(data) + len(block) > _MAX_FEED_BYTES:
                        raise ValueError("Feed exceeds file limit")
                    data.extend(block)
        # Bound both raw length and record count. Reject malformed output or a mislabeled source.
        feed = _IndianFeed.model_validate_json(data)
        if feed.source != source:
            raise ValueError("Feed source does not match configuration")
        return normalize_indian_batch(source, feed.records)
    except (
        httpx.HTTPError,
        TimeoutError,
        ValueError,
        RecordError,
        ValidationError,
        RecursionError,
    ):
        # Feed sources may echo credentials or sensitive data; do not retain raw errors or payloads.
        raise SourceUnavailableError(
            f"Approved {source} feed did not return a valid batch"
        ) from None


async def fetch_indian_feed(source: IndianSource) -> list[Tender]:
    """Fetch a configured, explicitly allowlisted feed. Disabled until approved."""
    url, secret = (
        (settings.gem_feed_url, settings.gem_feed_token)
        if source == "GEM"
        else (settings.cppp_feed_url, settings.cppp_feed_token)
    )
    allowed = frozenset(
        host.strip().lower() for host in settings.india_feed_hosts.split(",") if host.strip()
    )
    if not url or not _is_approved_https(url, allowed) or urlsplit(url).fragment:
        raise SourceUnavailableError(f"No approved {source} feed is configured")
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False, trust_env=False) as client:
        return await _read_feed(
            source, url, client, token=secret.get_secret_value() if secret else ""
        )
