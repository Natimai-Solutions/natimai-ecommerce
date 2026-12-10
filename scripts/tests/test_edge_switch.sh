#!/usr/bin/env bash
# Test of scripts/deploy/edge.sh (Cloudflare entry switch, direct access <->
# tunnel) without network or Docker: a fake `curl` plays the Cloudflare DNS API
# (state in a JSON file, `batch` transaction) and the health checks, a fake
# `docker` the read of the cloudflared container's metrics. The script runs
# from a copy of the repository's scripts, next to a throwaway root .env.
#
# Covers: state recognised (direct, tunnel, other) on the four public names
# (bare domain, www, api, admin); switching both ways in a single transaction
# without touching the zone's other records (MX, TXT); refusal, without any
# write, when the target path is down; --force; a re-run does nothing; the
# host connector (CLOUDFLARED_MODE=host); DOMAIN and TUNNEL_CADDY_IP read from
# the root .env when edge.env does not set them (edge.env wins otherwise); the
# token never appears in a process's arguments;
# the direct path is not declared down because the API root (404) or the
# filtered admin (403) fail `curl -f` (regression: only the certificate is
# checked on each name, readiness on its own route).
#
#   scripts/tests/test_edge_switch.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/repo/scripts/deploy" "$WORK/repo/scripts/lib"
cp "$ROOT/scripts/deploy/edge.sh" "$WORK/repo/scripts/deploy/"
cp "$ROOT/scripts/lib/dotenv.sh" "$WORK/repo/scripts/lib/"
SECRET="jeton-secret-de-test"

cat >"$WORK/edge.env" <<EOF
CF_API_TOKEN=$SECRET
CF_ZONE_ID=zone1
TUNNEL_ID=1111-2222
ORIGIN_IPV4=192.0.2.10
ORIGIN_IPV6=2001:db8::10
EOF
# DOMAIN comes from the root .env (edge.env does not set it).
echo 'DOMAIN="boutique.example.pf"  # root .env' >"$WORK/repo/.env"
export EDGE_ENV="$WORK/edge.env" EDGE_WAIT=2 CF_API="https://cf.test/v4"
export FAKE="$WORK" PATH="$WORK/bin:$PATH"

# Starting zone: direct access (proxied A + AAAA) on the four names, plus an
# MX and a TXT on the bare domain.
cat >"$WORK/zone.json" <<'EOF'
[
 {"id":"r1","type":"A","name":"boutique.example.pf","content":"192.0.2.10","proxied":true},
 {"id":"r2","type":"AAAA","name":"boutique.example.pf","content":"2001:db8::10","proxied":true},
 {"id":"r3","type":"A","name":"www.boutique.example.pf","content":"192.0.2.10","proxied":true},
 {"id":"r4","type":"AAAA","name":"www.boutique.example.pf","content":"2001:db8::10","proxied":true},
 {"id":"r5","type":"A","name":"api.boutique.example.pf","content":"192.0.2.10","proxied":true},
 {"id":"r6","type":"AAAA","name":"api.boutique.example.pf","content":"2001:db8::10","proxied":true},
 {"id":"r7","type":"A","name":"admin.boutique.example.pf","content":"192.0.2.10","proxied":true},
 {"id":"r8","type":"AAAA","name":"admin.boutique.example.pf","content":"2001:db8::10","proxied":true},
 {"id":"r9","type":"MX","name":"boutique.example.pf","content":"mx.example.pf","proxied":false},
 {"id":"r10","type":"TXT","name":"boutique.example.pf","content":"v=spf1 -all","proxied":false}
]
EOF

# Fake curl. Health: marker files DIRECT_DOWN, TUNNEL_DOWN, HOST_METRICS.
# API: GET dns_records?name=…, POST dns_records/batch (deletes, then posts).
# Readiness answers only on /api/v1/healthz/ready (any other API path: 404).
cat >"$WORK/bin/curl" <<'FAKE'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE/argv.log"
method=GET url="" data="" resolve="" strict=""
while [ $# -gt 0 ]; do
  case "$1" in
    -X) method="$2"; shift ;;
    --data) data="$2"; shift ;;
    -H) [ "${2#@}" != "$2" ] && cat "${2#@}" >>"$FAKE/headers.log"; shift ;;
    --resolve) resolve="$2"; shift ;;
    --max-time | -o | -w) shift ;;
    -f*) strict=1 ;;
    http*) url="$1" ;;
  esac
  shift
