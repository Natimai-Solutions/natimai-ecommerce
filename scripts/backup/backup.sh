#!/usr/bin/env bash
# Nightly backup: the PostgreSQL dump, the uploaded files, and a copy of both
# off this server. Setup, schedule and restore: docs/DEPLOYMENT.md §12.
#
# Run it as the user who owns the project directory, never with sudo (backups/
# would become root's and the next run as that user would fail).
#
# Off-server copy, in OFFSITE_RCLONE_REMOTE:
#   2026-12-03/db_20261203_020000.dump          one folder per day
#   2026-12-03/storage_20261203_020000.tar.gz   (files on the local volume only)
#   files/…                                     the files bucket, as it is now
#   files-removed/2026-12-03/…                  what was deleted or replaced in
#                                               the bucket that day
# Day folders older than OFFSITE_RETENTION_DAYS are deleted. Without a remote,
# nothing leaves this server, so nothing is rotated either (a backup that only
# exists here is not deleted).
#
# Settings (environment):
#   OFFSITE_RCLONE_REMOTE   rclone destination, e.g. "r2:natimai-ecommerce-backup"
#   STORAGE_RCLONE_SOURCE   the files bucket, e.g. "r2:natimai-ecommerce";
#                           required when the API stores its files in a bucket
#                           (FILE_STORAGE_BACKEND=s3, read from the api container)
#   OFFSITE_RETENTION_DAYS  days kept off the server (default 90; 0 keeps all)
#   RETENTION_DAYS          days kept in BACKUP_DIR (default 14)
#   BACKUP_DIR              local folder (default ./backups)
#   ALERT_WEBHOOK_URL       every failure is posted there; read from the
#                           root .env when not set (the application's)
#   BACKUP_HEARTBEAT_URL    called after each successful run
#   RETENTION_LOCAL_ONLY    "true" rotates BACKUP_DIR even without a remote
#   COMPOSE_CMD             default "docker compose"
#   API_INDEX               api replica to ask (default 1: `api` runs 2 replicas
#                           in production, a bare `exec` is ambiguous)
#   PGUSER / PGDATABASE     Postgres identifiers (compose defaults)
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
OFFSITE_RETENTION_DAYS="${OFFSITE_RETENTION_DAYS:-90}"
COMPOSE_CMD="${COMPOSE_CMD:-docker compose}"
API_INDEX="${API_INDEX:-1}"
PGUSER="${PGUSER:-postgres}"
PGDATABASE="${PGDATABASE:-fastapi_ecommerce}"
OFFSITE_RCLONE_REMOTE="${OFFSITE_RCLONE_REMOTE:-}"
OFFSITE_RCLONE_REMOTE="${OFFSITE_RCLONE_REMOTE%/}"
STORAGE_RCLONE_SOURCE="${STORAGE_RCLONE_SOURCE:-}"
BACKUP_HEARTBEAT_URL="${BACKUP_HEARTBEAT_URL:-}"
RETENTION_LOCAL_ONLY="${RETENTION_LOCAL_ONLY:-false}"
# shellcheck source=scripts/lib/dotenv.sh
. "$(dirname "$0")/../lib/dotenv.sh"
ALERT_WEBHOOK_URL="${ALERT_WEBHOOK_URL:-$(dotenv_get ALERT_WEBHOOK_URL "$(dirname "$0")/../../.env")}"

STAMP="$(date +%Y%m%d_%H%M%S)"
DAY="$(date +%Y-%m-%d)"
mkdir -p "$BACKUP_DIR"

DB_FILE="$BACKUP_DIR/db_${STAMP}.dump"
STORAGE_FILE="$BACKUP_DIR/storage_${STAMP}.tar.gz"

# Each artefact is written to a .part file and renamed once verified: a
# truncated dump must never carry a valid name (the rotation would delete the
# good ones around it in 14 days). Any non-zero exit, a `set -e` included,
# cleans the .part files and posts to the alerting webhook: a backup that
# fails silently is worse than none.
on_exit() {
  local exit_code=$?
  rm -f "$DB_FILE.part" "$STORAGE_FILE.part"
  [ "$exit_code" -eq 0 ] && return 0
  echo "[$(date -Is)] ÉCHEC de la sauvegarde (code $exit_code)" >&2
  if [ -n "$ALERT_WEBHOOK_URL" ]; then
    curl -fsS --max-time 10 -H 'Content-Type: application/json' \
      -d "{\"text\":\"Sauvegarde ecommerce ÉCHOUÉE sur $(hostname) (code ${exit_code}) — voir le log du cron\"}" \
      "$ALERT_WEBHOOK_URL" >/dev/null 2>&1 || true
  fi
  return "$exit_code"
}
trap on_exit EXIT

# ── Database ──────────────────────────────────────────────────────────────────
echo "[$(date -Is)] Sauvegarde PostgreSQL ($PGDATABASE) …"
# Custom format (-Fc): compressed, restorable table by table with pg_restore.
$COMPOSE_CMD exec -T postgres pg_dump -U "$PGUSER" -d "$PGDATABASE" -Fc \
  > "$DB_FILE.part"
# A valid custom-format dump starts with the "PGDMP" magic.
if ! head -c 5 "$DB_FILE.part" | grep -q "PGDMP"; then
  echo "ERREUR : dump PostgreSQL invalide (magic PGDMP absent)" >&2
  exit 1
fi
mv "$DB_FILE.part" "$DB_FILE"

