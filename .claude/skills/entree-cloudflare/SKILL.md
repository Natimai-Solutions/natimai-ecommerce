---
name: entree-cloudflare
description: >-
  Entrée web Cloudflare à deux voies (accès direct sur 80/443 et tunnel
  cloudflared vers Caddy :8080), bascule par scripts/deploy/edge.sh. À charger
  pour mettre en place, vérifier, modifier ou exploiter cette entrée : Caddyfile
  (bloc `servers :8080`, deuxième adresse des sites), réseau Docker `tunnel`,
  service `cloudflared`, routes du tunnel, edge.env, bascule `edge.sh status |
  tunnel | direct`, panne d'une des voies, adresse du visiteur derrière le
  tunnel, ou pour reprendre la méthode dans un autre dépôt.
---

> **Dans ce dépôt (natimai-ecommerce).** Méthode reprise de *natimai-paie* (« la
> référence » ci-dessous) et appliquée ici en décembre 2026. Les fichiers de ce
> dépôt qui la portent :
> - `infra/caddy/Caddyfile` : bloc `servers :8080` avant le bloc général (qui
>   garde `CADDY_TRUSTED_PROXIES`, `CF-Connecting-IP X-Forwarded-For` et
>   `trusted_proxies_strict` pour la voie directe), quatre sites à deux adresses
>   (domaine nu, `www.`, `api.`, `admin.`) ;
> - `docker-compose.proxy.yml` (et non `docker-compose.prod.yml` : Caddy y est
>   défini) : `TUNNEL_SUBNET` passé à Caddy, réseaux `default` + `tunnel` à
>   adresse fixe, service `cloudflared` (profil `tunnel`), secret
>   `./secrets/cloudflared-token` (`secrets/` ignoré par git), réseau `tunnel` ;
> - `scripts/deploy/edge.sh` : `NAMES` = les quatre noms, santé
>   `/api/v1/healthz/ready` sur `api.`, `COMPOSE` = `docker-compose.yml` +
>   `docker-compose.prod.yml` + `docker-compose.proxy.yml` (comme
>   `scripts/deploy/deploy.sh`), réglages `/etc/natimai-ecommerce/edge.env`,
>   dépôt `/home/deploy/natimai-ecommerce` ;
> - `scripts/tests/test_edge_switch.sh`, lancé par le job `scripts` de
>   `.github/workflows/ci.yml` (avec shellcheck et `caddy validate`) ;
> - `.env.example` et `docs/DEPLOYMENT.md` §9 (variables, réseau `tunnel`) ;
> - guide de l'exploitant : `docs/CLOUDFLARE_TUNNEL.md` (en anglais, comme
>   `docs/DEPLOYMENT.md`).
>
> Différence avec la référence : l'API lit l'adresse du visiteur dans
> `X-Forwarded-For` (`CLIENT_IP_HEADER`, posé par `docker-compose.proxy.yml`),
> que Caddy **remplace** par `{client_ip}` (`header_up X-Forwarded-For
> {client_ip}`), au lieu de `X-Real-IP` : même garantie, sur les deux voies.
> Les constats « sur serveur réel » ci-dessous sont ceux de la référence ; rien
> n'est encore constaté sur le serveur de ce projet.

# Entrée Cloudflare à deux voies : accès direct, tunnel, bascule par `edge.sh`

Méthode construite et déroulée sur Natimai Paie (décembre 2026) : le trafic web entre par
Cloudflare soit **directement** sur les ports 80/443 de Caddy, soit par un **tunnel
`cloudflared`**, les deux voies prêtes en même temps ; `scripts/deploy/edge.sh` passe de
l'une à l'autre en quelques secondes. Cette fiche dit quoi copier, quoi adapter et quels
invariants ne pas casser pour la reprendre dans un autre dépôt. Le guide d'exploitation
complet (pas à pas, pannes) vit dans la référence :
`docs/guides/TUNNEL_CLOUDFLARE.md` ; sa version pour ce dépôt :
`docs/CLOUDFLARE_TUNNEL.md`.

**Constaté sur serveur réel** : bascule vers le tunnel par `edge.sh` contre l'API
Cloudflare, connecteur de l'hôte, pare-feu entièrement fermé, adresse du visiteur juste.
**Pas encore constaté** : le retour par `edge.sh direct`, le renouvellement du certificat
par le tunnel, le connecteur en conteneur.

## 1. Principe

