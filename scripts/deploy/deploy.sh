#!/bin/sh
# Déploie une version publiée par .github/workflows/release.yml : images
# api, frontend et admin tirées de GHCR et vérifiées (signature cosign du
# workflow sur ce tag et ce commit), dépôt extrait sur le tag, sauvegarde de
# la base, migrations, mise en service, contrôle de santé (API, vitrine et
# admin par leurs adresses publiques). Avant la bascule, l'origine de l'API
# figée dans les images des frontends (étiquette) doit être celle du .env.
# En cas d'échec après la bascule, la version précédente est remise en
# service.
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
    -h|--help) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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
  echo "✗ cosign absent : l'installer avant de déployer (docs/DEPLOYMENT.md §8.1)." >&2
  exit 1
}
# release.yml signe avec cosign 3 (format « bundle ») : un cosign 2 ne trouve
# pas la signature et refuserait toutes les versions.
cosign_major="$(cosign version 2>/dev/null | sed -n 's/^GitVersion:[[:space:]]*v\{0,1\}\([0-9][0-9]*\)\..*/\1/p' | head -n 1)"
if [ -z "$cosign_major" ] || [ "$cosign_major" -lt 3 ]; then
  echo "✗ cosign 3 ou plus requis (installé : $(cosign version 2>/dev/null | sed -n 's/^GitVersion:[[:space:]]*//p' | head -n 1)) ; voir docs/DEPLOYMENT.md §8.1." >&2
  exit 1
fi

# Avant la bascule, revenir au commit de départ laisse le serveur tel qu'il
# était : les conteneurs en service n'ont pas bougé.
back_to_previous_checkout() {
  if [ "$PREVIOUS_BRANCH" != HEAD ]; then
    git checkout --quiet "$PREVIOUS_BRANCH"
  else
    git checkout --quiet --detach "$PREVIOUS"
  fi
}
abort() {
  STAGE=finished
  echo "✗ $1" >&2
  back_to_previous_checkout || true
  echo "  Rien n'a changé en service ; dépôt revenu sur $(echo "$PREVIOUS" | cut -c1-12)." >&2
  exit 1
}

# Après la bascule : remettre la version précédente en service. Les
# migrations sont additives, l'ancien code tourne sur le schéma migré ; sinon,
# restaurer le dump pris avant la migration.
rollback() {
  STAGE=finished
  echo "✗ $1" >&2
  if [ "${AUTO_ROLLBACK:-true}" = false ]; then
    echo "  AUTO_ROLLBACK=false : $TAG reste en service." >&2
  else
    back_to_previous_checkout || true
    if [ -n "$PREVIOUS_TAG" ]; then
      echo "→ Retour à $(version_label "$PREVIOUS_TAG")" >&2
      IMAGE_TAG="$PREVIOUS_TAG" compose up -d --no-build --remove-orphans >&2 \
        || echo "✗ Le retour arrière a échoué lui aussi : intervention manuelle." >&2
    elif [ -z "$RUNNING_IMAGE" ]; then
      echo "  (premier déploiement : aucune version précédente à remettre en service)" >&2
    else
      # Version précédente construite sur le serveur (update.sh) : ses
      # images locales sont toujours là.
      echo "→ Retour aux images construites sur le serveur ($(echo "$PREVIOUS" | cut -c1-12))" >&2
      compose_local up -d --no-build --remove-orphans >&2 \
        || echo "✗ Le retour arrière a échoué lui aussi : intervention manuelle." >&2
    fi
  fi
  if [ -n "${DUMP:-}" ]; then
    echo "  Base sauvegardée avant migration : $DUMP" >&2
    echo "  (./scripts/backup/restore.sh --production $DUMP si le schéma doit revenir)" >&2
  fi
  exit 1
}

# Un seul déploiement à la fois (deux lancés en même temps se marcheraient
# dessus entre la migration et la bascule).
if ! mkdir .deploy.lock 2>/dev/null; then
  echo "✗ Un déploiement est déjà en cours (.deploy.lock ; à retirer s'il a été interrompu)." >&2
  exit 1