done
case "$url" in
  https://cf.test/v4/zones/zone1/dns_records\?name=*)
    name="${url#*name=}"; name="${name%%&*}"
    jq -c --arg n "$name" '{success: true, result: [.[] | select(.name == $n)]}' "$FAKE/zone.json" ;;
  https://cf.test/v4/zones/zone1/dns_records/batch)
    [ "$method" = POST ] || exit 1
    echo batch >>"$FAKE/writes.log"
    n="$(wc -l <"$FAKE/writes.log")"
    jq --argjson b "$data" --arg n "$n" '
      [.[] | select(.id as $i | ($b.deletes | map(.id) | index($i)) | not)]
      + ($b.posts | to_entries | map(.value + {id: "new\($n)-\(.key)"}))' \
      "$FAKE/zone.json" >"$FAKE/zone.next" && mv "$FAKE/zone.next" "$FAKE/zone.json"
    echo '{"success": true, "result": {}}' ;;
  https://cf.test/*) echo '{"success": false, "errors": [{"code": 7003, "message": "route inconnue"}]}' ;;
  http://127.0.0.1:20241/ready)
    [ -f "$FAKE/HOST_METRICS" ] && echo '{"status":200,"readyConnections":4}' || exit 7 ;;
  http://172.31.254.3:8080/api/v1/healthz/ready) [ -f "$FAKE/TUNNEL_DOWN" ] && exit 22 || exit 0 ;;
  http://172.31.254.3:8080/*) exit 22 ;;
  # Caddy moved to another subnet (TUNNEL_CADDY_IP in the root .env, step 10).
  http://172.31.250.3:8080/api/v1/healthz/ready) exit 0 ;;
  # API root (404) and admin filtered by ADMIN_ALLOWED_IPS (403): a failure for
  # curl -f only (the direct path is healthy all the same: only the
  # certificate is checked there). Down: TLS handshake failure (35).
  https://api.boutique.example.pf/ | https://admin.boutique.example.pf/)
    [ -n "$strict" ] && exit 22; [ -f "$FAKE/DIRECT_DOWN" ] && exit 35; exit 0 ;;
  # Readiness, on the direct path seen from the server (--resolve to
  # 127.0.0.1), or through Cloudflare.
  https://api.boutique.example.pf/api/v1/healthz/ready)
    [ -n "$resolve" ] && [ -f "$FAKE/DIRECT_DOWN" ] && exit 22; exit 0 ;;
  https://api.boutique.example.pf/*) exit 22 ;;
  # Other names, direct path seen from the server.
  https://*) [ -n "$resolve" ] && [ -f "$FAKE/DIRECT_DOWN" ] && exit 35; exit 0 ;;
  *) exit 6 ;;
esac
FAKE

# Fake docker: `compose … exec -T caddy wget … cloudflared:20241/ready`.
cat >"$WORK/bin/docker" <<'FAKE'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE/argv.log"
case "$*" in
  *cloudflared:20241/ready*)
    [ -f "$FAKE/TUNNEL_DOWN" ] && exit 1
    echo '{"status":200,"readyConnections":4}' ;;
esac
FAKE
chmod +x "$WORK/bin/"*

fail() { echo "✗ $*" >&2; exit 1; }
# Run from elsewhere: the script moves to the repository root itself.
edge() { (cd "$WORK" && PATH="$WORK/bin" "$WORK/repo/scripts/deploy/edge.sh" "$@"); }
types() {  # types NAME: types and targets of the name's records, sorted
  jq -r --arg n "$1" '[.[] | select(.name == $n) | "\(.type)=\(.content)"] | sort | join(" ")' "$WORK/zone.json"
}
web_types() {  # web_types NAME: the name's A, AAAA and CNAME records only
  types "$1" | tr ' ' '\n' | grep -E '^(A|AAAA|CNAME)=' | tr '\n' ' ' | sed 's/ $//'
}
writes() { [ -f "$WORK/writes.log" ] && wc -l <"$WORK/writes.log" || echo 0; }
# PATH reduced to these tools: no real curl, no openssl (the certificate's
# expiry check is skipped).
for tool in bash env jq sed cut date sleep cat wc head mv tail grep tr dirname; do
  ln -sf "$(command -v "$tool")" "$WORK/bin/$tool"
done
rm -f "$WORK/bin/openssl"

NAMES=(boutique.example.pf www.boutique.example.pf api.boutique.example.pf admin.boutique.example.pf)

