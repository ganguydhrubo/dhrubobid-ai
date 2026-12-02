# Source audit

Audited upstream: `66272f39a4966b7824f256dd6d5b30324f31ac7a`. The local fork changes product identity without replacing the working data or AI pipeline.

| Area | Upstream evidence and limits |
|---|---|
| API and UI | FastAPI/Pydantic and React 19/Vite/TypeScript. API was unversioned, with useful routes already in place. MongoDB contains user, company, notice, award, match and draft records. |
| Notices and awards | Scheduled TED v3 notice ingestion filters Greece by default (configurable); the Greek Diavgeia feed supplies historical awards. KIMDIS is a stub. No GeM/CPPP connector. Source data and public tender attachments carry their own terms and aren't MIT-licensed by this project. |
| Matching and eligibility | 384-dimensional FastEmbed multilingual ONNX embeddings, Atlas Vector Search and deterministic YAML eligibility rules. The semantic index is a deployment prerequisite; Mongo connectivity alone does not prove the index works. |
| Analysis/draft | pypdf extracts text from source PDFs; no OCR. Per-tender chunks feed evidence and gap analysis and the Anthropic drafting pipeline. Drafts are decision support. No external bid-submission tool or route. |
| Analytics | Pricing, historical trends and award share are computed from the observed awards corpus. Award share is not wins divided by bids submitted. Coverage is not comprehensive. |
| Identity and tenancy | Upstream JWT, bcrypt, tenant memberships and role gates were present. Launch hardening targets included per-run tool state/tenant scope, shared-ingestion authorization, bounded trusted PDF fetches, rate limits, and human review records. |
| Dependencies | Python 3.12 constraints for FastAPI, Motor/PyMongo, FastEmbed/ONNX, LangChain/LangGraph, Anthropic, APScheduler and pypdf; npm lockfile for the UI. Motor migration to PyMongo Async should be planned separately. |
| License and operation | MIT upstream copyright retained in LICENSE, with provenance in NOTICE. The default embedding model has separate Apache-2.0 notice. No upstream hosted endpoint, branding, credentials, or cloud resource is used for this deployment. |

Unchanged upstream baseline: 172 Python tests and 41 frontend tests passed; Ruff, mypy, ESLint, TypeScript and Vite build passed. These tests exercised pipeline logic and simulated services; they did not prove a live Atlas, Anthropic or production deployment.
