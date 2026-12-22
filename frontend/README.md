# Vitrine (frontend)

Application Quasar (Vue 3, TypeScript) rendue côté serveur (SSR, Express) :
catalogue, fiche produit, panier, checkout, espace client, pages de contenu.
Socle partagé avec le back-office : jetons `--n-*`, thème clair / sombre,
icônes Phosphor, `AppNotice` / `StatusTag` (`shared/ui`), formats
(`shared/utils`), types de l'API (`shared/api-types`, regénérés avec
`pnpm gen:types`).

```bash
pnpm --filter frontend dev        # développement SSR (http://localhost:3000)
pnpm --filter frontend lint       # eslint
pnpm --filter frontend typecheck  # vue-tsc
pnpm --filter frontend build      # build SSR → dist/ssr (node index.js)
```

Sans Python : `make dev-front` démarre Postgres, Redis et l'API depuis l'image
publiée (`ghcr.io/natimai-solutions/natimai-ecommerce/api:main`), puis
`pnpm dev:front` sert l'application sur http://localhost:9000. Détail des trois
configurations possibles : [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Variables de build

Figées par Vite au moment du build (`frontend/.env`, `docker compose` ou
`deploy.yml`, voir `docs/DEPLOYMENT.md` § Storefront) :

| Variable                                                         | Rôle                                                                    |
| ---------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `VITE_API_URL`                                                   | URL de l'API sans `/api/v1` (le client l'ajoute)                        |
| `VITE_PUBLIC_SITE_URL`                                           | Origine publique : liens canoniques, Open Graph, JSON-LD, `sitemap.xml` |
| `VITE_OAUTH_ENABLED`                                             | `true` affiche les boutons Google / Microsoft                           |
| `VITE_SENTRY_DSN`, `VITE_SENTRY_ENVIRONMENT`, `VITE_APP_RELEASE` | Sentry navigateur (vide = désactivé)                                    |

## Organisation

- `src/pages/` — une page par route (`src/router/routes.ts`) ; chaque page
  déclare son titre et ses balises avec `useMeta` ou le composable
  `usePageMeta` (canonical, Open Graph, `noindex` sur les pages privées).
- `src/components/` — composants de la vitrine ; `src/components/account/`
  les sections de « Mon compte ».
- `src/stores/` — Pinia : `auth` (jeton en mémoire, cookie de rafraîchissement
  HttpOnly), `cart` (panier local reflété sur le serveur, panier invité fusionné
  à la connexion), `products`, `currency`, `shopModules` (`GET /system/config`).
- `src/api/` — appels à l'API, un module par domaine, typés par
  `@app/api-types`, par `http` (`@/boot/api`) : le corps de la réponse,
  pas celle d'axios. Les stores et les pages passent par eux, jamais par le
  client HTTP directement.
- `src/i18n/` — `fr.ts` et `en.ts` ; toute chaîne visible passe par `$t`.
- `src/composables/` — `useLocale`, `useTranslate`, `useTurnstile` (captcha
  des formulaires publics), `usePageMeta`.
- `src-ssr/` — serveur Express : `middlewares/seo.ts` sert `robots.txt` et
  `sitemap.xml` (construit par `src/utils/sitemap.ts` : pages, catégories,
  produits, marques, configurations, articles, chacun en français et en
  `?lang=en` avec ses liens `hreflang`), `render.ts` rend les pages.
- Langue d'une page : `?lang=en` dans l'adresse l'emporte sur le cookie et
  `Accept-Language` (`src/i18n/locale.ts`) ; `usePageMeta` /
  `useLocaleLinks` posent le lien canonique de la langue que nomme l'adresse
  (`usePageLocale`) et les `hreflang` (`src/utils/seo.ts`) ; un lien suivi
  depuis une page `?lang=en` garde le paramètre (`boot/i18n.ts`).

## Conventions

- Les textes et libellés sont dans `src/i18n/`, jamais en dur dans les
  composants.
- Les éléments des parcours testés portent un `data-testid` (voir
  `e2e/README.md`) : un libellé peut changer, pas l'identifiant.
- Le rendu serveur est anonyme : rien de spécifique à un utilisateur ne doit
  être lu pendant `onServerPrefetch`.
