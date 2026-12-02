#!/usr/bin/env bash
# Trusted server-side entrypoint. Run as the dedicated deploy account.
set -Eeuo pipefail
umask 077
PATH=/usr/bin:/bin
export PATH

root=/opt/dhrubobid
config=/etc/dhrubobid
api_image=${1:-}
web_image=${2:-}
sha=${3:-}
[[ ( $# == 3 || $# == 4 ) && $api_image =~ ^ghcr\.io/[a-z0-9._-]+/[a-z0-9._-]+-api@sha256:[a-f0-9]{64}$ &&
   $web_image =~ ^ghcr\.io/[a-z0-9._-]+/[a-z0-9._-]+-web@sha256:[a-f0-9]{64}$ &&
   $sha =~ ^[a-f0-9]{40}$ ]] || { echo "Invalid release descriptor" >&2; exit 2; }
expected=$(cat "$config/image-prefix")
[[ ${api_image%-api@*} == "$expected" && ${web_image%-web@*} == "$expected" ]] ||
  { echo "Image is outside the configured production repository" >&2; exit 2; }

releases=$root/releases
mkdir -p "$releases"
exec 9>"$root/.ops.lock"
flock -w 900 9
previous=$(readlink -f "$root/current" || true)
export APP_ENV_FILE="$root/api.env"
[[ -r $APP_ENV_FILE && -r $root/site.env ]] ||
  { echo "Missing production host configuration" >&2; exit 3; }
site=$(sed -n 's/^SITE_ADDRESS=//p' "$root/site.env")
[[ $site =~ ^([A-Za-z0-9-]+\.)+[A-Za-z0-9-]+$ ]] ||
  { echo "SITE_ADDRESS must be a public DNS host without a scheme or port" >&2; exit 3; }

release=$(mktemp -d "$releases/${sha:0:12}.XXXXXXXX")
printf 'API_IMAGE=%s\nWEB_IMAGE=%s\n' "$api_image" "$web_image" > "$release/release.env"
# Only use the reviewed site config installed by a host administrator, never an SSH payload.
source_compose="$config/compose.yaml"
if [[ ${4+set} ]]; then
  source_compose=$(readlink -e "$4")
  [[ $source_compose == "$releases/"*/compose.yaml ]] ||
    { echo "Rollback config is not a saved release" >&2; exit 3; }
fi
cp "$source_compose" "$release/compose.yaml"
printf '%s\n' "$sha" > "$release/source-sha"

dc() {
  local rel=$1; shift
  docker compose -p dhrubobid --env-file "$root/site.env" --env-file "$rel/release.env" \
    -f "$rel/compose.yaml" "$@"
}
dc "$release" config --quiet
dc "$release" pull
if dc "$release" up --detach --wait --wait-timeout 240 &&
  curl --proto '=https' --fail --silent --show-error --connect-timeout 8 --max-time 12 \
    --retry 10 --retry-all-errors --retry-delay 8 --retry-max-time 140 \
    --resolve "$site:443:127.0.0.1" "https://$site/api/v1/health/ready" >/dev/null &&
  curl --proto '=https' --fail --silent --show-error --connect-timeout 8 --max-time 12 \
    --resolve "$site:443:127.0.0.1" "https://$site/openapi.json" |
    python3 -c 'import json,sys; d=json.load(sys.stdin); assert "/api/v1/tenders" in d["paths"], "Unexpected OpenAPI schema"'
then
  ln -sfn "$release" "$root/.current-$sha"
  mv -Tf "$root/.current-$sha" "$root/current"
  printf 'Deployed %s to %s\n' "$sha" "$site"
else
  echo "Release verification failed; restoring previous release if available" >&2
  if [[ -n $previous && -s $previous/compose.yaml ]]; then
    dc "$previous" up --detach --wait --wait-timeout 240
  else
    dc "$release" down
  fi
  exit 1
fi
