#!/usr/bin/env bash
# Bascule de l'entrée Cloudflare entre l'accès direct (Cloudflare → ports 80/443
# de Caddy) et le tunnel (Cloudflare → cloudflared → Caddy :8080). Les deux voies
# restent prêtes en permanence ; seuls les enregistrements DNS proxifiés de
# <domaine>, www., api. et admin. changent, en une transaction de l'API Cloudflare. Les
# visiteurs voient les mêmes adresses Cloudflare avant et après : aucun TTL à
# attendre. Guide : docs/CLOUDFLARE_TUNNEL.md.
#
#   scripts/deploy/edge.sh status            voie en service, santé des deux voies
#   scripts/deploy/edge.sh tunnel [--force]  bascule vers le tunnel
#   scripts/deploy/edge.sh direct [--force]  bascule vers l'accès direct
#
# Sans --force, la voie visée est vérifiée avant toute écriture : une bascule
# vers une voie en panne est refusée. --force bascule quand même (vérification
# elle-même en défaut) : à utiliser en connaissance de cause.
#
# Lancé sur le serveur, sous `deploy` (dépôt dans /home/deploy/natimai-ecommerce,
# docs/DEPLOYMENT.md §8.1), d'où que ce soit : le script se place à la racine du
# dépôt. Réglages lus dans EDGE_ENV (défaut /etc/natimai-ecommerce/edge.env,
# mode 600, lisible par `deploy`) :
#   CF_API_TOKEN   jeton API Cloudflare : Zone › DNS › Edit, sur cette seule zone
#   CF_ZONE_ID     identifiant de la zone (page d'aperçu du domaine)
#   TUNNEL_ID      identifiant (UUID) du tunnel
#   ORIGIN_IPV4    adresse publique du serveur (enregistrement A de l'accès direct)
#   ORIGIN_IPV6    facultatif : enregistrement AAAA de l'accès direct
#   CLOUDFLARED_MODE   docker (défaut : conteneur du profil `tunnel`) ou host
#                  (service cloudflared de l'hôte, par exemple celui de l'accès SSH)
#   CLOUDFLARED_METRICS  en mode host : adresse des métriques du service de l'hôte
#                  (défaut 127.0.0.1:20241, voir `--metrics` dans son unité systemd)
#   TUNNEL_CADDY_IP    facultatif : adresse de Caddy sur le réseau `tunnel` ; lue
#                  dans le .env racine sinon (défaut 172.31.254.3)
#   TUNNEL_CHECK_HOST  facultatif : nom de contrôle routé en permanence par le
#                  tunnel vers l'API (vérifie la voie de bout en bout, côté Cloudflare)
#   DOMAIN         facultatif : lu dans le .env racine sinon
# Le jeton ne passe jamais en argument d'un processus (visible dans `ps`).
set -euo pipefail

EDGE_ENV="${EDGE_ENV:-/etc/natimai-ecommerce/edge.env}"
CF_API="${CF_API:-https://api.cloudflare.com/client/v4}"
# Fichiers Compose de production, comme scripts/deploy/deploy.sh : le service
# cloudflared (profil `tunnel`) et Caddy sont dans docker-compose.proxy.yml.
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.proxy.yml)
# Route de santé publique de l'API, sans cache : 200 quand base et Redis
# répondent, 503 sinon (docs/DEPLOYMENT.md §10).
HEALTH_PATH="/api/v1/healthz/ready"
# Attente de la voie publique après bascule (secondes) ; les tests la raccourcissent.
EDGE_WAIT="${EDGE_WAIT:-60}"
COMMENT="natimai-ecommerce edge.sh"

die() { echo "✗ $*" >&2; exit 1; }

usage() { sed -n '/^#   scripts/p' "$0" | sed 's/^#   //' >&2; exit 2; }

action="${1:-}"
force=0
[ "${2:-}" = "--force" ] && force=1
case "$action" in status | tunnel | direct) ;; *) usage ;; esac

cd "$(dirname "$0")/../.."
# shellcheck source=scripts/lib/dotenv.sh
. scripts/lib/dotenv.sh

