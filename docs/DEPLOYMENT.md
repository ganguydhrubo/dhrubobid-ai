# DhruboBid AI deployment

Use one **user-controlled Linux x86-64 host** with Docker Engine, Compose v2.24+, DNS you
control, and a private **MongoDB Atlas deployment with Vector Search**. The published
Caddy image serves both the React frontend and same-origin FastAPI routes. Only Caddy
publishes host ports; it obtains and renews HTTPS certificates. FastAPI accepts client-IP
headers only from the fixed Caddy bridge address. This setup assumes Caddy itself receives
public traffic: do not enable a CDN proxy without reviewing forwarded-header trust and rate
limits. The example host must not already use the `172.30.93.0/24` Docker subnet.

No production hosting, AI spend, DNS zone, or GitHub permissions are included or implied.
Approve the selected VM, Atlas plan, and Anthropic account/budget before provisioning.
The API health endpoint only verifies database reachability, not vector readiness, tender
coverage, or AI usage. Follow the smoke checks below before announcing launch.

## Prepare the host and database

1. Create a dedicated deploy account (below, `dhrubodeploy`). For that host/account install
   Docker and Compose, `curl`, Python 3, and `flock`. Access to Docker normally grants
   root-equivalent control: use an isolated host, a dedicated deploy key, no shared tenant
   workloads, and do not authorize any untrusted repository or workflow.
2. Point your desired site A/AAAA records directly at the host. Open ports 80 and 443
   inbound and restrict SSH where practical. Verify the SSH host public key through a
   trusted out-of-band source. The host needs outbound Atlas, GHCR, Anthropic, TED, and
   Diavgeia access (the embedding weights ship with the backend).
3. Create an Atlas database and app-specific database credential scoped to the
   `dhrubobid` database, and allowlist the host's egress IP. If the app credential lacks
   search-index privileges, an Atlas operator can create that index separately. Do not
   create Atlas users or configure networking from the app.
4. Install the reviewed checkout's host-side entrypoints once. They are separate from the
   GitHub workflow so changes to the host scripts require an explicit operator update:

   ```sh
   sudo install -d -o dhrubodeploy -g dhrubodeploy -m 0700 /opt/dhrubobid
   sudo install -d -o root -g root -m 0755 /etc/dhrubobid
   sudo install -o root -g root -m 0644 deploy/compose.yaml /etc/dhrubobid/compose.yaml
   sudo install -o root -g root -m 0755 deploy/receive.sh /usr/local/bin/dhrubobid-receive
   sudo install -o root -g root -m 0755 deploy/ingest.sh /usr/local/bin/dhrubobid-ingest
   sudo install -o root -g root -m 0755 deploy/authorize-ssh.sh /usr/local/bin/dhrubobid-authorize-ssh
   ```

   Create root-owned, world-readable `/etc/dhrubobid/image-prefix` with exactly one lowercase
   line `ghcr.io/OWNER/REPO` for your real repository (no `-api` or `-web` suffix).
   Only packages in that prefix can be deployed. Changes to the Compose configuration
   or host entrypoints must be reviewed and installed explicitly by a host administrator;
   the automated workflow updates the app images, not the host configuration.

5. As the deploy account, write mode-0600 `/opt/dhrubobid/site.env` with the real DNS name
   in `SITE_ADDRESS` (bare FQDN, no scheme). Use `.env.example` as the starting template
   for separate mode-0600 `/opt/dhrubobid/api.env`. Set these production values:

   | Backend setting | Value |
   | --- | --- |
   | `MONGODB_URI` | Atlas connection string with scoped app user; use TLS and escape reserved characters in passwords |
   | `MONGO_DB_NAME` | `dhrubobid` or your isolated database name |
   | `SECRET_KEY` | Unique random signing secret, e.g. generate using `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'` |
   | `ANTHROPIC_API_KEY` | Approved Anthropic credentials, backend only; never prefix with `VITE_` |
   | `AGENT_MODEL` | Model enabled on that account; recheck its price and availability |
   | `CORS_ORIGINS` | The exact HTTPS origin, not a wildcard |
   | `RATE_LIMIT_ENABLED` | `true` |
   | `PLATFORM_OPERATOR_EMAILS` | Comma-separated administrator email addresses allowed to mutate the shared corpus |
   | `COMPANY_REGISTRATION_KEY` | Leave disabled unless onboarding via the protected registration endpoint; use a separate generated key |
   | `DEMO_EMAIL` | Leave empty unless explicitly running a limited demo account |
   | `TED_BUYER_COUNTRY` | `GRC` by default, or an appropriate supported TED country selection |
   | `TENDER_PDF_HOSTS` | `ted.europa.eu` by default; add exact trusted hosts only |
   | `SENTRY_DSN` | Optional; leave empty or use your separately approved workspace |

   Compose forces `ENVIRONMENT=production`, `SCHEDULER_ENABLED=false`, and a private
   allowed proxy IP. For values containing `$`, use single-quoted Compose env syntax
   or encode reserved characters as appropriate. Never commit production env files,
   write secrets into build arguments, enable shell xtrace around them, or run
   `docker compose config` without `--quiet` in shared logs. Host administrators can
   inspect running container environment; scope host access accordingly.