# ── Uploaded files ────────────────────────────────────────────────────────────
# Where the API keeps them decides what is saved: the local volume is archived,
# a bucket is copied off the server below.
file_backend="$($COMPOSE_CMD exec --index "$API_INDEX" -T api \
  printenv FILE_STORAGE_BACKEND 2>/dev/null | tr -d '\r' | tr '[:upper:]' '[:lower:]' || true)"
files_unsaved=false
volume_saved=false
if [ "$file_backend" = "s3" ]; then
  if [ -z "$STORAGE_RCLONE_SOURCE" ]; then
    echo "[$(date -Is)] ERREUR : les fichiers sont dans un bucket" \
         "(FILE_STORAGE_BACKEND=s3) et STORAGE_RCLONE_SOURCE n'est pas défini :" \
         "ils ne sont PAS sauvegardés." >&2
    files_unsaved=true
  fi
else
  echo "[$(date -Is)] Sauvegarde du volume des fichiers …"
  # The storage_data volume is mounted in the api container; streamed as tar.
  $COMPOSE_CMD exec --index "$API_INDEX" -T api \
    tar czf - -C /tmp fastapi_ecommerce_storage > "$STORAGE_FILE.part"
  if ! tar tzf "$STORAGE_FILE.part" > /dev/null 2>&1; then
    echo "ERREUR : archive des fichiers illisible" >&2
    exit 1
  fi
  mv "$STORAGE_FILE.part" "$STORAGE_FILE"
  volume_saved=true
fi

echo "[$(date -Is)] Sauvegardes vérifiées :"
saved=("$DB_FILE")
if [ "$volume_saved" = true ]; then saved+=("$STORAGE_FILE"); fi
ls -lh "${saved[@]}"

# ── Off-server copy ───────────────────────────────────────────────────────────
# Deletes the day folders of `base` older than OFFSITE_RETENTION_DAYS. Only
# folders named like a date are looked at: nothing else in the remote is
# touched. A folder not there yet (files-removed/ before the first deletion)
# has nothing to delete.
prune_day_folders() {
  local base=$1 cutoff listing dir
  cutoff="$(date -u -d "@$(( $(date +%s) - OFFSITE_RETENTION_DAYS * 86400 ))" +%Y-%m-%d)"
  listing="$(rclone lsf --dirs-only "$base" 2>/dev/null)" || return 0
  while IFS= read -r dir; do
    dir="${dir%/}"
    case "$dir" in
      [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
      *) continue ;;
    esac
    if [[ "$dir" < "$cutoff" ]]; then
      echo "[$(date -Is)] Suppression de $base/$dir (> ${OFFSITE_RETENTION_DAYS} jours)"
      rclone purge "$base/$dir"
    fi
  done <<< "$listing"
}

offsite_done=false
if [ -n "$OFFSITE_RCLONE_REMOTE" ]; then
  echo "[$(date -Is)] Copie hors serveur vers $OFFSITE_RCLONE_REMOTE/$DAY …"
  rclone copy "$DB_FILE" "$OFFSITE_RCLONE_REMOTE/$DAY"
  if [ "$volume_saved" = true ]; then
    rclone copy "$STORAGE_FILE" "$OFFSITE_RCLONE_REMOTE/$DAY"
  fi
  if [ -n "$STORAGE_RCLONE_SOURCE" ]; then
    echo "[$(date -Is)] Copie du bucket $STORAGE_RCLONE_SOURCE vers" \
         "$OFFSITE_RCLONE_REMOTE/files …"
    # A file deleted or replaced in the bucket is not lost: it moves to
    # files-removed/<day>, kept as long as the day folders.
    rclone sync "$STORAGE_RCLONE_SOURCE" "$OFFSITE_RCLONE_REMOTE/files" \
      --backup-dir "$OFFSITE_RCLONE_REMOTE/files-removed/$DAY"
  fi
  offsite_done=true
  if [ "$OFFSITE_RETENTION_DAYS" -gt 0 ]; then
    prune_day_folders "$OFFSITE_RCLONE_REMOTE"
    prune_day_folders "$OFFSITE_RCLONE_REMOTE/files-removed"
  fi
else
  echo "[$(date -Is)] AVERTISSEMENT : OFFSITE_RCLONE_REMOTE non défini —" \
       "les sauvegardes ne quittent pas ce serveur." >&2
fi

# ── Local rotation ────────────────────────────────────────────────────────────
if [ "$offsite_done" = true ] || [ "$RETENTION_LOCAL_ONLY" = "true" ]; then
  echo "[$(date -Is)] Rotation locale (> ${RETENTION_DAYS} jours) …"
  find "$BACKUP_DIR" -name 'db_*.dump' -mtime "+${RETENTION_DAYS}" -delete
  find "$BACKUP_DIR" -name 'storage_*.tar.gz' -mtime "+${RETENTION_DAYS}" -delete
else
  echo "[$(date -Is)] Rotation ignorée : aucune copie distante configurée." \
       "Forcer avec RETENTION_LOCAL_ONLY=true en connaissance de cause." >&2
fi

if [ "$files_unsaved" = true ]; then
  # The database is saved, the files are not: a failure, alerted as such.
  exit 1
fi

# ── Sign of life ──────────────────────────────────────────────────────────────
# The trap only speaks on a failure; a removed cron or a stopped server says
# nothing. This file and this call say "the last backup succeeded".
date -Is > "$BACKUP_DIR/last_success"
if [ -n "$BACKUP_HEARTBEAT_URL" ]; then
  curl -fsS --max-time 10 "$BACKUP_HEARTBEAT_URL" >/dev/null 2>&1 \
    || echo "[$(date -Is)] AVERTISSEMENT : signal de vie non envoyé" >&2
fi
echo "[$(date -Is)] Sauvegarde terminée."
