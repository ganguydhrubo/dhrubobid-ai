# India procurement: GeM and CPPP

DhruboBid AI can ingest notices from GeM and the Central Public Procurement
Portal (CPPP/eProcure), once it has records from an authorized source. It
does not scrape protected forms, automate a sign-in, bypass a challenge or
submit bids. The [official CPPP full active-search page](https://eprocure.gov.in/eprocure/app?page=FrontEndLatestActiveTenders&service=page)
requires a CAPTCHA. The [official GeM bid portal](https://bidplus.gem.gov.in/all-bids)
is a human portal, not the documented JSON feed accepted here. No public,
licensed all-India bulk feed for both portals was verified in this build.
Follow the rights attached to each export, source document and portal. Do
not republish attachment contents without separate permission where needed.

## Import and scheduling

1. Have a platform operator collect authorized structured records (e.g. an
   explicitly approved portal export or a licensed data provider). Keep the
   official notice link and published identifier. Where distribution is not
   allowed, do not import or redistribute the restricted content.
2. Use the versioned India import endpoint with a platform-operator JWT.
   Browse Swagger locally at `/docs` for request/response validation.
   Each batch accepts at most 200 records; actor limits apply.
3. For scheduled imports, configure approved HTTPS publisher hosts in
   `INDIA_FEED_HOSTS`, each feed URL in `GEM_FEED_URL` / `CPPP_FEED_URL`,
   and optional read-only bearer keys in the server-side secret file. No
   URL or key is accepted from a tenant API request. Do not commit secrets.
   Feeds use your provider's normalization/translation into the schema
   below. Each of the two sources is attempted and reported independently.
4. Set a supplier profile's annual-turnover currency to INR if its turnover
   figure is in rupees. India eligibility screening is preliminary, not a
   procurement qualification, and requires the official tender review.

The scheduled feed envelope is separate from the registration/login API:

```json
{
  "schema_version": 1,
  "source": "GEM",
  "records": [
    {
      "external_id": "GEM/2026/B/123",
      "title": "Example only, not a real tender",
      "deadline": "2027-01-31T12:00:00+05:30",
      "buyer": "Example buyer",
      "state": "West Bengal",
      "categories": ["IT services"],
      "budget": "250000.00",
      "currency": "INR"
    }
  ]
}
```

Use CPPP's published identifier (for example a value in the form
`YYYY_ORG_SEQUENCE_LOT`) for CPPP batches. Use the portal's official source
URL, and an optional direct public PDF URL from the corresponding allowed
government host. When access is challenged or the server returns something
other than a usable PDF, keep the notice searchable and report the PDF
as unavailable. No unofficial or generated document substitutes are used.

Use `GET /api/v1/tenders?source=GEM&country_code=IN` or `source=CPPP`
to inspect actual indexed records. Timestamps without an explicit timezone
are interpreted as IST; money is stored in INR. If the feed doesn't publish
CPV codes, relevant candidates can still come from semantic matching on
titles, descriptions and categories rather than invented classification codes.

## Not yet live

- No GeM/CPPP source credentials or licensed feed were supplied. Neither
  automatic live all-India ingestion nor all-state portal coverage is verified.
- The GeM/CPPP notice adapters do not include a live India awards feed. Do not
  interpret INR pricing or supplier award-share views as comprehensive Indian
  analytics. The working Diavgeia award connector remains intact.
- PDF analysis needs a public authorized PDF and the configured server-side
  model. Scan-only documents still need OCR outside the current pipeline.
