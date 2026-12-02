<p align="center">
  <img src="assets/dhrubobid-logo.svg" width="490" alt="DhruboBid AI | Tender Intelligence" />
</p>

# DhruboBid AI

An independent, self-hosted tender intelligence workspace for suppliers. Find public tenders that fit your company, check eligibility, and prepare a proposal draft that reviewers can trace back to the tender document.

## What it does

- **Collect public notices:** Normalize notices from the EU Tenders Electronic Daily (TED) feed and sync contract awards from Greece's Diavgeia open-data service.
- **Match opportunities to a company:** Combine multilingual semantic search with rules for CPV, geography and budget. Display the reasons behind each score and flag eligibility issues.
- **Review a tender document:** Extract requirements from a linked PDF, cite the source passages, and show gaps against the company's profile.
- **Prepare a bid:** Generate cited proposal sections and check coverage against required items. Review the source citations before using the draft; there is no automatic submission channel.
- **Explore historical awards:** Filter award prices, supplier rankings and award trends by date and scope. A supplier's reported share is its share of observed awards, not the probability that any bid will win.
- **Separate company workspaces:** Public notices and awards are shared. Company profiles, matches and bid drafts are scoped to the signed-in company; shared-corpus changes require platform-operator access.

The original workspace views are Greek-language. The **India tenders** view is in English and supports browsing already-imported GeM and CPPP notices, their official links, and INR budgets. Imports require an operator-authorized data source or official export; there is no guaranteed live portal synchronization. Always verify bid terms and deadlines at the official source. See [India sources and import limits](docs/INDIA-SOURCES.md). TED ingestion defaults to `GRC` and can be configured for another TED buyer country; the award connector remains Greek. Image-only PDFs without OCR text are not supported by the document analyzer.

## Architecture

```mermaid
flowchart LR
  TED["EU TED notices"] --> Job["Ingestion / scheduled job"]
  AWARDS["Diavgeia award records"] --> Job
  Job --> Mongo[("MongoDB + Atlas Vector Search")]
  React["React / Vite workspace"] --> API["FastAPI /api/v1"]
  API --> Mongo
  API --> Match["FastEmbed + CPV / eligibility rules"]
  Match --> Mongo
  API --> Evidence["PDF text + section retrieval"]
  Evidence --> Mongo
  Evidence --> AI["Anthropic model + drafting tools"]
  AI --> Review["Tenant draft for human review"]
  Review --> Mongo
```

Python 3.12, FastAPI, Pydantic, MongoDB, FastEmbed, LangGraph, LangChain, and pypdf power the backend. React, TypeScript, Vite, Tailwind and Recharts power the browser interface. See the [source audit](docs/SOURCE-AUDIT.md) for the upstream baseline and findings.

## Run locally

You need Python 3.12, Node.js 22.12 or newer, a MongoDB deployment and a server-side Anthropic API key. Atlas Vector Search is required for semantic tender retrieval; without it, matching falls back to rule-based candidates. Anthropic usage can incur charges. Never put the key or the JWT signing secret in frontend variables or source control.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt -e '.[dev]'
cp .env.example .env
# Set MONGODB_URI, ANTHROPIC_API_KEY and a randomly generated SECRET_KEY.
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

In another terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open [the local workspace](http://localhost:5173/), [Swagger](http://localhost:8000/docs), or [the API liveness probe](http://localhost:8000/api/v1/health).

Create an initial tenant account with `scripts/create_user.py`; set the tenant's profile in the browser or through the API. The example environment files describe the optional public demo account and ingestion schedule. See [deployment and operations](docs/DEPLOYMENT.md) for the database and vector index, secrets, CI/CD, and production verification.

For a split-host frontend build, set `VITE_API_BASE` to the full API base including `/api/v1`. For a same-origin production build, the default is `/api/v1`. Set `VITE_DEMO_ENABLED=true` only for a deliberate demo deployment with server-side demo quotas in place.

## Windows desktop build

The Windows executable packages the existing DhruboBid frontend and opens it in
your default browser. It connects to a real local or HTTPS-hosted DhruboBid
FastAPI instance; it does not install a database, embed credentials, or include
live tender feeds. See [Windows build and use](desktop/README.md) for setup and
the Actions download. The Windows launcher build is separate from the cloud
deployment pipeline above.

## REST API

Swagger is the source of truth for schemas and request examples. Business endpoints use a bearer token (tenant registration is a separate operator action) from `POST /api/v1/auth/login`. A token's company determines the tenant scope; it cannot be overridden by a header or by specifying another company's ID.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/auth/login` | Get a bearer token |
| POST | `/api/v1/companies/register` | Provision a tenant and initial administrator with the operator registration key |
| GET / PUT | `/api/v1/companies/me` | Read and edit the current company profile, subject to role |
| POST | `/api/v1/companies` | Create or update the signed-in administrator's company profile |
| GET | `/api/v1/companies/{company_id}` | Read the signed-in company's profile |
| GET | `/api/v1/tenders` | Search or filter stored notices, including `source` and `country_code` |
| POST | `/api/v1/tenders/ingest` | Import public TED notices, platform operators only |
| POST | `/api/v1/tenders/india/import` | Import an authorized GeM or CPPP export, platform operators only |
| POST | `/api/v1/tenders/india/ingest` | Ingest from a configured, authorized India feed; optionally restrict by source |
| POST | `/api/v1/tenders/{tender_id}/eligibility` | Evaluate this tender against the current company profile |
| POST | `/api/v1/tenders/{tender_id}/analyze` | Extract requirements and analyze company gaps against the source PDF |
| POST | `/api/v1/tenders/{tender_id}/ingest-doc` | Index the linked public PDF, platform operators only |
| POST | `/api/v1/matches/run` | Compute and persist hybrid matches |
| GET | `/api/v1/matches` | Read the current tenant's matches |
| POST | `/api/v1/drafts/generate` | Generate a cited draft for a human reviewer |
| GET | `/api/v1/drafts/{draft_id}` | Read a draft saved for the current company |
| POST | `/api/v1/drafts/{draft_id}/review` | Record one approval or rejection by the tenant administrator; does not submit a bid |
| GET | `/api/v1/awards` | Read public award records with filters |
| GET | `/api/v1/analytics/pricing` | Get historical award pricing statistics |
| GET | `/api/v1/analytics/win-rates` | Get suppliers' share of observed awards |
| GET | `/api/v1/analytics/trends` | Get historical award trends |
| GET | `/api/v1/health` | Liveness probe |
| GET | `/api/v1/health/ready` | MongoDB readiness probe |

## Development checks

```bash
ruff check .
mypy app
pytest
cd frontend
npm run lint
npx tsc --noEmit
npm run test -- --run
npm run build
```

Production deployment needs a user-controlled provider, a database with a supported search index, and credentials stored securely on the backend. A local preview or a GitHub build does not provide a live production API.

## License and attribution

See [LICENSE](LICENSE) and [NOTICE](NOTICE) for original copyright and third-party attribution.
