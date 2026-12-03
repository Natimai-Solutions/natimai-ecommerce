#!/bin/sh
# Déploie une version publiée par .github/workflows/release.yml : images
# api, frontend et admin tirées de GHCR et vérifiées (signature cosign du
# workflow sur ce tag et ce commit), dépôt extrait sur le tag, sauvegarde de
# la base, migrations, mise en service, contrôle de santé. En cas d'échec
# après la bascule, la version précédente est remise en service.
# POSIX sh : tourne sous ash (BusyBox), dash, bash.
#
#   ./scripts/deploy/deploy.sh v1.4.0        # demande confirmation
#   ./scripts/deploy/deploy.sh v1.4.0 -y     # sans confirmation
#
# Prérequis sur le serveur (docs/DEPLOYMENT.md §8.1) : docker compose,
# cosign, `docker login ghcr.io` avec un jeton en lecture sur les paquets,
# le .env de production, le dépôt cloné avec `origin` sur GitHub.
#
# Variables facultatives :
#   REPO           owner/dépôt GitHub (défaut : déduit de l'URL d'origin)
#   IMAGE_PREFIX   préfixe des images (défaut : ghcr.io/<repo en minuscules>)
#   API_URL        origine de l'API pour le contrôle de santé (défaut :
#                  VITE_API_URL du .env, sinon depuis le conteneur api)
#   AUTO_ROLLBACK  "false" pour laisser en service une version dont le
#                  contrôle de santé échoue
set -eu

# Tout le script est lu avant de s'exécuter (bloc { … }) : le checkout du tag
# remplace ce fichier pendant qu'il tourne.
{

TAG=""
ASSUME_YES=false
for arg in "$@"; do
  case "$arg" in
    -y|--yes) ASSUME_YES=true ;;
    -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "✗ Option inconnue : $arg" >&2; exit 2 ;;
    *)
      [ -z "$TAG" ] || { echo "✗ Un seul tag attendu." >&2; exit 2; }
      TAG="$arg"
      ;;
  esac
done

# Le tag finit dans des commandes git et docker : rien d'autre que vX.Y.Z.
if ! printf '%s\n' "$TAG" | grep -Eqx 'v[0-9]+\.[0-9]+\.[0-9]+'; then
  echo "✗ Tag vX.Y.Z attendu (ex. ./scripts/deploy/deploy.sh v1.4.0)." >&2
  exit 2
fi
VERSION="${TAG#v}"

cd "$(dirname "$0")/../.."

if [ ! -f .env ]; then
  echo "✗ .env absent de $(pwd) : il reste sur le serveur, jamais dans le dépôt." >&2
  exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "✗ Modifications locales dans le dépôt : à ranger avant de déployer." >&2
  git status --short --untracked-files=no >&2
  exit 1
fi
command -v cosign >/dev/null 2>&1 || {
  echo "✗ cosign absent : l'installer avant de déployer (Alpine : apk add cosign)." >&2
  exit 1
}

# Un seul déploiement à la fois (deux lancés en même temps se marcheraient
# dessus entre la migration et la bascule).
if ! mkdir .deploy.lock 2>/dev/null; then
  echo "✗ Un déploiement est déjà en cours (.deploy.lock ; à retirer s'il a été interrompu)." >&2
  exit 1
fi
trap 'rmdir .deploy.lock 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM

if [ -z "${REPO:-}" ]; then
  REPO="$(git config --get remote.origin.url | sed -E 's#^(https://|ssh://)?(git@)?github\.com[:/]##; s#\.git$##; s#/$##')"
fi
if ! printf '%s\n' "$REPO" | grep -Eqx '[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+'; then
  echo "✗ Dépôt GitHub introuvable dans l'URL d'origin ; le donner par REPO=owner/dépôt." >&2
  exit 1
fi
IMAGE_PREFIX="${IMAGE_PREFIX:-ghcr.io/$(printf '%s' "$REPO" | tr '[:upper:]' '[:lower:]')}"
IMAGE_TAG="$VERSION"
export IMAGE_PREFIX IMAGE_TAG

compose_local() {
  docker compose -f docker-compose.yml -f docker-compose.prod.yml \
    -f docker-compose.proxy.yml "$@"
}
compose() {
  compose_local -f docker-compose.images.yml "$@"
}