[ -r "$EDGE_ENV" ] || die "réglages illisibles : $EDGE_ENV"
# shellcheck source=/dev/null
. "$EDGE_ENV"
DOMAIN="${DOMAIN:-$(dotenv_get DOMAIN .env)}"
for var in CF_API_TOKEN CF_ZONE_ID TUNNEL_ID ORIGIN_IPV4 DOMAIN; do
  [ -n "${!var:-}" ] || die "$var manquant ($EDGE_ENV)"
done
command -v jq >/dev/null || die "jq absent : apt install jq"

# Tous les noms publics servis par Caddy (infra/caddy/Caddyfile) : vitrine,
# redirection www, API, back-office. Ils changent ensemble.
NAMES=("$DOMAIN" "www.$DOMAIN" "api.$DOMAIN" "admin.$DOMAIN")
TUNNEL_TARGET="${TUNNEL_ID}.cfargotunnel.com"
CLOUDFLARED_MODE="${CLOUDFLARED_MODE:-docker}"
# Comme Compose (docker-compose.proxy.yml) : edge.env, sinon le .env racine.
TUNNEL_CADDY_IP="${TUNNEL_CADDY_IP:-$(dotenv_get TUNNEL_CADDY_IP .env)}"
TUNNEL_CADDY_IP="${TUNNEL_CADDY_IP:-172.31.254.3}"
case "$CLOUDFLARED_MODE" in docker | host) ;; *) die "CLOUDFLARED_MODE : docker ou host" ;; esac

# cf MÉTHODE CHEMIN [CORPS] : appel de l'API Cloudflare, réponse JSON sur la
# sortie ; échec (message de Cloudflare, sans le jeton) si `success` n'est pas vrai.
cf() {
  local out
  out="$(curl -sS --max-time 30 -X "$1" "${CF_API}$2" \
    -H @<(printf 'Authorization: Bearer %s\n' "$CF_API_TOKEN") \
    -H 'Content-Type: application/json' ${3:+--data "$3"})" \
    || die "API Cloudflare injoignable ($1 $2)"
  if [ "$(jq -r '.success' <<<"$out" 2>/dev/null)" != "true" ]; then
    echo "✗ API Cloudflare : $1 $2" >&2
    jq -r '.errors[]? | "  \(.code) \(.message)"' <<<"$out" >&2 2>/dev/null || true
    exit 1
  fi
  printf '%s\n' "$out"
}

# records NOM : enregistrements A, AAAA et CNAME du nom (JSON, un tableau).
records() {
  cf GET "/zones/${CF_ZONE_ID}/dns_records?name=$1&per_page=100" \
    | jq -c '[.result[] | select(.type == "A" or .type == "AAAA" or .type == "CNAME")]'
}

# mode_of ENREGISTREMENTS : tunnel, direct ou autre (état non reconnu).
mode_of() {
  jq -r --arg t "$TUNNEL_TARGET" --arg v4 "$ORIGIN_IPV4" --arg v6 "${ORIGIN_IPV6:-}" '
    if length == 1 and .[0].type == "CNAME" and .[0].content == $t and .[0].proxied then "tunnel"
    elif ([.[] | select(.type == "CNAME")] | length) == 0
      and ([.[] | select(.type == "A")] | map(.content)) == [$v4]
      and ([.[] | select(.type == "AAAA")] | map(.content)) == (if $v6 == "" then [] else [$v6] end)
      and all(.[]; .proxied) then "direct"
    else "autre" end' <<<"$1"
}

# desired MODE NOM : enregistrements à créer pour ce nom (JSON, un tableau).
desired() {
  jq -nc --arg mode "$1" --arg name "$2" --arg t "$TUNNEL_TARGET" \
    --arg v4 "$ORIGIN_IPV4" --arg v6 "${ORIGIN_IPV6:-}" --arg c "$COMMENT ($1)" '
    def rec($type; $content): {type: $type, name: $name, content: $content,
                               proxied: true, ttl: 1, comment: $c};
    if $mode == "tunnel" then [rec("CNAME"; $t)]
    else [rec("A"; $v4)] + (if $v6 == "" then [] else [rec("AAAA"; $v6)] end) end'
}

CERT_MIN_DAYS=21

