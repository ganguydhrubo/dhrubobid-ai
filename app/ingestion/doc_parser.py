from __future__ import annotations

import asyncio
import io
import re
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx
import pypdf

from app.core.exceptions import DocumentParsingError, SourceUnavailableError, ValidationError
from app.core.settings import settings

_SECTION_RE = re.compile(
    r"^(Άρθρο|Article|Section|SECTION|ARTICLE)\s+[\dΑ-Ωα-ω]+",
    re.UNICODE,
)
_MIN_CHUNK_CHARS = 60


_MAX_PAGES = 500
_MAX_TEXT_CHARS = 800_000
_MAX_CHUNK_CHARS = 4000
_MAX_DECODED_STREAM_BYTES = 16 * 1024 * 1024
_MAX_DOCUMENT_CHUNKS = 2500


async def _stream_pdf(url: str, client: httpx.AsyncClient) -> bytes:
    max_bytes = settings.tender_pdf_max_bytes
    try:
        explicit_hosts = {
            h.strip().lower() for h in settings.tender_pdf_hosts.split(",") if h.strip()
        }
        location = urlsplit(url)
        if (
            location.scheme != "https"
            or location.hostname not in explicit_hosts
            or location.username is not None
            or location.password is not None
            or location.port not in (None, 443)
            or location.netloc.lower() not in {location.hostname, f"{location.hostname}:443"}
        ):
            raise ValidationError("Tender PDF must come from a configured HTTPS source")
    except ValueError as exc:
        raise ValidationError("Invalid tender PDF source URL") from exc

    try:
        async with asyncio.timeout(30):
            async with client.stream(
                "GET", url, headers={"Accept": "application/pdf", "Accept-Encoding": "identity"}
            ) as response:
                response.raise_for_status()
                if response.status_code != 200:
                    raise SourceUnavailableError("Tender source did not provide a complete PDF")
                length = response.headers.get("content-length")
                if length and int(length) > max_bytes:
                    raise ValidationError("Tender PDF exceeds the file-size limit")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValidationError("Compressed HTTP responses are not supported")
                data = bytearray()
                async for block in response.aiter_raw(chunk_size=64 * 1024):
                    if len(data) + len(block) > max_bytes:
                        raise ValidationError("Tender PDF exceeds the file-size limit")
                    data.extend(block)
    except (ValueError, TimeoutError, httpx.HTTPError) as exc:
        raise SourceUnavailableError("Could not retrieve PDF from the tender source") from exc

    if not data.startswith(b"%PDF-"):
        raise ValidationError("Tender source did not return a PDF")
    return bytes(data)


async def download_tender_pdf(url: str) -> bytes:
    """Fetch only an approved public source with bounded time/bytes and no redirects."""
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=10) as client:
        return await _stream_pdf(url, client)


def parse_pdf_to_chunks(pdf_bytes: bytes, tender_id: str) -> list[dict[str, Any]]:
    """Extract text from a PDF and split into annotated chunks.

    Each chunk carries metadata: {tender_id, locator} where locator is a
    best-effort section/article heading or page number.
    """
    with pypdf.apply_configuration(
        array_based_stream_maximum_output_length=_MAX_DECODED_STREAM_BYTES,
        maximum_declared_stream_length=50 * 1024 * 1024,
        lzw_maximum_output_length=_MAX_DECODED_STREAM_BYTES,
        run_length_maximum_output_length=_MAX_DECODED_STREAM_BYTES,
        zlib_maximum_output_length=_MAX_DECODED_STREAM_BYTES,
        brotli_maximum_output_length=_MAX_DECODED_STREAM_BYTES,
        stream_decoding_work_maximum_length=64 * 1024 * 1024,
        stream_parsing_work_maximum_count=200_000,
        page_tree_maximum_entries=2000,
        page_tree_maximum_page_entries=1000,
        xform_maximum_invocations_per_extraction=500,
    ):
        return _extract_chunks(pdf_bytes, tender_id)


def _extract_chunks(pdf_bytes: bytes, tender_id: str) -> list[dict[str, Any]]:
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes), xref_stream_maximum_entries=300_000)
    if len(reader.pages) > _MAX_PAGES:
        raise DocumentParsingError("Tender PDF exceeds the page limit")
    chunks: list[dict[str, Any]] = []
    total_chars = 0

    for page_num, page in enumerate(reader.pages, start=1):
        text: str = page.extract_text() or ""
        total_chars += len(text)
        if total_chars > _MAX_TEXT_CHARS:
            raise DocumentParsingError("Tender PDF exceeds the extracted-text limit")
        locator = f"p.{page_num}"

        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        for line in lines[:5]:
            if _SECTION_RE.match(line):
                locator = line[:60]
                break

        paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
        for i, para in enumerate(paragraphs):
            if len(para) < _MIN_CHUNK_CHARS:
                continue
            for offset in range(0, len(para), _MAX_CHUNK_CHARS):
                if len(chunks) >= _MAX_DOCUMENT_CHUNKS:
                    raise DocumentParsingError("Tender PDF exceeds the document-chunk limit")
                chunk_id = f"{tender_id}-p{page_num}-c{i}-{uuid.uuid4().hex[:8]}"
                chunks.append(
                    {
                        "id": chunk_id,
                        "text": para[offset : offset + _MAX_CHUNK_CHARS],
                        "metadata": {
                            "tender_id": tender_id,
                            "locator": locator,
                        },
                    }
                )

    return chunks