# -- 1. starting state ---------------------------------------------------------
out="$(edge status)" || fail "status en échec sur deux voies saines : $out"
for n in "${NAMES[@]}"; do
  grep -q "$n *direct" <<<"$out" || fail "$n : voie directe non reconnue : $out"
done
# Regression: the API root (404) and the admin (403) must not fail the check.
grep -q "✗" <<<"$out" && fail "voie saine signalée en panne : $out"
grep -q "https://api.boutique.example.pf/$" "$WORK/argv.log" || fail "certificat de l'API non vérifié"
grep -E -- "-f[a-zA-Z]* .*https://(api|admin).boutique.example.pf/$" "$WORK/argv.log" \
  && fail "curl -f sur la racine de l'API ou de l'admin"

# -- 2. switch to the tunnel ---------------------------------------------------
edge tunnel >/dev/null || fail "bascule vers le tunnel refusée"
for n in "${NAMES[@]}"; do
  [ "$(types "$n" | tr ' ' '\n' | grep -cE '^(A|AAAA|CNAME)=')" = 1 ] || fail "$n : $(types "$n")"
  types "$n" | grep -q "CNAME=1111-2222.cfargotunnel.com" || fail "$n : $(types "$n")"
done
types boutique.example.pf | grep -q "MX=mx.example.pf" || fail "MX de l'apex supprimé"
types boutique.example.pf | grep -q "TXT=v=spf1 -all" || fail "TXT de l'apex supprimé"
[ "$(writes)" = 1 ] || fail "bascule en $(writes) écritures au lieu d'une transaction"
jq -e 'all(.[] | select(.type == "CNAME"); .proxied == true)' "$WORK/zone.json" >/dev/null \
  || fail "CNAME du tunnel non proxifié"

# -- 3. a re-run does nothing --------------------------------------------------
out="$(edge tunnel)" || fail "relance en échec"
grep -q "déjà en voie tunnel" <<<"$out" || fail "relance : pas reconnue comme déjà faite"
[ "$(writes)" = 1 ] || fail "relance : écriture inutile"

# -- 4. going back refused while the direct path is down ----------------------
touch "$WORK/DIRECT_DOWN"
if edge direct >/dev/null 2>&1; then fail "bascule vers une voie directe en panne acceptée"; fi
[ "$(writes)" = 1 ] || fail "refus : une écriture a eu lieu"
rm "$WORK/DIRECT_DOWN"

# -- 5. back to direct access --------------------------------------------------
edge direct >/dev/null || fail "retour à l'accès direct refusé"
for n in "${NAMES[@]}"; do
  [ "$(web_types "$n")" = "A=192.0.2.10 AAAA=2001:db8::10" ] || fail "$n après retour : $(types "$n")"
done
[ "$(writes)" = 2 ] || fail "retour en plusieurs écritures"

# -- 6. tunnel down: refused, then --force -------------------------------------
touch "$WORK/TUNNEL_DOWN"
if edge tunnel >/dev/null 2>&1; then fail "bascule vers un tunnel en panne acceptée"; fi
[ "$(writes)" = 2 ] || fail "refus : une écriture a eu lieu"
edge tunnel --force >/dev/null 2>&1 || fail "--force n'a pas basculé"
types admin.boutique.example.pf | grep -q CNAME || fail "--force : admin non basculé"
rm "$WORK/TUNNEL_DOWN"

# -- 7. host connector ---------------------------------------------------------
edge direct >/dev/null || fail "retour à l'accès direct refusé (2)"
echo "CLOUDFLARED_MODE=host" >>"$WORK/edge.env"
if edge tunnel >/dev/null 2>&1; then fail "mode host : tunnel accepté sans métriques de l'hôte"; fi
touch "$WORK/HOST_METRICS"
edge tunnel >/dev/null || fail "mode host : bascule refusée"
grep -q "compose.*cloudflared:20241" <(tail -n 20 "$WORK/argv.log") \
  && fail "mode host : le conteneur cloudflared a été interrogé"

# -- 8. unrecognised state -----------------------------------------------------
jq '. + [{"id":"x","type":"A","name":"api.boutique.example.pf","content":"198.51.100.1","proxied":true}]' \
  "$WORK/zone.json" >"$WORK/z" && mv "$WORK/z" "$WORK/zone.json"
