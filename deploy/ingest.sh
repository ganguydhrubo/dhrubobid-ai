#!/usr/bin/env bash
# Install once on the production host; run by the dedicated deploy user.
set -Eeuo pipefail
PATH=/usr/bin:/bin
export PATH
root=/opt/dhrubobid
exec 9>"$root/.ops.lock"
flock -w 900 9
release=$(readlink -e "$root/current")
export APP_ENV_FILE="$root/api.env"
docker compose -p dhrubobid --env-file "$root/site.env" --env-file "$release/release.env" \
  -f "$release/compose.yaml" run --rm --no-deps -T api python scripts/ingest_tenders.py "$@"
