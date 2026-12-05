#!/usr/bin/env bash
# Test of scripts/deploy/deploy.sh without Docker, network or registry: fake
# `docker`, `cosign` and `curl` log their calls and answer what the script
# asks; git is real, on a throwaway clone whose `origin` carries the tags.
#
# The fake docker keeps the image the `api` container runs (set by `up`), and
# refuses compose flags that do not exist (`run --no-build` broke every
# migration once).
#
# Covers: a malformed tag, cosign 2, local changes and a running deploy are
# refused; a deploy checks the tag out, verifies each image by digest against
# release.yml on that tag and commit, dumps the database, migrates before
# switching, records `.deployed_tag`; a bad signature or a failed dump
# changes nothing and puts the repository back on its branch; a failed health
# check, or a hang-up during it, goes back to the version that was running
# (read on the container, not in a stale `.deployed_tag`), or to the images
# built on the server; going back to an older tag skips the migrations.
# Frontend images built for another API origin than the .env's (label) stop
# the deploy before any migration; images without the label (older releases)
# go on, and a storefront that does not answer, or whose scripts call another
# API origin (a trailing « / » in the .env is not another origin), or an admin that does not answer, is rolled back. Redeploying
# the running version says so.
#
#   scripts/tests/test_deploy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export FAKE_LOG="$WORK/calls.log" FAKE_STATE="$WORK/state"
mkdir -p "$WORK/bin" "$FAKE_STATE"

cat >"$WORK/bin/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker IMAGE_TAG=${IMAGE_TAG:-} $*" >>"$FAKE_LOG"
state="$FAKE_STATE/running_api"
if [ "$1" = compose ]; then
  shift
  images=false
  while [ "${1:-}" = -f ]; do
    [ "$2" = docker-compose.images.yml ] && images=true
    shift 2
  done
  sub="$1"; shift
  # Flags each subcommand accepts in compose v2: anything else is a bug.
  case "$sub" in
    pull) allowed="--quiet" ;;
    run) allowed="--rm" ;;
    up) allowed="-d --no-build --remove-orphans" ;;
    ps) allowed="-q --status --services" ;;
    exec) allowed="-T --index" ;;
    logs) allowed="--tail" ;;
    *) echo "fake docker: unexpected compose $sub" >&2; exit 2 ;;
  esac
  # Options up to the first service name (what follows goes to the container).
  value=false
  for a in "$@"; do
    if [ "$value" = true ]; then value=false; continue; fi
    case "$a" in
      --tail|--index|--status) value=true ;;
      -*) ;;
      *) break ;;
    esac
    case " $allowed " in *" $a "*) ;; *) echo "unknown flag: $a" >&2; exit 2 ;; esac
  done
  case "$sub $*" in
    "up "*)
      if [ "$images" = true ]; then echo "$IMAGE_PREFIX/api:$IMAGE_TAG" >"$state"
      else echo "natimai-ecommerce-api" >"$state"; fi
      ;;
    "ps -q api") [ -s "$state" ] && echo container-api ;;
    "ps --status running --services") echo postgres ;;
    "exec -T postgres "*)
      printf 'PGDMP fake dump'
      [ "${FAKE_DUMP:-ok}" = ok ]
      exit
      ;;
  esac
  exit 0
fi
case "$*" in
  # The API origin the frontend images were built for (unset: the .env's;
  # empty: an image without the label, as published before it existed).
  "image inspect --format {{index .Config.Labels "*)
    printf '%s\n' "${FAKE_BAKED_API_URL-https://api.example.invalid}" ;;
  "image inspect "*) ref="${*: -1}"; echo "${ref%:*}@sha256:0123abcd" ;;
  "inspect --format {{.Config.Image}} container-api") cat "$state" ;;
esac
exit 0
FAKE

cat >"$WORK/bin/cosign" <<'FAKE'
#!/usr/bin/env bash
if [ "$1" = version ]; then echo "GitVersion:    ${FAKE_COSIGN_VERSION:-v3.0.2}"; exit 0; fi
echo "cosign $*" >>"$FAKE_LOG"
[ "${FAKE_COSIGN:-ok}" = ok ]
FAKE

