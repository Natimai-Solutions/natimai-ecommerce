#!/usr/bin/env bash
# Restarts the project's containers that Docker reports « unhealthy », and
# posts each restart to ALERT_WEBHOOK_URL.
#
# Docker restarts a container whose process exits (restart: unless-stopped),
# not one that is only « unhealthy ». The worker ends itself when stuck
# (app/core/worker_watchdog.py); this script catches the rest — a process
# frozen as a whole, another service whose health check fails (decision of
# 18/11/2026, Z3).
#
# Installed like the nightly backup: one line in the crontab of the user who
# owns the repository (in the docker group), every 5 minutes —
# docs/DEPLOYMENT.md §12.1, scripts/ops/ecommerce-autoheal.cron.
#
# Settings: the environment first, then the root .env (only the keys below
# are read from it, it is never executed):
#   ALERT_WEBHOOK_URL     webhook told of each restart (the application's)
#   COMPOSE_PROJECT_NAME  compose project watched (default: the repository
#                         directory's name, as docker compose derives it)
# Environment only:
#   MAX_RESTARTS_PER_HOUR past it, the container is no longer restarted (a
#                         restart loop hides the failure): one alert per hour
#   STATE_DIR             where restarts and alerts are counted (default logs/)
#   DRY_RUN               "true": only prints what it would do
set -euo pipefail

cd "$(dirname "$0")/../.."
# shellcheck source=scripts/lib/dotenv.sh
. scripts/lib/dotenv.sh

ALERT_WEBHOOK_URL="${ALERT_WEBHOOK_URL:-$(dotenv_get ALERT_WEBHOOK_URL .env)}"
PROJECT="${COMPOSE_PROJECT_NAME:-$(dotenv_get COMPOSE_PROJECT_NAME .env)}"
if [ -z "$PROJECT" ]; then
  # Compose's default: the directory name, lower case, [a-z0-9_-] only.
  PROJECT="$(basename "$PWD" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')"
fi
MAX_RESTARTS_PER_HOUR="${MAX_RESTARTS_PER_HOUR:-3}"
STATE_DIR="${STATE_DIR:-logs}"
DRY_RUN="${DRY_RUN:-false}"
RESTARTS="$STATE_DIR/autoheal-restarts"
ALERTS="$STATE_DIR/autoheal-alerts"

log() { echo "[$(date -Is)] $1"; }

# Logs, then posts to the webhook. Fails (status 1) only when the post
# failed; no webhook configured counts as delivered (the log is all there is).
alert() {
  log "$1"
  if [ -n "$ALERT_WEBHOOK_URL" ] && [ "$DRY_RUN" != "true" ]; then
    local text=${1//\"/\'}
    if ! curl -fsS --max-time 10 -H 'Content-Type: application/json' \
      -d "{\"text\":\"[$(hostname)] $text\"}" \
      "$ALERT_WEBHOOK_URL" >/dev/null 2>&1; then
      log "webhook post failed"
      return 1
    fi
  fi
}

now=$(date +%s)
# Each state file holds "<epoch> <container>" lines; only the last hour counts.
mkdir -p "$STATE_DIR"
for file in "$RESTARTS" "$ALERTS"; do
  touch "$file"
  awk -v limit=$((now - 3600)) '$1 >= limit' "$file" > "$file.tmp" || true
  mv "$file.tmp" "$file"
done

unhealthy=$(docker ps \
  --filter "label=com.docker.compose.project=$PROJECT" \
  --filter "health=unhealthy" \
  --format '{{.Names}}')

[ -z "$unhealthy" ] && exit 0

for name in $unhealthy; do
  recent=$(awk -v n="$name" '$2 == n' "$RESTARTS" | wc -l)
  if [ "$recent" -ge "$MAX_RESTARTS_PER_HOUR" ]; then
    # Said once an hour per container, not every 5 minutes.
    if awk -v n="$name" '$2 == n { found = 1 } END { exit !found }' "$ALERTS"; then
      log "$name still unhealthy, not restarted (already alerted this hour)"
      continue
    fi
    # Recorded only once delivered: a failed post is tried again next run.
    if alert "Conteneur $name toujours unhealthy après $recent redémarrages en une heure : NON redémarré, intervention nécessaire." \
      && [ "$DRY_RUN" != "true" ]; then
      echo "$now $name" >> "$ALERTS"
    fi
    continue
  fi
  if [ "$DRY_RUN" = "true" ]; then
    log "(DRY_RUN) would restart $name"
    continue
  fi
  if docker restart "$name" >/dev/null; then
    echo "$now $name" >> "$RESTARTS"
    alert "Conteneur $name unhealthy : redémarré automatiquement ($((recent + 1)) en une heure)." || true
  else
    alert "Conteneur $name unhealthy : le redémarrage a ÉCHOUÉ." || true
  fi
done