fi
trap 'rmdir .deploy.lock 2>/dev/null || true' EXIT
# Ctrl-C, kill ou coupure SSH : même sortie qu'un échec de l'étape en cours
# (dépôt remis en place avant la bascule, retour arrière après). Sans trap,
# un SIGHUP tue ash/dash sans passer par EXIT et laisse le verrou.
STAGE=start
on_signal() {
  case "$STAGE" in
    checked_out) abort "Interrompu." ;;
    switched) rollback "Interrompu pendant la mise en service." ;;
    *) exit 130 ;;
  esac
}
trap on_signal INT TERM HUP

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

# Une clé du .env, telle que docker compose la lit pour les cas simples
# (KEY=valeur, guillemets, commentaire après un espace) ; la dernière gagne.
env_value() {
  sed -n "s/^$1=//p" .env | tail -n 1 | sed 's/[[:space:]]#.*//' | tr -d "\"' "
}
# Origine sans « / » final, pour comparer deux écritures de la même.
strip_slash() { printf '%s' "${1%/}"; }
# Tag d'image GHCR (« 1.0.1 ») affiché comme le tag git (« v1.0.1 ») ; un
# autre tag (deploy.yml : « production-<sha> ») tel quel.
version_label() {
  if printf '%s\n' "$1" | grep -Eqx '[0-9]+\.[0-9]+\.[0-9]+'; then printf 'v%s' "$1"
  else printf '%s' "$1"; fi
}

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
# La version en service est lue sur le conteneur api, pas dans .deployed_tag,
# qui peut dater d'un autre mode de déploiement : une image GHCR donne le tag
# vers lequel revenir ; une image construite sur le serveur (update.sh), aucun.
RUNNING_IMAGE="$(compose_local ps -q api 2>/dev/null | head -n 1 \
  | xargs -r docker inspect --format '{{.Config.Image}}' 2>/dev/null || true)"
case "$RUNNING_IMAGE" in
  "$IMAGE_PREFIX/api:"*) PREVIOUS_TAG="${RUNNING_IMAGE#"$IMAGE_PREFIX/api:"}" ;;
  *) PREVIOUS_TAG="" ;;
esac
# Revenir à une version plus ancienne : la base a déjà le schéma de la plus
# récente, que l'ancien code ignore (migrations additives) ; ses migrations
# ne connaissent pas la révision en base, on ne les lance pas.
GOING_BACK=false
if [ "$TARGET" != "$PREVIOUS" ] && git merge-base --is-ancestor "$TARGET" "$PREVIOUS"; then
  GOING_BACK=true
fi

echo
if [ -n "$PREVIOUS_TAG" ]; then running_label="$(version_label "$PREVIOUS_TAG")"
elif [ -n "$RUNNING_IMAGE" ]; then running_label="construite sur le serveur"
else running_label="aucune"; fi
echo "Version en service : $running_label (dépôt sur $(echo "$PREVIOUS" | cut -c1-12))"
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
  if [ "$GOING_BACK" = true ]; then
    echo
    echo "⚠ Version plus ancienne que le dépôt : migrations sautées, la base garde son schéma."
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

PREVIOUS_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
# Les fichiers compose et le Caddyfile viennent du tag, les images de GHCR.
STAGE=checked_out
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