cat >"$WORK/bin/curl" <<'FAKE'
#!/usr/bin/env bash
echo "curl $*" >>"$FAKE_LOG"
url="${*: -1}" out=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; esac
  shift
done
case "$url" in
  */api/v1/healthz/ready) [ "${FAKE_HEALTH:-ok}" = ok ] ;;
  https://admin.*) printf '%s' "${FAKE_ADMIN_CODE:-200}" ;;
  # The storefront's scripts: the API origin its build baked in.
  */assets/api-*.js) printf 'const e=Nr({baseUrl:"%s"});' "${FAKE_SITE_API_URL:-https://api.example.invalid}" ;;
  */assets/*.js) printf 'console.log(1)' ;;
  https://shop.example.invalid/)
    [ "${FAKE_SITE:-ok}" = ok ] || exit 22
    page='<html><head><script type=module crossorigin src=/assets/index-z7YQ.js></script><link rel=modulepreload crossorigin href=/assets/api-Dqvz.js></head></html>'
    if [ -n "$out" ]; then printf '%s' "$page" >"$out"; else printf '%s' "$page"; fi
    ;;
  *) exit 6 ;;
esac
FAKE
chmod +x "$WORK/bin/"*
export PATH="$WORK/bin:$PATH"
export HEALTH_INTERVAL=0

git_q() { git -c user.name=t -c user.email=t@example.invalid "$@" >/dev/null; }

# Origin: three tagged versions, each with the script under test.
origin="$WORK/origin"
git init -q -b main "$origin"
mkdir -p "$origin/scripts/deploy"
cp "$ROOT/scripts/deploy/deploy.sh" "$origin/scripts/deploy/deploy.sh"
for v in 1.0.0 1.1.0 1.2.0 1.3.0; do
  echo "$v" >"$origin/VERSION"
  git_q -C "$origin" add -A
  git_q -C "$origin" commit -m "release $v"
  git_q -C "$origin" tag "v$v"
done

server="$WORK/server"
git clone -q "$origin" "$server"
git -C "$server" remote set-url origin "https://github.com/Natimai-Solutions/natimai-ecommerce.git"
git -C "$server" config "url.$origin.insteadOf" "https://github.com/Natimai-Solutions/natimai-ecommerce.git"
git -C "$server" checkout -q v1.0.0 -B main
printf 'DOMAIN=shop.example.invalid\nVITE_API_URL="https://api.example.invalid" # API\n' >"$server/.env"
export IMAGE_PREFIX_EXPECTED=ghcr.io/natimai-solutions/natimai-ecommerce
# In service: v1.0.0 from GHCR; .deployed_tag is stale (another deploy mode).
echo "$IMAGE_PREFIX_EXPECTED/api:1.0.0" >"$FAKE_STATE/running_api"
echo "0.9.0" >"$server/.deployed_tag"

fail() { echo "FAIL: $*" >&2; exit 1; }
deploy() { (cd "$server" && ./scripts/deploy/deploy.sh "$@"); }
head_of() { git -C "$server" rev-parse "$1^{commit}"; }

# 1. Malformed tag.
: >"$FAKE_LOG"
rc=0; deploy 'v1.1.0;rm' -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 2 ] || fail "malformed tag: exit $rc"
[ ! -s "$FAKE_LOG" ] || fail "malformed tag: commands were run"

# 2. Non-interactive run without -y.
rc=0; deploy v1.1.0 </dev/null >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "no -y without a terminal: exit $rc"
[ "$(git -C "$server" rev-parse HEAD)" = "$(head_of v1.0.0)" ] || fail "no -y: HEAD moved"

# 2b. cosign 2 cannot read the signatures release.yml makes.
rc=0; FAKE_COSIGN_VERSION=v2.4.1 deploy v1.1.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "cosign 2: exit $rc"

# 3. Bad signature: nothing switches, back on the branch.
: >"$FAKE_LOG"
rc=0; FAKE_COSIGN=bad deploy v1.1.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "bad signature: exit $rc"
[ "$(git -C "$server" rev-parse --abbrev-ref HEAD)" = main ] || fail "bad signature: not back on main"
grep -q " run --rm --no-build migrate" "$FAKE_LOG" && fail "bad signature: migrated"
grep -q " up -d" "$FAKE_LOG" && fail "bad signature: switched"
[ "$(cat "$server/.deployed_tag")" = 0.9.0 ] || fail "bad signature: .deployed_tag changed"
[ ! -d "$server/.deploy.lock" ] || fail "bad signature: lock left behind"

# 3b. pg_dump fails after writing its header: nothing migrates.
: >"$FAKE_LOG"
rc=0; FAKE_DUMP=bad deploy v1.1.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "failed dump: exit $rc"
grep -q " run --rm migrate" "$FAKE_LOG" && fail "failed dump: migrated"
[ "$(git -C "$server" rev-parse --abbrev-ref HEAD)" = main ] || fail "failed dump: not back on main"
ls "$server"/backups/pre_deploy_*.dump >/dev/null 2>&1 && fail "failed dump: truncated dump kept"

# 4. Deploy v1.1.0.
: >"$FAKE_LOG"
deploy v1.1.0 -y >/dev/null 2>&1 || fail "deploy v1.1.0 failed"
[ "$(git -C "$server" rev-parse HEAD)" = "$(head_of v1.1.0)" ] || fail "deploy: HEAD is not v1.1.0"
[ "$(cat "$server/.deployed_tag")" = 1.1.0 ] || fail "deploy: .deployed_tag"
for image in api frontend admin; do
  grep -q "^cosign verify ghcr.io/natimai-solutions/natimai-ecommerce/$image@sha256:0123abcd " "$FAKE_LOG" \
    || fail "deploy: $image not verified by digest"
done
grep -qF -- "release\.yml@refs/tags/v1\.1\.0\$ " "$FAKE_LOG" || fail "deploy: identity not bound to the tag"
grep -qF -- "--certificate-github-workflow-sha $(head_of v1.1.0)" "$FAKE_LOG" || fail "deploy: identity not bound to the commit"
grep -q "IMAGE_TAG=1.1.0 compose .*-f docker-compose.images.yml pull" "$FAKE_LOG" || fail "deploy: no pull"
order="$(grep -nE ' (pull|exec -T postgres|run --rm migrate|up -d)' "$FAKE_LOG" | grep -oE 'pull|exec -T postgres|migrate|up -d' | tr '\n' ' ')"
[ "$order" = "pull exec -T postgres migrate up -d " ] || fail "deploy: wrong order: $order"
ls "$server"/backups/pre_deploy_1.1.0_*.dump >/dev/null 2>&1 || fail "deploy: no pre-deploy dump"
grep -q "^curl .*https://api.example.invalid/api/v1/healthz/ready" "$FAKE_LOG" || fail "deploy: no health check"
grep -q "^curl .*https://shop.example.invalid/\$" "$FAKE_LOG" || fail "deploy: storefront not checked"
grep -q "^curl .*https://admin.shop.example.invalid/\$" "$FAKE_LOG" || fail "deploy: admin not checked"
grep -q "^curl .*https://shop.example.invalid/assets/api-Dqvz.js" "$FAKE_LOG" || fail "deploy: storefront scripts not checked"

# 4b. Redeploying the running version says so.
: >"$FAKE_LOG"
out="$(deploy v1.1.0 -y 2>&1)" || fail "redeploy v1.1.0 failed: $out"
grep -qF "Version en service : v1.1.0" <<<"$out" || fail "redeploy: running version not shown as v1.1.0"
grep -qF "✓ Déployé : v1.1.0 (même version, redéployée)" <<<"$out" || fail "redeploy: message: $out"

# 4c. Frontend images built for another API origin (v1.0.1): nothing
# migrates or switches, the repository goes back on its branch.
git -C "$server" checkout -q main
: >"$FAKE_LOG"
rc=0; out="$(FAKE_BAKED_API_URL=https://shop.example.invalid deploy v1.2.0 -y 2>&1)" || rc=$?
[ "$rc" = 1 ] || fail "label mismatch: exit $rc"
grep -qF "construite pour l'API https://shop.example.invalid" <<<"$out" || fail "label mismatch: message: $out"
grep -qF "VITE_API_URL=https://api.example.invalid" <<<"$out" || fail "label mismatch: .env value not shown"
grep -q " exec -T postgres" "$FAKE_LOG" && fail "label mismatch: dumped"
grep -q " run --rm migrate" "$FAKE_LOG" && fail "label mismatch: migrated"
grep -q " up -d" "$FAKE_LOG" && fail "label mismatch: switched"
[ "$(git -C "$server" rev-parse --abbrev-ref HEAD)" = main ] || fail "label mismatch: not back on main"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.1.0" "$FAKE_STATE/running_api" || fail "label mismatch: 1.1.0 no longer running"

# 4d. Same origin written with a trailing slash: goes on.
: >"$FAKE_LOG"
FAKE_BAKED_API_URL=https://api.example.invalid/ deploy v1.2.0 -y >/dev/null 2>&1 || fail "label with slash: failed"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.2.0" "$FAKE_STATE/running_api" || fail "label with slash: 1.2.0 not running"
deploy v1.1.0 -y >/dev/null 2>&1 || fail "back to v1.1.0 failed"

# 4d'. The .env writes the origin with a trailing slash, the bundle without:
# the storefront check after the switch still finds it.
cp "$server/.env" "$WORK/env.bak"
printf 'DOMAIN=shop.example.invalid\nVITE_API_URL=https://api.example.invalid/\n' >"$server/.env"
out="$(deploy v1.2.0 -y 2>&1)" || fail ".env with slash: $out"
grep -qF "✓ La vitrine appelle https://api.example.invalid" <<<"$out" || fail ".env with slash: message: $out"
cp "$WORK/env.bak" "$server/.env"
deploy v1.1.0 -y >/dev/null 2>&1 || fail "back to v1.1.0 failed"

# 4e. Images without the label whose storefront calls another origin: the
# check after the switch catches it and puts v1.1.0 back.
: >"$FAKE_LOG"
rc=0; out="$(FAKE_BAKED_API_URL='' FAKE_SITE_API_URL=https://shop.example.invalid deploy v1.2.0 -y 2>&1)" || rc=$?
[ "$rc" = 1 ] || fail "unlabelled bad origin: exit $rc"
grep -qF "sans étiquette" <<<"$out" || fail "unlabelled: no warning"
grep -qF "n'appellent pas https://api.example.invalid" <<<"$out" || fail "unlabelled bad origin: message: $out"
grep -q "IMAGE_TAG=1.1.0 compose .*-f docker-compose.images.yml up -d --no-build" "$FAKE_LOG" \
  || fail "unlabelled bad origin: v1.1.0 not put back"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.1.0" "$FAKE_STATE/running_api" || fail "unlabelled bad origin: 1.1.0 not running"

# 4f. Storefront down after the switch: rolled back.
git -C "$server" checkout -q main
: >"$FAKE_LOG"
rc=0; out="$(FAKE_SITE=bad deploy v1.2.0 -y 2>&1)" || rc=$?
[ "$rc" = 1 ] || fail "storefront down: exit $rc"
grep -qF "La vitrine ne répond pas" <<<"$out" || fail "storefront down: message: $out"
grep -qF "→ Retour à v1.1.0" <<<"$out" || fail "storefront down: previous version not shown as v1.1.0"
grep -q "IMAGE_TAG=1.1.0 compose .*-f docker-compose.images.yml up -d --no-build" "$FAKE_LOG" \
  || fail "storefront down: v1.1.0 not put back"
[ "$(git -C "$server" rev-parse --abbrev-ref HEAD)" = main ] || fail "storefront down: not back on main"

# 4g. Admin down: rolled back; a 403 only passes when ADMIN_ALLOWED_IPS
# restricts it (the server need not be in the list).
: >"$FAKE_LOG"
rc=0; FAKE_ADMIN_CODE=502 deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "admin down: exit $rc"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.1.0" "$FAKE_STATE/running_api" || fail "admin down: 1.1.0 not running"
rc=0; FAKE_ADMIN_CODE=403 deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "admin 403 without ADMIN_ALLOWED_IPS: exit $rc"
cp "$server/.env" "$WORK/env.bak"
echo "ADMIN_ALLOWED_IPS=203.0.113.0/24" >>"$server/.env"
out="$(FAKE_ADMIN_CODE=403 deploy v1.2.0 -y 2>&1)" || fail "admin 403 with ADMIN_ALLOWED_IPS: $out"
grep -qF "✓ Déployé : v1.2.0 (précédent : v1.1.0)" <<<"$out" || fail "previous version label: $out"
cp "$WORK/env.bak" "$server/.env"
deploy v1.1.0 -y >/dev/null 2>&1 || fail "back to v1.1.0 failed"

# 5. Health check fails on v1.2.0: back to v1.1.0 (the running container,
# not .deployed_tag, says which).
echo "0.9.0" >"$server/.deployed_tag"
: >"$FAKE_LOG"
rc=0; FAKE_HEALTH=bad deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "rollback: exit $rc"
grep -q "IMAGE_TAG=1.1.0 compose .*-f docker-compose.images.yml up -d --no-build" "$FAKE_LOG" \
  || fail "rollback: v1.1.0 not put back"
[ "$(git -C "$server" rev-parse HEAD)" = "$(head_of v1.1.0)" ] || fail "rollback: HEAD not back on v1.1.0"
grep -q "IMAGE_TAG=0.9.0" "$FAKE_LOG" && fail "rollback: trusted the stale .deployed_tag"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.1.0" "$FAKE_STATE/running_api" || fail "rollback: 1.1.0 not running"
grep -q "^curl .*https://shop.example.invalid/" "$FAKE_LOG" && fail "rollback: storefront checked before the API was ready"

# 5b. Hang-up (SSH dropped) during the health check: same rollback, no lock left.
: >"$FAKE_LOG"
(cd "$server" && FAKE_HEALTH=bad HEALTH_INTERVAL=1 exec ./scripts/deploy/deploy.sh v1.2.0 -y >/dev/null 2>&1) &
pid=$!
for _ in $(seq 1 100); do grep -q "^curl" "$FAKE_LOG" && break; sleep 0.1; done
kill -HUP "$pid"
rc=0; wait "$pid" || rc=$?
[ "$rc" = 1 ] || fail "hang-up: exit $rc"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.1.0" "$FAKE_STATE/running_api" || fail "hang-up: 1.1.0 not put back"
[ ! -d "$server/.deploy.lock" ] || fail "hang-up: lock left behind"
[ "$(git -C "$server" rev-parse HEAD)" = "$(head_of v1.1.0)" ] || fail "hang-up: HEAD not back on v1.1.0"

# 5c. Going back from v1.3.0 to v1.2.0: no migrations.
deploy v1.3.0 -y >/dev/null 2>&1 || fail "deploy v1.3.0 failed"
: >"$FAKE_LOG"
deploy v1.2.0 -y >/dev/null 2>&1 || fail "back to v1.2.0 failed"
grep -q " run --rm migrate" "$FAKE_LOG" && fail "going back: migrated"
grep -q "$IMAGE_PREFIX_EXPECTED/api:1.2.0" "$FAKE_STATE/running_api" || fail "going back: 1.2.0 not running"

# 6. Images built on the server (update.sh) in service: back to them.
git -C "$server" checkout -q main
echo "natimai-ecommerce-api" >"$FAKE_STATE/running_api"
: >"$FAKE_LOG"
rc=0; FAKE_HEALTH=bad deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "local rollback: exit $rc"
[ "$(cat "$FAKE_STATE/running_api")" = natimai-ecommerce-api ] || fail "local rollback: still on GHCR images"
[ "$(git -C "$server" rev-parse --abbrev-ref HEAD)" = main ] || fail "local rollback: not back on main"

# 7. Local changes and a deploy already running are refused.
echo changed >>"$server/VERSION"
rc=0; deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "dirty tree: exit $rc"
git -C "$server" checkout -q -- VERSION
mkdir "$server/.deploy.lock"
rc=0; deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "lock: exit $rc"
[ -d "$server/.deploy.lock" ] || fail "lock: removed someone else's lock"

echo "OK: scripts/deploy/deploy.sh"