6. For private GitHub package visibility, give the host a dedicated GHCR read token and
   sign in as the deploy user using `docker login ghcr.io --username USER --password-stdin`
   via a secure access channel. Never put the package token in source or the app's runtime
   environment. Prefer a credential helper on the host. If you opt to make both packages
   public, host registry authentication is not needed.

## CI/CD and first deployment

The `CI and delivery` workflow runs on pull requests and main. It runs Python dependency
checks, Ruff, mypy, pytest, tracked-file secret detection, and Python runtime dependency
auditing. The frontend job installs the lockfile and runs ESLint, TypeScript, Vitest, the
production build, and npm production dependency auditing. Both jobs must pass before
images are published.

1. In GitHub Actions repository **Variables**, set `PUBLISH_IMAGES=true` only when ready to
   publish the two container packages. This publishes immutable-by-digest artifacts under
   `ghcr.io/<owner>/<repo>-api` and `ghcr.io/<owner>/<repo>-web`, tagged with the commit SHA.
2. Create the **production** GitHub Environment. Restrict deployments to protected `main`,
   and configure required reviewers where your GitHub plan supports them. Allow the workflow
   to use its built-in `GITHUB_TOKEN` with package write permission for the images job only.
   Store environment variables `DEPLOY_HOST` (DNS/IP reachable over SSH port 22),
   `DEPLOY_USER` (the dedicated account), and `PRODUCTION_SITE` (bare public site name).
   Store environment secrets `DEPLOY_SSH_KEY` (approved private deploy key) and
   `DEPLOY_KNOWN_HOSTS` (the previously verified SSH host-key entry). Never acquire the
   trust-on-first-use key inside the workflow. Put the matching public key on the host as
   `restrict,command="/usr/local/bin/dhrubobid-authorize-ssh" ssh-ed25519 ...`. The wrapper
   accepts only validated image-digest arguments; this key cannot open a shell or send Compose files.
3. Set repository variable `DEPLOY_ENABLED=true` only after host/database/DNS configuration
   and approval. Merge or manually dispatch the workflow on `main`. The production job
   deploys the two recorded digests and waits for Docker, TLS, public HTTPS, Mongo readiness,
   and a versioned OpenAPI route. The previous release is restored if the host-side checks
   fail. GitHub stores the deployment status, the real public base URL, and a run summary.
4. URLs after successful deployment: the site root is the UI, `/api/v1` is the API prefix,
   `/api/v1/health` is liveness, `/api/v1/health/ready` checks MongoDB, `/docs` is Swagger UI,
   and `/openapi.json` is the machine-readable schema. Use the GitHub run summary to copy the
   actual live URLs rather than assuming a hostname.

For an authorized manual deployment, use the same production host configuration and exact
digest inputs from the successful image job. Run this as the production deploy account via separately
authorized host access, substituting the real digest values and full commit SHA:

```sh
/usr/local/bin/dhrubobid-receive "$API_IMAGE_WITH_DIGEST" "$WEB_IMAGE_WITH_DIGEST" "$FULL_COMMIT_SHA"
```

## Initialize real data and verify it

Run these from the production host as its deploy user once the HTTPS and database readiness
checks pass. The saved release paths avoid manual image/version drift.

```bash
root=/opt/dhrubobid
release=$(readlink -e "$root/current")
export APP_ENV_FILE="$root/api.env"
dc() {
  docker compose -p dhrubobid --env-file "$root/site.env" --env-file "$release/release.env" \
    -f "$release/compose.yaml" "$@"
}
dc exec api python scripts/create_user.py smoke@example.org --company-id release-smoke \
  --role admin --company-name "Release Smoke"
# This runs real TED and Diavgeia ingestion. Pick a lower window first on a small Atlas tier.
dhrubobid-ingest --days 7 --awards --no-match
dc exec api python scripts/reindex_tenders.py
```

If the driver reports index creation unavailable on your Atlas tier, create a **Vector Search**
index named `tender_embedding` on the `tenders` collection using Atlas UI. Its definition for the
default 384-dimensional multilingual MiniLM model is:

```json
{
  "fields": [
    {"type":"vector","path":"embedding","numDimensions":384,"similarity":"cosine"},
    {"type":"filter","path":"embedding_model"},
    {"type":"filter","path":"deadline_ts"}
  ]
}
```