```
                          ┌─ direct : A/AAAA → IP du serveur ──────── :443 ──┐
visiteur ── Cloudflare ───┤                                                  ├── Caddy ── sites
                          └─ tunnel : CNAME → <id>.cfargotunnel.com           │
                                 ◄── cloudflared (connexion sortante) ── :8080 ┘
```

- **Caddy écoute sur les deux voies à la fois.** Chaque site a deux adresses : HTTPS
  (certificat automatique) et HTTP sur `:8080`, port **jamais publié**. Aucun fichier ne
  change à la bascule.
- **La bascule ne touche que le DNS proxifié** (nuage orange) : A/AAAA vers le serveur,
  ou CNAME vers le tunnel. Les visiteurs résolvent toujours des adresses Cloudflare :
  aucun TTL à attendre.
- **Une cible unique pour le tunnel** : Caddy a une adresse fixe sur un réseau Docker
  dédié (`http://172.31.254.3:8080`), joignable par un `cloudflared` en conteneur comme
  par celui de l'hôte (qui passe par la passerelle `.1` du réseau). On change de
  connecteur sans toucher à Caddy.

## 2. Ce qu'il faut copier depuis la référence

Chemins de la référence (natimai-paie) ; la dernière colonne donne leur
équivalent dans ce dépôt.

| Fichier | Rôle | À adapter | Ici (natimai-ecommerce) |
|---|---|---|---|
| `infra/caddy/Caddyfile` (bloc global et adresses des sites) | deux écoutes, confiance par voie | la liste des sites | `infra/caddy/Caddyfile` |
| `docker-compose.prod.yml` (service `caddy`, service `cloudflared`, réseau `tunnel`, secret) | réseau à sous-réseau fixe, adresse fixe de Caddy, connecteur en conteneur facultatif | rien, sauf le sous-réseau s'il chevauche | `docker-compose.proxy.yml` |
| `scripts/deploy/edge.sh` | `status`, `tunnel`, `direct [--force]` | `NAMES`, l'URL de santé, `COMPOSE` | `scripts/deploy/edge.sh` |
| `scripts/tests/test_edge_switch.sh` | test sans réseau (fausse API Cloudflare, faux `docker`) | les noms et l'URL de santé, comme le script | `scripts/tests/test_edge_switch.sh` |
| `.env.example`, référence des variables | `TUNNEL_SUBNET`, `TUNNEL_CADDY_IP`, `CLOUDFLARED_VERSION`, `COMPOSE_PROFILES` | rien | `.env.example`, `docs/DEPLOYMENT.md` §9 |
| `docs/guides/TUNNEL_CLOUDFLARE.md` | guide de l'exploitant | domaine, chemins du serveur | `docs/CLOUDFLARE_TUNNEL.md` |
| étape « Bascule… » de `.github/workflows/test.yml` | le test tourne en CI, avec shellcheck | rien | job `scripts` de `.github/workflows/ci.yml` |

### Caddyfile

```caddyfile
{
	# Voie tunnel : placé AVANT le bloc général (le premier bloc applicable gagne).
	servers :8080 {
		trusted_proxies static {$TUNNEL_SUBNET:172.31.254.0/29}
		client_ip_headers CF-Connecting-IP
	}
	servers {
		trusted_proxies static <plages Cloudflare, https://www.cloudflare.com/ips/>
		client_ip_headers CF-Connecting-IP
	}
}

api.{$DOMAIN}, http://api.{$DOMAIN}:8080 {
	…   # le corps du site ne change pas
}
```