echo "→ Récupération des tags"
git fetch --quiet --tags --force origin
TARGET="$(git rev-parse -q --verify "refs/tags/$TAG^{commit}" || true)"
if [ -z "$TARGET" ]; then
  echo "✗ Tag $TAG inconnu sur origin." >&2
  exit 1
fi

PREVIOUS="$(git rev-parse HEAD)"
PREVIOUS_TAG=""
[ -f .deployed_tag ] && PREVIOUS_TAG="$(cat .deployed_tag)"

echo
echo "Version en service : ${PREVIOUS_TAG:-construite sur le serveur} ($(echo "$PREVIOUS" | cut -c1-12))"
echo "Version à déployer : $TAG ($(echo "$TARGET" | cut -c1-12))"
if [ "$TARGET" != "$PREVIOUS" ]; then
  echo
  echo "Commits :"
  git log --oneline --no-merges "$PREVIOUS..$TARGET" | head -40
  MIGRATIONS="$(git diff --name-only --diff-filter=A "$PREVIOUS" "$TARGET" -- backend/app/alembic/versions/)"
  if [ -n "$MIGRATIONS" ]; then
    echo
    echo "Nouvelles migrations :"
    echo "$MIGRATIONS" | sed 's/^/  /'
  fi
  if ! git diff --quiet "$PREVIOUS" "$TARGET" -- .env.example 'docker-compose*.yml' 'Caddyfile*'; then
    echo
    echo "⚠ .env.example, compose ou Caddyfile ont changé : relire le diff et le CHANGELOG."
  fi
fi
echo
if [ "$ASSUME_YES" != true ]; then
  if [ ! -t 0 ]; then
    echo "✗ Pas de terminal pour confirmer : relancer avec -y." >&2
    exit 1
  fi
  printf 'Déployer %s ? [o/N] ' "$TAG"
  read -r answer
  case "$answer" in o|O|y|Y) ;; *) echo "Abandon."; exit 0 ;; esac
fi

# Avant la bascule, revenir au commit de départ laisse le serveur tel qu'il
# était : les conteneurs en service n'ont pas bougé.
PREVIOUS_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
back_to_previous_checkout() {
  if [ "$PREVIOUS_BRANCH" != HEAD ]; then
    git checkout --quiet "$PREVIOUS_BRANCH"
  else
    git checkout --quiet --detach "$PREVIOUS"
  fi
}
abort() {
  echo "✗ $1" >&2
  back_to_previous_checkout || true
  echo "  Rien n'a changé en service ; dépôt revenu sur $(echo "$PREVIOUS" | cut -c1-12)." >&2
  exit 1
}

# Les fichiers compose et le Caddyfile viennent du tag, les images de GHCR.
git checkout --quiet --detach "$TARGET"

echo "→ Images $IMAGE_PREFIX/{api,frontend,admin}:$IMAGE_TAG"
# Toutes les images de la pile, tierces comprises (postgres, redis, caddy,
# clamav) : leurs tags flottants doivent être rafraîchis eux aussi.
compose pull --quiet || abort "Images introuvables (release.yml a-t-il publié $TAG ? docker login ghcr.io fait ?)."

echo "→ Signatures (cosign : release.yml sur $TAG, commit $(echo "$TARGET" | cut -c1-12))"
# On vérifie l'empreinte de l'image tirée, pas le tag : c'est elle que
# compose lance (« up --no-build » ne retire pas une image présente).
identity="$(printf '%s' "$REPO" | sed 's/\./\\./g')"
tag_re="$(printf '%s' "$TAG" | sed 's/\./\\./g')"
for image in api frontend admin; do
  ref="$IMAGE_PREFIX/$image:$IMAGE_TAG"
  digest="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$ref" \
    | grep -F "$IMAGE_PREFIX/$image@sha256:" | head -n 1 || true)"
  [ -n "$digest" ] || abort "Empreinte de $ref introuvable après le tirage."
  cosign verify "$digest" \
    --certificate-identity-regexp "(?i)^https://github\.com/$identity/\.github/workflows/release\.yml@refs/tags/$tag_re\$" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --certificate-github-workflow-sha "$TARGET" >/dev/null \
    || abort "Signature de $ref invalide ou absente : rien n'est déployé."
  echo "✓ $image"
done