Wait for the index to finish building. Verify real semantic matches with actual public tenders
and a query term related to one of their industries:

```bash
dc exec -T api python - <<'PY'
import asyncio
from app.repositories.mongo import close_client
from app.vectorstore.tender_vectors import query_tenders

async def main():
    try:
        hits = await query_tenders("software services", 3)
        if not hits:
            raise RuntimeError("Atlas vector search returned no real open tender matches.")
        print(len(hits), "live Atlas vector search results")
    finally:
        await close_client()

asyncio.run(main())
PY
```

Create a smoke-only profile in the app with real capabilities and CPV codes matching recent
open notices (not production customer data). Run `python3 deploy/smoke.py YOUR_REAL_HTTPS_ORIGIN
--email YOUR_SMOKE_ACCOUNT` from a trusted machine. It prompts for the password and verifies
authenticated identity, real tender results, award-backed pricing, real matching, and eligibility.
To verify actual model drafting after cost approval, add `--exercise-model --tender-id REAL_PUBLIC_TENDER_ID`
with a tender known to have a supported source PDF. This consumes Anthropic tokens, stores a
draft in the smoke tenant, and verifies **needs_review**; it never submits a bid. Also verify the
UI sign-in, current tender search, workspace, and pricing pages in a real browser. If source data
is missing, widen the backfill window up to 60 days or change the test CPV selection; never seed
fake data to mark this production smoke successful.

## Scheduler, releases, and operations

- After bootstrap, run one external scheduler. Install, for example, the following in the
  deploy user's crontab (`CRON_TZ` on supported cron implementations; otherwise configure UTC
  at host level). Use host cron mail or a trusted log/alert service for failures and confirm it works:

  ```cron
  CRON_TZ=UTC
  0 6 * * * /usr/local/bin/dhrubobid-ingest --days 2 --awards
  ```

  The host deploy and ingest commands are serialized by a shared lock. Do not run multiple
  cron jobs or separately enable the in-process API scheduler. Platform operators may still
  trigger a short ingestion from the API; coordinate this with significant backfills.
- After authenticated real-data and model smoke, create a reviewed Git tag (`vMAJOR.MINOR.PATCH`)
  on the **actual deployed commit**; signed tags are recommended. For automated publication, create
  a separate **production-release** GitHub Environment restricted to protected `main`, configure
  required reviewer approval where supported, set its `PRODUCTION_SITE` environment variable,
  and set the repository variable `RELEASE_ENABLED=true`. Dispatch **Publish verified release**
  from `main`, enter the tag, and only confirm smoke if the data and model checks actually passed.
  The workflow verifies the latest GitHub production deployment succeeded, checks that the tag
  points to that commit, and checks public HTTPS/Mongo/OpenAPI before creating the release.
  Record the artifact digests from the deployment run and prior release identifier. Publication should not
  imply tender submission, India source coverage, or supported document formats you have not
  tested.
- To roll back manually, identify the prior immutable directory in
  `/opt/dhrubobid/releases`, verify and pass its image digests (`release.env`) and full commit
  SHA (`source-sha`) to the same deploy script; use the absolute path to its saved
  `compose.yaml` as the optional fourth argument (authorized local operator only). Never roll back Atlas data automatically, run unreviewed destructive
  migrations, or delete Caddy volumes. See Atlas backups and test restores before launch.
- Watch service health, Docker logs, failed ingestion, storage, model spend, and TLS expiry.
  Configure independent HTTPS uptime/DB-readiness alerts and investigate failed source ingestion.
  Turn on platform API limits, rotate credentials, and budget model use before enabling customer
  access. Major model changes require rebuilding/reindexing against the intended model.
- This baseline is one host, not a high-availability claim. If adding replicas, preserve the
  database-backed limits, deploy only one scheduler, and rework the designated proxy trust and
  downtime/rollback story. Review the [TED reuse API](https://docs.ted.europa.eu/api/latest/search.html)
  and source terms before redistributing bulk tender data.

## Enabling and verifying India data

Automatic GeM and CPPP imports are disabled until authorized feeds are configured.
See [India sources and data contract](INDIA-SOURCES.md). Use an approved API or
export with republication rights; do not use interactive portal endpoints or
personal portal login credentials as feeds. Keep optional feed tokens in the
server private environment. The same scheduled import attempts configured
India feeds independently and reports a source failure.

Before calling India coverage live, run the platform-operator import for
each authorized feed, verify authenticated open notices separately with
`source=GEM` and `source=CPPP`, and spot-check the official links, IST
deadlines and INR values. Confirm permitted PDF retrieval without bypassing
portal controls. Run live model smoke only after billing approval. India
notice coverage is not evidence of Indian award or pricing history.