out="$(edge status 2>/dev/null)" || true
grep -q "api.boutique.example.pf *autre" <<<"$out" || fail "état mixte non signalé : $out"

# -- 9. token never in an argument ---------------------------------------------
grep -qF "$SECRET" "$WORK/argv.log" && fail "jeton visible dans les arguments d'un processus"
grep -qF "Authorization: Bearer $SECRET" "$WORK/headers.log" || fail "jeton non transmis à l'API"

# -- 10. TUNNEL_CADDY_IP from the root .env, like Compose ---------------------
# The operator moved the tunnel subnet in the root .env only (guide, §3.1):
# edge.sh must check Caddy at that address, not at the default one.
echo 'TUNNEL_CADDY_IP=172.31.250.3' >>"$WORK/repo/.env"
: >"$WORK/argv.log"
out="$(edge status 2>&1)" || true
grep -q "✗ tunnel : Caddy" <<<"$out" && fail "TUNNEL_CADDY_IP du .env ignoré : $out"
grep -q "http://172.31.250.3:8080/api/v1/healthz/ready" "$WORK/argv.log" \
  || fail "Caddy non vérifié à l'adresse du .env"
# edge.env, when it sets it, wins over the root .env.
echo 'TUNNEL_CADDY_IP=172.31.254.3' >>"$WORK/edge.env"
: >"$WORK/argv.log"
edge status >/dev/null 2>&1 || true
grep -q "http://172.31.254.3:8080/api/v1/healthz/ready" "$WORK/argv.log" \
  || fail "TUNNEL_CADDY_IP d'edge.env non prioritaire"

# -- 11. certificate expiry, with GNU's date and with BusyBox's (Alpine) -----
# The real openssl reads a certificate made here; `s_client` gives it back as
# if Caddy had served it. BusyBox's date cannot read « Feb 28 21:12:12 2027
# GMT » (the form of `-enddate`): emulated by a date that refuses a month name.
if command -v openssl >/dev/null; then
  # The real tools, never the links of $WORK/bin: a fake is written over a
  # link's target otherwise (the system's own date).
  real_openssl="$(readlink -f "$(command -v openssl)")"
  cert() {  # cert DAYS: a self-signed certificate valid DAYS days
    "$real_openssl" req -x509 -newkey rsa:2048 -nodes -subj "/CN=api.boutique.example.pf" \
      -days "$1" -keyout /dev/null -out "$WORK/served.pem" 2>/dev/null
  }
  rm -f "$WORK/bin/openssl"
  cat >"$WORK/bin/openssl" <<FAKE
#!/usr/bin/env bash
if [ "\$1" = s_client ]; then cat "$WORK/served.pem"; exit 0; fi
exec "$real_openssl" "\$@"
FAKE
  chmod +x "$WORK/bin/openssl"
  gnu_date="$(readlink -f "$(command -v date)")"
  busybox_date() {
    rm -f "$WORK/bin/date"
    cat >"$WORK/bin/date" <<FAKE
#!/usr/bin/env bash
for arg in "\$@"; do
  if [[ "\$arg" =~ [A-Za-z]{3}\ +[0-9]+\ [0-9:]+\ [0-9]{4} ]]; then
    echo "date: invalid date '\$arg'" >&2; exit 1
  fi
done
exec "$gnu_date" "\$@"
FAKE
    chmod +x "$WORK/bin/date"
  }
  for flavour in gnu busybox; do
    [ "$flavour" = busybox ] && busybox_date
    cert 400
    out="$(edge status 2>&1)" || true
    grep -qE "expire le .*\(dans (399|400) jours\)" <<<"$out" || fail "$flavour : durée du certificat : $out"
    grep -q "invalid date" <<<"$out" && fail "$flavour : erreur de date : $out"
    grep -q "certificat à moins" <<<"$out" && fail "$flavour : certificat valide signalé : $out"
    cert 10
    out="$(edge status 2>&1)" || true
    grep -q "✗ direct : certificat à moins de 21 jours" <<<"$out" \
      || fail "$flavour : certificat proche de l'expiration non signalé : $out"
  done
  rm -f "$WORK/bin/openssl" "$WORK/bin/date"
  ln -s "$gnu_date" "$WORK/bin/date"
fi

echo "✓ edge.sh : état, bascules, refus et --force, relance, mode host, DOMAIN et TUNNEL_CADDY_IP du .env, racine de l'API, jeton protégé, échéance du certificat (date GNU et BusyBox)"