Vers l'application, Caddy écrase toujours `X-Real-IP` avec `{client_ip}` ; l'application
ne lit que cet en-tête. (Ici : `X-Forwarded-For` remplacé par `{client_ip}`, lu par
l'API via `CLIENT_IP_HEADER=X-Forwarded-For`.)

### Compose (production)

```yaml
services:
  caddy:
    environment:
      TUNNEL_SUBNET: ${TUNNEL_SUBNET:-172.31.254.0/29}
    networks:
      web: {}
      tunnel:
        ipv4_address: ${TUNNEL_CADDY_IP:-172.31.254.3}

  cloudflared:                      # facultatif : connecteur en conteneur
    image: cloudflare/cloudflared:${CLOUDFLARED_VERSION:-2026.11.2}
    profiles: [tunnel]              # COMPOSE_PROFILES=tunnel dans .env
    command: [tunnel, --no-autoupdate, --metrics, "0.0.0.0:20241",
              run, --token-file, /run/secrets/cloudflared_token]
    secrets: [cloudflared_token]
    networks: [tunnel]

networks:
  tunnel:                           # pas `internal` : l'hôte doit y avoir une adresse
    ipam:
      config:
        - subnet: ${TUNNEL_SUBNET:-172.31.254.0/29}
```

### `edge.sh` : les trois points à adapter

1. `NAMES=("$DOMAIN" "app.$DOMAIN" "api.$DOMAIN")` : les noms publics du projet. Tous
   changent dans la même transaction. (Ici : `"$DOMAIN" "www.$DOMAIN" "api.$DOMAIN"
   "admin.$DOMAIN"`.)
2. L'URL de santé (`/api/v1/healthz/ready` sur `api.`), utilisée par la vérification de
   chaque voie et par l'attente après bascule : une route publique, sans cache, qui
   répond 200 quand l'application est prête.
3. `COMPOSE=(docker compose -f … -f …)` : les fichiers Compose de production, pour lire
   les métriques du connecteur en conteneur. (Ici : `docker-compose.yml`,
   `docker-compose.prod.yml`, `docker-compose.proxy.yml`.)

Le reste est générique. Réglages dans `/etc/<projet>/edge.env` (ici
`/etc/natimai-ecommerce/edge.env` ; mode 600, lu par le compte de déploiement) : `CF_API_TOKEN`, `CF_ZONE_ID`, `TUNNEL_ID`, `ORIGIN_IPV4`,
`ORIGIN_IPV6` (si un AAAA existe), `CLOUDFLARED_MODE` (`docker` ou `host`),
`TUNNEL_CHECK_HOST` (facultatif).

## 3. Invariants

- **Jamais `trusted_proxies private_ranges` sur `:8080`.** Seul le sous-réseau du réseau
  `tunnel` est cru sur `CF-Connecting-IP` ; sinon tout conteneur du réseau applicatif
  choisit l'adresse vue par les plafonds par IP, l'audit et l'allowlist d'administration.
- **Le réseau `tunnel` ne porte que Caddy et `cloudflared`** (plus l'hôte, par la
  passerelle). Rien d'autre ne s'y branche.
- **`:8080` n'est jamais publié** (`ports:`), ni ouvert dans un pare-feu.
- **Le DNS n'est changé que par `edge.sh`** (ou à la main, en secours). Si le tableau de
  bord propose de remplacer un enregistrement en créant une route de tunnel, refuser.
- **Une voie n'est pas un secours tant qu'elle n'est pas vérifiée** : `edge.sh status`
  régulièrement ; `edge.sh` refuse de basculer vers une voie qui ne répond pas (sauf
  `--force`), sans rien écrire.
- **Aucun secret en argument de processus ni dans `.env`** : jeton du tunnel en fichier
  (`--token-file`, propriétaire 65532 pour le conteneur), jeton API passé à `curl` par
  `-H @<(…)`.
- **Vérifier une voie sans `curl -f` sur la racine d'une API** : elle répond 404. Le
  certificat se contrôle sur toute réponse HTTP, la santé sur sa route dédiée (bug
  rencontré, test de non-régression dans `test_edge_switch.sh`).

## 4. Mise en place sur un nouveau projet, dans l'ordre

1. Copier et adapter les fichiers du §2 ; `caddy validate`, `docker compose config`,
   `scripts/tests/test_edge_switch.sh`, shellcheck.
2. Sur le serveur, vérifier que le sous-réseau est libre :
   `docker network inspect $(docker network ls -q) --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'`.
3. Déployer à une heure creuse : Caddy est recréé (quelques secondes de coupure),
   rejoint le réseau `tunnel` et écoute sur `:8080`. Contrôle depuis l'hôte :
   `curl -H "Host: api.<domaine>" http://172.31.254.3:8080/<santé>` → 200.
4. Choisir le connecteur : conteneur avec un tunnel dédié au web (une panne ne coupe pas
   SSH), ou service de l'hôte déjà installé pour SSH (un seul tunnel, mais web et SSH
   tombent ensemble).