# Les frontends embarquent l'origine de l'API au build (variable VITE_API_URL
# de l'environnement GitHub) ; leur Dockerfile la pose en étiquette. Une
# image construite pour une autre origine casse la boutique : on s'arrête
# avant toute migration et toute bascule.
ENV_API_URL="$(env_value VITE_API_URL)"
echo "→ Origine de l'API figée dans les frontends (.env : ${ENV_API_URL:-absente})"
for image in frontend admin; do
  ref="$IMAGE_PREFIX/$image:$IMAGE_TAG"
  baked="$(docker image inspect --format '{{index .Config.Labels "solutions.natimai.vite-api-url"}}' "$ref" 2>/dev/null || true)"
  [ "$baked" = "<no value>" ] && baked=""
  if [ -z "$baked" ]; then
    echo "⚠ $image : image sans étiquette solutions.natimai.vite-api-url (publiée avant ce contrôle) ; la vitrine est vérifiée après la bascule."
  elif [ -z "$ENV_API_URL" ]; then
    echo "⚠ $image : construite pour $baked ; VITE_API_URL absente du .env, rien à comparer."
  elif [ "$(strip_slash "$baked")" != "$(strip_slash "$ENV_API_URL")" ]; then
    abort "L'image $image:$IMAGE_TAG a été construite pour l'API $baked, mais le .env du serveur dit VITE_API_URL=$ENV_API_URL.
  Les navigateurs appelleraient une adresse où l'API n'est pas servie (Caddy la sert sur https://api.<domaine>).
  Corriger la variable VITE_API_URL de l'environnement GitHub « production », puis publier un nouveau tag ;
  ou corriger le .env si c'est lui qui se trompe."
  else
    echo "✓ $image : $baked"
  fi
done

echo "→ Sauvegarde de la base avant migration"
mkdir -p backups
DUMP="backups/pre_deploy_${VERSION}_$(date +%Y%m%d_%H%M%S).dump"
if compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  # Données des clients : lisible par le seul propriétaire.
  (umask 077; : > "$DUMP.part")
  # Le code de sortie compte : un pg_dump interrompu a déjà écrit l'en-tête
  # PGDMP, son fichier tronqué passerait le second contrôle.
  if compose exec -T postgres sh -c \
      'pg_dump -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-fastapi_ecommerce}" -Fc' \
      > "$DUMP.part" \
    && head -c 5 "$DUMP.part" | grep -q PGDMP; then
    mv "$DUMP.part" "$DUMP"
    echo "✓ $DUMP"
  else
    rm -f "$DUMP.part"
    abort "Sauvegarde avant migration invalide."
  fi
elif [ -n "$RUNNING_IMAGE" ]; then
  # Une version tourne déjà : une base arrêtée n'est pas un premier
  # déploiement, et migrer sans dump enlève le filet.
  abort "La base n'est pas démarrée alors qu'une version est en service ($running_label)."
else
  echo "  (base pas encore démarrée : premier déploiement, rien à sauvegarder)"
  DUMP=""
fi

if [ "$GOING_BACK" = true ]; then
  echo "→ Migrations sautées (retour à une version plus ancienne)"
else
  echo "→ Migrations et données initiales"
  # Toujours AVANT le nouveau code (alembic upgrade head + initial_data,
  # idempotents). Un échec ici laisse l'ancienne version en service. Les
  # images sont présentes et vérifiées : « run » ne construit ni ne tire rien.
  compose run --rm migrate || abort "Les migrations ont échoué : l'ancienne version tourne toujours."
fi

echo "→ Mise en service"
STAGE=switched
if ! compose up -d --no-build --remove-orphans; then
  compose ps >&2 || true
  compose logs --tail 80 api >&2 || true
  rollback "La mise en service a échoué."
fi

if [ -z "${API_URL:-}" ]; then
  API_URL="$ENV_API_URL"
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

# L'API prête ne dit rien des frontends : la vitrine et l'admin doivent
# répondre par leurs adresses publiques (Caddy), et la vitrine appeler l'API
# du .env (v1.0.1 : images construites pour la mauvaise origine, contrôle de
# santé vert, boutique hors service).
DOMAIN="$(env_value DOMAIN)"
ADMIN_ALLOWED_IPS="$(env_value ADMIN_ALLOWED_IPS)"
SITE_PAGE="$(mktemp)"
trap 'rm -f "$SITE_PAGE"; rmdir .deploy.lock 2>/dev/null || true' EXIT
site_up() {
  # -L : la page d'accueil peut rediriger (langue) ; une erreur du rendu
  # serveur répond 500, que -f refuse.
  curl -fsSL --max-time 10 -o "$SITE_PAGE" "https://$DOMAIN/" 2>/dev/null
}
admin_up() {
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "https://admin.$DOMAIN/" 2>/dev/null || true)"
  case "$code" in
    2??|3??) return 0 ;;
    # Admin réservée à ADMIN_ALLOWED_IPS : le serveur n'y figure pas
    # forcément, Caddy répond alors lui-même 403.
    403) [ -n "$ADMIN_ALLOWED_IPS" ] ;;
    *) return 1 ;;
  esac
}
# L'origine de l'API est dans le JavaScript chargé par la page (le client
# d'API est importé au démarrage, donc préchargé par le HTML).
site_calls_api() {
  assets="$(grep -oE '/assets/[A-Za-z0-9._-]+\.js' "$SITE_PAGE" | sort -u | head -n 60)"
  [ -n "$assets" ] || return 2
  for asset in $assets; do
    if curl -fsS --max-time 10 "https://$DOMAIN$asset" 2>/dev/null | grep -qF "$API_ORIGIN"; then
      return 0
    fi
  done
  return 1
}
if [ -z "$DOMAIN" ]; then
  echo "⚠ DOMAIN absent du .env : vitrine et admin non vérifiées."