# Jours avant l'expiration du certificat PEM donné ; rien si le `date` de
# l'hôte ne sait pas lire la date. Celui de GNU lit « Feb 28 21:12:12 2027
# GMT » ; celui de BusyBox (Alpine) non : il lit la forme ISO, que donne
# OpenSSL 3 (`-dateopt iso_8601`).
cert_days_left() {
  local end epoch=""
  end="$(openssl x509 -noout -enddate <<<"$1" | cut -d= -f2)"
  epoch="$(date -u -d "$end" +%s 2>/dev/null)" || epoch=""
  if [ -z "$epoch" ]; then
    end="$(openssl x509 -noout -enddate -dateopt iso_8601 <<<"$1" 2>/dev/null | cut -d= -f2)"
    end="${end%Z}"
    [ -n "$end" ] && { epoch="$(date -u -d "$end" +%s 2>/dev/null)" || epoch=""; }
  fi
  [ -n "$epoch" ] && echo $(( (epoch - $(date -u +%s)) / 86400 ))
  return 0
}

# Voie directe : Caddy répond en HTTPS sur le 443 publié, certificat valide pour
# chaque nom (curl le vérifie ; toute réponse HTTP convient : la racine de l'API
# répond 404, www redirige, l'admin peut filtrer par adresse), API prête. Depuis le
# serveur, sans Cloudflare : le pare-feu en amont (Cloud Firewall) n'est pas vu.
check_direct() {
  local ok=0 name end days pem
  for name in "${NAMES[@]}"; do
    if ! curl -sS -o /dev/null --max-time 10 --resolve "${name}:443:127.0.0.1" "https://${name}/"; then
      echo "  ✗ direct : https://${name}/ (Caddy sur le 443, certificat)" >&2; ok=1
    fi
  done
  if ! curl -fsS -o /dev/null --max-time 10 --resolve "api.${DOMAIN}:443:127.0.0.1" \
    "https://api.${DOMAIN}${HEALTH_PATH}"; then
    echo "  ✗ direct : API non prête" >&2; ok=1
  fi
  # Certificat renouvelé par le défi HTTP, qui passe aussi par le tunnel : un
  # échec ne se voit qu'à l'expiration. Alerte sous 21 jours.
  if command -v openssl >/dev/null; then
    pem="$(openssl s_client -connect 127.0.0.1:443 -servername "api.${DOMAIN}" </dev/null 2>/dev/null \
      | openssl x509 2>/dev/null)" || true
    if [ -n "$pem" ]; then
      end="$(openssl x509 -noout -enddate <<<"$pem" | cut -d= -f2)"
      days="$(cert_days_left "$pem")"
      echo "  certificat de api.${DOMAIN} : expire le ${end}${days:+ (dans ${days} jours)}"
      # Le seuil par openssl lui-même : juste quel que soit le `date` de l'hôte.
      openssl x509 -noout -checkend $((CERT_MIN_DAYS * 86400)) <<<"$pem" >/dev/null \
        || { echo "  ✗ direct : certificat à moins de ${CERT_MIN_DAYS} jours, voir le journal de Caddy" >&2; ok=1; }
    fi
  fi
  return "$ok"
}

