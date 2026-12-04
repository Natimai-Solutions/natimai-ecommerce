#!/usr/bin/env bash
# Test of scripts/ops/restart-unhealthy.sh without Docker or network: a fake
# `docker` lists the containers named in $FAKE_UNHEALTHY and logs restarts, a
# fake `curl` logs the webhook calls; the script runs from a throwaway copy of
# the repository with its own .env.
#
# Covers: an unhealthy container is restarted and alerted; past the limit,
# one « intervention nécessaire » alert per container and hour, then nothing,
# but tried again at the next run while the webhook post fails;
# the webhook and the compose project are read from .env (quotes, comments,
# `export`), the environment wins; DRY_RUN restarts and posts nothing; no
# unhealthy container says nothing. Also scripts/lib/dotenv.sh's parsing.
#
#   scripts/tests/test_restart_unhealthy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export FAKE_LOG="$WORK/calls.log"
mkdir -p "$WORK/bin"

cat >"$WORK/bin/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker $*" >>"$FAKE_LOG"
case "$1" in
  ps) for name in ${FAKE_UNHEALTHY:-}; do echo "$name"; done ;;
  restart) echo "$2" ;;
  *) echo "fake docker: unexpected $1" >&2; exit 2 ;;
esac
FAKE

cat >"$WORK/bin/curl" <<'FAKE'
#!/usr/bin/env bash
echo "curl $*" >>"$FAKE_LOG"
exit "${FAKE_CURL_EXIT:-0}"
FAKE
chmod +x "$WORK/bin/"*
export PATH="$WORK/bin:$PATH"

repo="$WORK/Natimai.Shop"
mkdir -p "$repo/scripts/ops" "$repo/scripts/lib"
cp "$ROOT/scripts/ops/restart-unhealthy.sh" "$repo/scripts/ops/"
cp "$ROOT/scripts/lib/dotenv.sh" "$repo/scripts/lib/"
unset ALERT_WEBHOOK_URL COMPOSE_PROJECT_NAME STATE_DIR DRY_RUN MAX_RESTARTS_PER_HOUR

fail() { echo "FAIL: $*" >&2; exit 1; }
run() { "$repo/scripts/ops/restart-unhealthy.sh"; }
count() { grep -c "$1" "$FAKE_LOG" || true; }
reset() { : >"$FAKE_LOG"; rm -rf "$repo/logs"; }

# 0. dotenv_get.
# shellcheck source=scripts/lib/dotenv.sh
. "$ROOT/scripts/lib/dotenv.sh"
cat >"$WORK/parse.env" <<'ENV'
# A=commented out
A=first
A=last
B="double # not a comment" # comment
C='single $(touch nope)'
export D = spaced value   # comment
E=
F=#only a comment
G=crlf
ENV
printf 'H=windows\r\n' >>"$WORK/parse.env"
[ "$(dotenv_get A "$WORK/parse.env")" = last ] || fail "dotenv: last definition"
[ "$(dotenv_get B "$WORK/parse.env")" = "double # not a comment" ] || fail "dotenv: double quotes"
# shellcheck disable=SC2016 # literal on purpose
[ "$(dotenv_get C "$WORK/parse.env")" = 'single $(touch nope)' ] || fail "dotenv: single quotes"
[ "$(dotenv_get D "$WORK/parse.env")" = "spaced value" ] || fail "dotenv: export, spaces, comment"
[ -z "$(dotenv_get E "$WORK/parse.env")" ] || fail "dotenv: empty value"
[ -z "$(dotenv_get F "$WORK/parse.env")" ] || fail "dotenv: comment only"
[ "$(dotenv_get H "$WORK/parse.env")" = windows ] || fail "dotenv: CRLF"
[ -z "$(dotenv_get MISSING "$WORK/parse.env")" ] || fail "dotenv: missing key"
[ -z "$(dotenv_get A "$WORK/absent.env")" ] || fail "dotenv: missing file"
[ ! -e nope ] || fail "dotenv: a value was executed"

# 1. Nothing unhealthy: silent, no restart, no alert. The project defaults
# to the directory name as compose derives it.
reset
out="$(run)" || fail "nothing unhealthy: exit $?"
[ -z "$out" ] || fail "nothing unhealthy: printed $out"
grep -q "label=com.docker.compose.project=natimaishop " "$FAKE_LOG" || fail "default project name"
[ "$(count '^docker restart')" = 0 ] || fail "nothing unhealthy: restarted"
[ "$(count '^curl')" = 0 ] || fail "nothing unhealthy: alerted"

# 2. Webhook and project read from .env.
cat >"$repo/.env" <<'ENV'
# Production settings
ALERT_WEBHOOK_URL="https://hooks.example.invalid/from-env-file" # ops channel
export COMPOSE_PROJECT_NAME=shop
ENV
reset
FAKE_UNHEALTHY=shop-api-1 run >/dev/null || fail "restart: exit"
grep -q "label=com.docker.compose.project=shop " "$FAKE_LOG" || fail "project not read from .env"
[ "$(count '^docker restart shop-api-1$')" = 1 ] || fail "restart: not restarted once"
[ "$(count '^curl .*https://hooks.example.invalid/from-env-file$')" = 1 ] || fail "restart: webhook from .env not called"
grep -q "shop-api-1 unhealthy" "$FAKE_LOG" || fail "restart: alert text"
[ -f "$repo/logs/autoheal-restarts" ] || fail "restart: state not under logs/"