5. Déclarer les routes du tunnel, toutes vers `http://172.31.254.3:8080` : un nom public
   par site, plus un nom de contrôle `tunnel-check.<domaine>` limité au chemin de santé,
   avec l'en-tête `Host` forcé sur le nom de l'API. Par l'API Cloudflare
   (`PUT …/cfd_tunnel/<id>/configurations`) si le tableau de bord bute sur le DNS
   existant ; **ce `PUT` remplace toute la configuration** : y recopier la route SSH d'un
   tunnel partagé.
6. Jeton API **Zone › DNS › Edit** sur la seule zone ; remplir `edge.env`.
7. `scripts/deploy/edge.sh status` : tous les noms en `direct`, deux voies `✓ prête`.
8. `scripts/deploy/edge.sh tunnel`, contrôle dans le navigateur, puis
   `scripts/deploy/edge.sh direct` pour avoir vu le retour marcher une fois.
9. Après une connexion, lire l'adresse enregistrée par l'application (audit) : celle du
   poste, jamais `172.31.254.x`.

## 5. Pièges vérifiés

- `10000 Authentication error` de l'API Cloudflare : le plus souvent le **filtrage par
  adresse IP du jeton** (le serveur sort aussi en IPv6 : autoriser les deux adresses),
  sinon l'identifiant du compte mis à la place de celui de la zone. Départager par
  `GET /user/tokens/verify`.
- Le compte de déploiement n'a pas `sudo` : le jeton du tunnel se pose sous le compte
  d'administration (`sudo install -m 400 -o 65532 -g 65532 /dev/stdin …/secrets/cloudflared-token`).
- Métriques du `cloudflared` de l'hôte : premier port libre de `localhost:20241` à
  `20245` ; pour le fixer, `Environment=TUNNEL_METRICS=127.0.0.1:20241` dans un
  complément d'unité systemd, **jamais** en réécrivant `ExecStart`, qui porte le jeton.
- `edge.sh` vérifie la voie directe **depuis le serveur** (`--resolve` vers `127.0.0.1`) :
  il ne voit pas un pare-feu en amont. Ports 80/443 fermés chez l'hébergeur, la voie est
  dite prête à tort : rouvrir avant de basculer en direct.
- Pare-feu entièrement fermé : `cloudflared` est l'unique entrée du serveur. Garder un
  accès hors Cloudflare (console de l'hébergeur) et savoir basculer le DNS à la main.
- Ordre des blocs `servers` de Caddy : le bloc sans adresse s'applique à toutes les
  écoutes ; placé avant `servers :8080`, il le masque.
- Sous-réseau du tunnel en collision (`Pool overlaps…`) : la création du réseau échoue au
  déploiement, après les migrations. Vérifier avant (étape 2).
- Ajouter le réseau `tunnel` touche la production même sans activer le tunnel : Caddy
  est recréé au premier déploiement.
- Retour arrière ou déploiement d'une version antérieure au tunnel (sans `edge.sh`) avec
  le DNS sur le tunnel : ses fichiers Compose et son Caddyfile n'ont ni réseau `tunnel`,
  ni écoute `:8080`, ni service `cloudflared` (supprimé par `--remove-orphans`) ; tous
  les noms tombent en 1033/502. Basculer d'abord : `edge.sh direct`.
- `TUNNEL_CADDY_IP` déplacé (sous-réseau changé) : `edge.sh` doit lire la même valeur
  que Compose (`edge.env`, sinon le `.env` racine), faute de quoi `status` dit le tunnel
  en panne et `tunnel` refuse de basculer.
- Serveur sous Alpine (`date` de BusyBox) : `date -d` ne lit pas la date de
  `openssl x509 -enddate` (« Feb 28 21:12:12 2027 GMT ») ; l'échéance du certificat
  sortait en jours négatifs et la voie directe était dite en panne. Le seuil se teste
  avec `openssl x509 -checkend`, et les jours se calculent depuis la forme ISO
  (`-dateopt iso_8601`) quand `date` refuse l'autre.
- Réponse de blocage sans en-têtes CORS (WAF, allowlist) : vue comme une « erreur CORS »
  dans le navigateur, sur les deux voies.

## 6. Ce qui ne dépend pas de la voie

Règles WAF, anti-robot, limites de débit et Cloudflare Access (réglées sur la zone),
taille des envois, en-têtes et CSP de Caddy, allowlist d'administration, plafonds par IP
de l'application. Seul change le chiffrement entre Cloudflare et le serveur : TLS jusqu'à
Caddy en direct (*Full (strict)*), tunnel chiffré jusqu'à `cloudflared` puis HTTP sur le
réseau Docker local.
