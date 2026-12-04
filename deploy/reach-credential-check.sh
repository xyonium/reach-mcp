#!/usr/bin/env bash
# Daily credential health check. Jitter keeps it from looking like a cron-bot:
# 04:40 + 0-30 min, one request per credential, no retries inside the doctor.
# Log-only alert: exit 2 means at least one credential is expired/blocked.
set -uo pipefail

sleep $((RANDOM % 1800))

exec 9>/home/eli/.reach-credential-check.lock
flock -n 9 || exit 0

docker exec mcpo /config/reach-venv/bin/reach-mcp doctor \
  --mcpo-config /config/config.json \
  --json /config/credential-status.json \
  --quiet