else
  echo "→ Vitrine https://$DOMAIN/ et admin https://admin.$DOMAIN/"
  attempt=1
  until site_up && admin_up; do
    if [ "$attempt" -ge 12 ]; then
      compose ps >&2 || true
      compose logs --tail 80 frontend admin-frontend caddy >&2 || true
      if site_up; then
        rollback "L'admin ne répond pas sur https://admin.$DOMAIN/ après 2 min."
      fi
      rollback "La vitrine ne répond pas sur https://$DOMAIN/ après 2 min (ou répond une erreur)."
    fi
    attempt=$((attempt + 1))
    sleep "${HEALTH_INTERVAL:-10}"
  done
  echo "✓ Vitrine et admin répondent"
  if [ -n "$ENV_API_URL" ]; then
    # Le bundle porte l'origine sans « / » final (check-vite-urls.py le
    # refuse dans la variable GitHub) : le .env peut en avoir un.
    API_ORIGIN="$(strip_slash "$ENV_API_URL")"
    rc=0; site_calls_api || rc=$?
    case "$rc" in
      0) echo "✓ La vitrine appelle $API_ORIGIN" ;;
      2) echo "⚠ Aucun script /assets/*.js dans la page d'accueil : origine de l'API non vérifiée." ;;
      *) rollback "Les scripts de la vitrine n'appellent pas $API_ORIGIN (VITE_API_URL du .env) : image construite pour une autre origine.
  Corriger la variable VITE_API_URL de l'environnement GitHub « production », puis publier un nouveau tag." ;;
    esac
  fi
fi
STAGE=finished

echo "$IMAGE_TAG" > .deployed_tag
# Images sans tag ; les 5 derniers dumps suffisent (la sauvegarde
# quotidienne garde l'historique).
docker image prune -f >/dev/null || true
ls -1t backups/pre_deploy_*.dump 2>/dev/null | tail -n +6 | while read -r old; do
  rm -f "$old"
done

echo
if [ "$PREVIOUS_TAG" = "$IMAGE_TAG" ]; then
  echo "✓ Déployé : $TAG (même version, redéployée)"
elif [ -n "$PREVIOUS_TAG" ]; then
  echo "✓ Déployé : $TAG (précédent : $(version_label "$PREVIOUS_TAG"))"
else
  echo "✓ Déployé : $TAG (précédent : $(echo "$PREVIOUS" | cut -c1-12))"
fi
echo "  Le dépôt reste sur le tag (HEAD détachée) ; update.sh demande d'abord : git checkout main"
exit 0
}