# Voie tunnel : cloudflared connecté à Cloudflare (/ready : nombre de connexions),
# Caddy joignable à la cible du tunnel depuis l'hôte (le chemin du connecteur de
# l'hôte ; celui du conteneur passe par le même réseau), et, si un nom de contrôle
# est posé, la chaîne complète par Cloudflare.
check_tunnel() {
  local ok=0 ready="" hint conns
  if [ "$CLOUDFLARED_MODE" = docker ]; then
    ready="$("${COMPOSE[@]}" exec -T caddy wget -qO- -T 5 http://cloudflared:20241/ready 2>/dev/null)" || true
    hint="${COMPOSE[*]} logs cloudflared"
  else
    ready="$(curl -sS --max-time 5 "http://${CLOUDFLARED_METRICS:-127.0.0.1:20241}/ready" 2>/dev/null)" || true
    hint="journalctl -u cloudflared"
  fi
  # Réponse absente ou illisible : zéro connexion.
  conns="$(jq -r '.readyConnections // 0 | floor' <<<"$ready" 2>/dev/null)" || conns=0
  if [ "${conns:-0}" -gt 0 ]; then
    echo "  cloudflared (${CLOUDFLARED_MODE}) : ${conns} connexion(s) vers Cloudflare"
  else
    echo "  ✗ tunnel : cloudflared (${CLOUDFLARED_MODE}) absent ou sans connexion (${hint})" >&2; ok=1
  fi
  if ! curl -fsS -o /dev/null --max-time 5 -H "Host: api.${DOMAIN}" \
    "http://${TUNNEL_CADDY_IP}:8080${HEALTH_PATH}"; then
    echo "  ✗ tunnel : Caddy ne sert pas l'API sur http://${TUNNEL_CADDY_IP}:8080" >&2; ok=1
  fi
  if [ -n "${TUNNEL_CHECK_HOST:-}" ] \
    && ! curl -fsS -o /dev/null --max-time 10 "https://${TUNNEL_CHECK_HOST}${HEALTH_PATH}"; then
    echo "  ✗ tunnel : https://${TUNNEL_CHECK_HOST} ne répond pas (routage du tunnel chez Cloudflare)" >&2; ok=1
  fi
  return "$ok"
}

declare -A CURRENT=()
for name in "${NAMES[@]}"; do
  CURRENT[$name]="$(records "$name")"
done

current_modes() {
  local name
  for name in "${NAMES[@]}"; do
    printf '  %-28s %s\n' "$name" "$(mode_of "${CURRENT[$name]}")"
  done
}

if [ "$action" = status ]; then
  echo "→ voie en service (DNS Cloudflare)"
  current_modes
  rc=0
  echo "→ voie directe"
  check_direct && echo "  ✓ prête" || rc=1
  echo "→ voie tunnel"
  check_tunnel && echo "  ✓ prête" || rc=1
  exit "$rc"
fi

target="$action"
todo=()
for name in "${NAMES[@]}"; do
  [ "$(mode_of "${CURRENT[$name]}")" = "$target" ] || todo+=("$name")
done
if [ "${#todo[@]}" -eq 0 ]; then
  echo "✓ déjà en voie ${target}"
  exit 0
fi

echo "→ vérification de la voie ${target}"
if ! "check_${target}"; then
  [ "$force" = 1 ] || die "voie ${target} pas prête : rien n'est changé (--force pour basculer quand même)"
  echo "⚠ voie ${target} pas prête, bascule forcée (--force)" >&2
fi

# Une seule transaction pour tous les noms : Cloudflare applique les
# suppressions puis les créations, ou rien. Un nom n'est jamais sans enregistrement.
deletes='[]'
posts='[]'
for name in "${todo[@]}"; do
  deletes="$(jq -c --argjson cur "${CURRENT[$name]}" '. + [$cur[] | {id}]' <<<"$deletes")"
  posts="$(jq -c --argjson add "$(desired "$target" "$name")" '. + $add' <<<"$posts")"
done
echo "→ bascule DNS vers la voie ${target} : ${todo[*]}"
cf POST "/zones/${CF_ZONE_ID}/dns_records/batch" \
  "$(jq -nc --argjson d "$deletes" --argjson p "$posts" '{deletes: $d, posts: $p}')" >/dev/null

for name in "${NAMES[@]}"; do
  CURRENT[$name]="$(records "$name")"
done
current_modes
for name in "${NAMES[@]}"; do
  [ "$(mode_of "${CURRENT[$name]}")" = "$target" ] || die "$name n'est pas en voie ${target} après la bascule"
done

echo "→ API par Cloudflare"
deadline=$((SECONDS + EDGE_WAIT))
while [ "$SECONDS" -lt "$deadline" ]; do
  if curl -fsS -o /dev/null --max-time 5 "https://api.${DOMAIN}${HEALTH_PATH}" 2>/dev/null; then
    echo "✓ voie ${target} en service"
    exit 0
  fi
  sleep 1
done
die "https://api.${DOMAIN} ne répond pas après ${EDGE_WAIT} s en voie ${target} : vérifier, ou revenir à l'autre voie"
