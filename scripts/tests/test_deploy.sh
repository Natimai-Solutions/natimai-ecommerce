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
[ "${FAKE_HEALTH:-ok}" = ok ]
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
echo "VITE_API_URL=https://api.example.invalid" >"$server/.env"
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
