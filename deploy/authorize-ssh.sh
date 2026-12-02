#!/usr/bin/env bash
# Forced SSH command for the deploy workflow's key. No shell, forwarding, or arbitrary arguments.
set -euo pipefail
PATH=/usr/bin:/bin
export PATH
allowed='^/usr/local/bin/dhrubobid-receive (ghcr\.io/[a-z0-9._-]+/[a-z0-9._-]+-api@sha256:[a-f0-9]{64}) (ghcr\.io/[a-z0-9._-]+/[a-z0-9._-]+-web@sha256:[a-f0-9]{64}) ([a-f0-9]{40})$'
if [[ ${SSH_ORIGINAL_COMMAND:-} =~ $allowed ]]; then
  exec /usr/local/bin/dhrubobid-receive "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "${BASH_REMATCH[3]}"
fi
echo 'Expected the DhruboBid deployment command' >&2
exit 2
