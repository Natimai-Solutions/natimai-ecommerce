#!/usr/bin/env bash
# Test of scripts/deploy/deploy.sh without Docker, network or registry: fake
# `docker`, `cosign` and `curl` log their calls and answer what the script
# asks; git is real, on a throwaway clone whose `origin` carries the tags.
#
# Covers: a malformed tag is refused; a deploy checks the tag out, verifies
# each image by digest against release.yml on that tag and commit, dumps the
# database, migrates before switching, records `.deployed_tag`; a bad
# signature changes nothing and puts the repository back on its branch; a
# failed health check goes back to the previous tag, or to the images built
# on the server when there is none; local changes and a running deploy are
# refused.
#
#   scripts/tests/test_deploy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export FAKE_LOG="$WORK/calls.log"
mkdir -p "$WORK/bin"

cat >"$WORK/bin/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker IMAGE_TAG=${IMAGE_TAG:-} $*" >>"$FAKE_LOG"
args="$*"
case "$args" in
  "image inspect "*)
    ref="${*: -1}"
    echo "${ref%:*}@sha256:0123abcd"
    ;;
  *" ps --status running --services"*) echo postgres ;;
  *" exec -T postgres "*) printf 'PGDMP fake dump' ;;
esac
exit 0
FAKE

cat >"$WORK/bin/cosign" <<'FAKE'
#!/usr/bin/env bash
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
for v in 1.0.0 1.1.0 1.2.0; do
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
echo "1.0.0" >"$server/.deployed_tag"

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

# 3. Bad signature: nothing switches, back on the branch.
: >"$FAKE_LOG"
rc=0; FAKE_COSIGN=bad deploy v1.1.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "bad signature: exit $rc"
[ "$(git -C "$server" rev-parse --abbrev-ref HEAD)" = main ] || fail "bad signature: not back on main"
grep -q " run --rm --no-build migrate" "$FAKE_LOG" && fail "bad signature: migrated"
grep -q " up -d" "$FAKE_LOG" && fail "bad signature: switched"
[ "$(cat "$server/.deployed_tag")" = 1.0.0 ] || fail "bad signature: .deployed_tag changed"
[ ! -d "$server/.deploy.lock" ] || fail "bad signature: lock left behind"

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
order="$(grep -nE ' (pull|exec -T postgres|run --rm --no-build migrate|up -d)' "$FAKE_LOG" | grep -oE 'pull|exec -T postgres|migrate|up -d' | tr '\n' ' ')"
[ "$order" = "pull exec -T postgres migrate up -d " ] || fail "deploy: wrong order: $order"
ls "$server"/backups/pre_deploy_1.1.0_*.dump >/dev/null 2>&1 || fail "deploy: no pre-deploy dump"
grep -q "^curl .*https://api.example.invalid/api/v1/healthz/ready" "$FAKE_LOG" || fail "deploy: no health check"

# 5. Health check fails on v1.2.0: back to v1.1.0.
: >"$FAKE_LOG"
rc=0; FAKE_HEALTH=bad deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "rollback: exit $rc"
grep -q "IMAGE_TAG=1.1.0 compose .*-f docker-compose.images.yml up -d --no-build" "$FAKE_LOG" \
  || fail "rollback: v1.1.0 not put back"
[ "$(git -C "$server" rev-parse HEAD)" = "$(head_of v1.1.0)" ] || fail "rollback: HEAD not back on v1.1.0"
[ "$(cat "$server/.deployed_tag")" = 1.1.0 ] || fail "rollback: .deployed_tag changed"

# 6. No previous tag (images built on the server): back to the local images.
git -C "$server" checkout -q main
rm -f "$server/.deployed_tag"
: >"$FAKE_LOG"
rc=0; FAKE_HEALTH=bad deploy v1.2.0 -y >/dev/null 2>&1 || rc=$?
[ "$rc" = 1 ] || fail "local rollback: exit $rc"
grep -E " up -d --no-build" "$FAKE_LOG" | tail -n 1 | grep -q "docker-compose.images.yml" \
  && fail "local rollback: still on GHCR images"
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