# 3. The environment wins over .env.
: >"$FAKE_LOG"
ALERT_WEBHOOK_URL=https://hooks.example.invalid/from-environment COMPOSE_PROJECT_NAME=other \
  FAKE_UNHEALTHY=other-api-1 run >/dev/null || fail "env override: exit"
grep -q "label=com.docker.compose.project=other " "$FAKE_LOG" || fail "env override: project"
[ "$(count 'from-environment$')" = 1 ] || fail "env override: webhook from the environment not called"
[ "$(count 'from-env-file')" = 0 ] || fail "env override: .env webhook called"

# 4. Limit reached: one alert, then nothing for the hour.
reset
for _ in 1 2 3; do FAKE_UNHEALTHY=shop-worker-1 run >/dev/null; done
[ "$(count '^docker restart shop-worker-1$')" = 3 ] || fail "limit: 3 restarts expected"
: >"$FAKE_LOG"
for _ in 1 2 3 4; do FAKE_UNHEALTHY=shop-worker-1 run >/dev/null; done
[ "$(count '^docker restart')" = 0 ] || fail "limit: restarted past the limit"
[ "$(count '^curl')" = 1 ] || fail "limit: $(count '^curl') alerts instead of one"
grep -q "intervention nécessaire" "$FAKE_LOG" || fail "limit: not the intervention alert"
# Another container still gets its own alert and restart.
: >"$FAKE_LOG"
FAKE_UNHEALTHY="shop-worker-1 shop-api-1" run >/dev/null
[ "$(count '^docker restart shop-api-1$')" = 1 ] || fail "limit: other container not restarted"
[ "$(count '^curl')" = 1 ] || fail "limit: other container's alert"
# An hour later the old records no longer count: restarted again.
for file in "$repo/logs/autoheal-restarts" "$repo/logs/autoheal-alerts"; do
  awk -v t=$(($(date +%s) - 3700)) '{ $1 = t; print }' "$file" >"$file.tmp" && mv "$file.tmp" "$file"
done
: >"$FAKE_LOG"
FAKE_UNHEALTHY=shop-worker-1 run >/dev/null
[ "$(count '^docker restart shop-worker-1$')" = 1 ] || fail "limit: not restarted an hour later"

# 4b. The webhook fails: the « intervention nécessaire » alert is not
# recorded and is tried again at each run until it goes through.
reset
mkdir -p "$repo/logs"
for _ in 1 2 3; do echo "$(date +%s) shop-worker-1" >>"$repo/logs/autoheal-restarts"; done
for _ in 1 2 3; do FAKE_CURL_EXIT=7 FAKE_UNHEALTHY=shop-worker-1 run >/dev/null || fail "webhook down: exit"; done
[ "$(count '^curl')" = 3 ] || fail "webhook down: $(count '^curl') attempts instead of 3"
[ ! -s "$repo/logs/autoheal-alerts" ] || fail "webhook down: undelivered alert recorded"
: >"$FAKE_LOG"
for _ in 1 2; do FAKE_UNHEALTHY=shop-worker-1 run >/dev/null; done
[ "$(count '^curl')" = 1 ] || fail "webhook back: $(count '^curl') alerts instead of one"
# A failed post of a restart alert does not stop the script.
reset
FAKE_CURL_EXIT=7 FAKE_UNHEALTHY="shop-api-1 shop-web-1" run >/dev/null || fail "webhook down on restart: exit"
[ "$(count '^docker restart')" = 2 ] || fail "webhook down on restart: not both restarted"

# 5. DRY_RUN: no restart, no webhook, no state written.
reset
out="$(DRY_RUN=true FAKE_UNHEALTHY=shop-api-1 run)" || fail "dry run: exit"
[ "$(count '^docker restart')" = 0 ] || fail "dry run: restarted"
[ "$(count '^curl')" = 0 ] || fail "dry run: alerted"
[ ! -s "$repo/logs/autoheal-restarts" ] || fail "dry run: restart recorded"
case "$out" in *"would restart shop-api-1"*) ;; *) fail "dry run: says nothing: $out" ;; esac
# Also at the limit: the alert is printed, not sent nor recorded.
for _ in 1 2 3; do echo "$(date +%s) shop-api-1" >>"$repo/logs/autoheal-restarts"; done
DRY_RUN=true FAKE_UNHEALTHY=shop-api-1 run >/dev/null
[ "$(count '^curl')" = 0 ] || fail "dry run at the limit: alerted"
[ ! -s "$repo/logs/autoheal-alerts" ] || fail "dry run at the limit: alert recorded"

echo "OK: scripts/ops/restart-unhealthy.sh"