echo "→ Sauvegarde de la base avant migration"
mkdir -p backups
DUMP="backups/pre_deploy_${VERSION}_$(date +%Y%m%d_%H%M%S).dump"
if compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  # Données des clients : lisible par le seul propriétaire.
  (umask 077; : > "$DUMP.part")
  compose exec -T postgres sh -c \
    'pg_dump -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-fastapi_ecommerce}" -Fc' \
    > "$DUMP.part" || true
  if head -c 5 "$DUMP.part" | grep -q PGDMP; then
    mv "$DUMP.part" "$DUMP"
    echo "✓ $DUMP"
  else
    rm -f "$DUMP.part"
    abort "Sauvegarde avant migration invalide."
  fi
elif [ -n "$PREVIOUS_TAG" ]; then
  # Une version tourne déjà : une base arrêtée n'est pas un premier
  # déploiement, et migrer sans dump enlève le filet.
  abort "La base n'est pas démarrée alors qu'une version est déployée ($PREVIOUS_TAG)."
else
  echo "  (base pas encore démarrée : premier déploiement, rien à sauvegarder)"
  DUMP=""
fi

echo "→ Migrations et données initiales"
# Toujours AVANT le nouveau code (alembic upgrade head + initial_data,
# idempotents). Un échec ici laisse l'ancienne version en service.
compose run --rm --no-build migrate || abort "Les migrations ont échoué : l'ancienne version tourne toujours."

# Après la bascule : remettre la version précédente en service. Les
# migrations sont additives, l'ancien code tourne sur le schéma migré ; sinon,
# restaurer le dump pris avant la migration.
rollback() {
  echo "✗ $1" >&2
  if [ "${AUTO_ROLLBACK:-true}" = false ]; then
    echo "  AUTO_ROLLBACK=false : $TAG reste en service." >&2
  else
    back_to_previous_checkout || true
    if [ -n "$PREVIOUS_TAG" ]; then
      echo "→ Retour à $PREVIOUS_TAG" >&2
      IMAGE_TAG="$PREVIOUS_TAG" compose up -d --no-build --remove-orphans >&2 \
        || echo "✗ Le retour arrière a échoué lui aussi : intervention manuelle." >&2
    else
      # Version précédente construite sur le serveur (update.sh) : ses
      # images locales sont toujours là.
      echo "→ Retour aux images construites sur le serveur ($(echo "$PREVIOUS" | cut -c1-12))" >&2
      compose_local up -d --no-build --remove-orphans >&2 \
        || echo "✗ Le retour arrière a échoué lui aussi : intervention manuelle." >&2
    fi
  fi
  if [ -n "$DUMP" ]; then
    echo "  Base sauvegardée avant migration : $DUMP" >&2
    echo "  (./scripts/backup/restore.sh --production $DUMP si le schéma doit revenir)" >&2
  fi
  exit 1
}

echo "→ Mise en service"
if ! compose up -d --no-build --remove-orphans; then
  compose ps >&2 || true
  compose logs --tail 80 api >&2 || true
  rollback "La mise en service a échoué."
fi

if [ -z "${API_URL:-}" ]; then
  API_URL="$(sed -n 's/^VITE_API_URL=//p' .env | tail -n 1 | tr -d "\"' ")"
fi
ready() {
  if [ -n "$API_URL" ]; then
    curl -fsS --max-time 5 "$API_URL/api/v1/healthz/ready" >/dev/null 2>&1
  else
    compose exec -T --index 1 api curl -fsS --max-time 5 \
      http://localhost:8000/api/v1/healthz/ready >/dev/null 2>&1
  fi
}
echo "→ Contrôle de santé ${API_URL:-(depuis le conteneur api)}"
attempt=1
until ready; do
  if [ "$attempt" -ge 30 ]; then
    compose ps >&2 || true
    compose logs --tail 80 api >&2 || true
    rollback "L'API ne répond pas « ready » après 5 min."
  fi
  attempt=$((attempt + 1))
  sleep "${HEALTH_INTERVAL:-10}"
done
echo "✓ API prête"

echo "$IMAGE_TAG" > .deployed_tag
# Images sans tag ; les 5 derniers dumps suffisent (la sauvegarde
# quotidienne garde l'historique).
docker image prune -f >/dev/null || true
ls -1t backups/pre_deploy_*.dump 2>/dev/null | tail -n +6 | while read -r old; do
  rm -f "$old"
done

echo
echo "✓ Déployé : $TAG (précédent : ${PREVIOUS_TAG:-$(echo "$PREVIOUS" | cut -c1-12)})"
echo "  Le dépôt reste sur le tag (HEAD détachée) ; update.sh demande d'abord : git checkout main"
exit 0
}
