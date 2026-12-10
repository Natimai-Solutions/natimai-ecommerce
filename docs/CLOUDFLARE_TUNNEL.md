# Cloudflare tunnel: setting it up and switching with direct access

> For whoever runs the production server. Behind Cloudflare, web traffic can
> come in by **two paths**, both kept ready at all times: **direct access**
> (Cloudflare reaches Caddy's ports 80/443, the setup of
> [DEPLOYMENT.md](DEPLOYMENT.md) §9)
> and the **tunnel** (`cloudflared` opens an outbound connection to
> Cloudflare, no inbound port). One command, `scripts/deploy/edge.sh`, moves
> from one to the other when the path in service fails.

**What has been verified.** On this repository: the Caddyfile validated and
run locally (the `:8080` listener believes `CF-Connecting-IP` from the tunnel
subnet only), the Compose files rendered with and without the `tunnel`
profile, and `edge.sh` tested against a fake Cloudflare API
(`scripts/tests/test_edge_switch.sh`, in CI). **Not yet seen on this shop's
server**: any of it. The method itself was run on another project's real
server (switch to the tunnel through the real Cloudflare API, host connector,
firewall fully closed, visitor address correct); the switch back with
`edge.sh direct`, certificate renewal while the tunnel carries the traffic
and the container connector were not seen there either.

## 1. How it works

```
                          ┌─ direct: A/AAAA → server IP ───────────── :443 ──┐
visitor ── Cloudflare ────┤                                                  ├── Caddy ── storefront, www, api, admin
                          └─ tunnel: CNAME → <id>.cfargotunnel.com            │
                                 ◄── cloudflared (outbound connection) ── :8080 ┘
```

- Caddy listens on **both paths at once**: HTTPS on 443 (Let's Encrypt
  certificate) and HTTP on `:8080`, a port never published, reachable only
  through the Docker network `tunnel` at the fixed address `172.31.254.3`
  (`TUNNEL_CADDY_IP`). Same sites, same headers, same filters: nothing
  changes in `infra/caddy/Caddyfile` when switching.
- A switch only changes the **proxied DNS records** (orange cloud) of
  `<domain>`, `www.`, `api.` and `admin.`: A/AAAA to the server, or a CNAME
  to the tunnel. Proxied records are never seen by visitors, who always
  resolve Cloudflare addresses: **no TTL to wait for**, the new path serves
  within seconds.
- `edge.sh` checks the target path before writing, changes the four names in
  **one transaction** of the Cloudflare API (no name is ever left without a
  record), then waits until the API answers through Cloudflare.
- The visitor's address stays right on both paths: on 443 Caddy believes
  `CF-Connecting-IP` from Cloudflare's ranges (`CADDY_TRUSTED_PROXIES`, as
  before), on `:8080` from the `tunnel` subnet only (`TUNNEL_SUBNET`). Either
  way Caddy rewrites `X-Forwarded-For` with that address and the API reads it
  (`CLIENT_IP_HEADER`): the login throttle, the audit trail and
  `ADMIN_ALLOWED_IPS` see no difference.
- The Let's Encrypt certificate also renews while the tunnel carries the
  traffic: Caddy answers the HTTP challenge on all its listeners, `:8080`
  included (read in Caddy's code, not yet seen). `edge.sh status` prints the
  expiry and warns under 21 days: a direct path with an expired certificate
  is no fallback.

## 2. Choosing the connector

`cloudflared` runs either **in a container** (service `cloudflared` of
`docker-compose.proxy.yml`, profile `tunnel`) or **on the host** (a systemd
service, for instance one already installed for SSH). Both reach Caddy at the
same address, `http://172.31.254.3:8080`: the host is the gateway of the
`tunnel` network (`.1`), the container is plugged into it. The connector can
be changed later without touching Caddy.

| | Container (`CLOUDFLARED_MODE=docker`) | Host (`CLOUDFLARED_MODE=host`) |
|---|---|---|
| Tunnel | a tunnel **for the web only** | the existing tunnel (SSH), with the web routes added |
| Updates | `CLOUDFLARED_VERSION` in `.env`, versioned with the stack | the host's package (`apt`) |
| Outage or token rotation | cuts the web only; SSH stays reachable | cuts **SSH and the web together** |
| Isolation | no access to the host; `tunnel` network only, read-only filesystem | root process on the host |
| Setup | token in `secrets/`, profile enabled | routes added to the existing tunnel |

**Recommended: the container**, so that an incident on one entry (web or SSH)
does not take the other down: it is precisely when the web is down that SSH
is needed to switch. The host connector is a valid choice to avoid a second
tunnel; then keep a way in that does not go through Cloudflare (the hosting
provider's console).

## 3. Setting up (once)

In the commands: `C="docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.proxy.yml"`,
as `deploy`, in `/home/deploy/natimai-ecommerce` (`APP_DIR`, §8.1 of
DEPLOYMENT.md). Commands with `sudo` run under your administrator account.

### 3.1 Before anything: the subnet is free

The `tunnel` network takes `172.31.254.0/29` by default. If it overlaps an
existing Docker network, the stack fails to start (`Pool overlaps…`) — and
`deploy.sh` would only find out after the migrations. Check first:

```bash
docker network inspect $(docker network ls -q) \
  --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'
```

On an overlap, pick another free `/29` and set `TUNNEL_SUBNET` **and**
`TUNNEL_CADDY_IP` in the root `.env` (and use that address everywhere this
guide says `172.31.254.3`). `edge.sh` reads `TUNNEL_CADDY_IP` from that
`.env` too, unless `edge.env` sets it.

### 3.2 The tunnel

**Container.** Cloudflare dashboard › Zero Trust › Networks › Tunnels ›
*Create a tunnel* › Cloudflared, name `natimai-ecommerce-web`. Note the
tunnel's **ID** (UUID) and copy the **token** of the suggested install command
(the long string after `--token`), without running the command:

```bash
# Under your administrator account. Paste the token, Enter, Ctrl+D.
# 65532: the cloudflared container's user, the only one able to read the file.
sudo mkdir -p /home/deploy/natimai-ecommerce/secrets
sudo install -m 400 -o 65532 -g 65532 /dev/stdin /home/deploy/natimai-ecommerce/secrets/cloudflared-token
```

`secrets/` is ignored by git: the token never enters the repository, nor
`.env`, nor the container's environment (`--token-file`).

**Host.** Nothing to create: note the existing tunnel's ID (Zero Trust ›
Networks › Tunnels, or `sudo cloudflared tunnel list` if managed locally).

### 3.3 The tunnel's routes

Four routes to the same service, plus an optional (recommended) check route:

| Public hostname | Path | Service | Setting |
|---|---|---|---|
| `<domain>` | | `http://172.31.254.3:8080` | |
| `www.<domain>` | | `http://172.31.254.3:8080` | |
| `api.<domain>` | | `http://172.31.254.3:8080` | |
| `admin.<domain>` | | `http://172.31.254.3:8080` | |
| `tunnel-check.<domain>` | `^/api/v1/healthz/` | `http://172.31.254.3:8080` | *HTTP Host Header*: `api.<domain>` |

`tunnel-check.` goes through the tunnel **at all times**, even while direct
access carries the traffic: `edge.sh` (`TUNNEL_CHECK_HOST`) checks the whole
chain there, Cloudflare's routing included, before switching. It exposes only
the API's health probes.

⚠️ **The four names already have DNS records** (direct access): the
dashboard may refuse to save a route whose name has an A record, or offer to
replace it. **Never let it replace them**: `edge.sh` changes the DNS. If the
dashboard blocks, set the routes through the API, which does not touch the
DNS. A separate API token, *Account › Cloudflare Tunnel › Edit*, deleted
afterwards:

```bash
ACC=<account id>; TUN=<tunnel id>; read -rs CF_TUNNEL_TOKEN
H="Authorization: Bearer $CF_TUNNEL_TOKEN"
# 1. Read the current configuration: a tunnel shared with SSH already has its route.
curl -s -H "$H" "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel/$TUN/configurations" | jq .result.config
# 2. Replace it ENTIRELY (PUT): copy the existing routes (SSH) before the final rule.
curl -s -X PUT -H "$H" -H 'Content-Type: application/json' \
  "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel/$TUN/configurations" --data '{"config":{"ingress":[
    {"hostname":"<domain>","service":"http://172.31.254.3:8080"},
    {"hostname":"www.<domain>","service":"http://172.31.254.3:8080"},
    {"hostname":"api.<domain>","service":"http://172.31.254.3:8080"},
    {"hostname":"admin.<domain>","service":"http://172.31.254.3:8080"},
    {"hostname":"tunnel-check.<domain>","path":"^/api/v1/healthz/","service":"http://172.31.254.3:8080",
     "originRequest":{"httpHostHeader":"api.<domain>"}},
    {"service":"http_status:404"}]}}' | jq .success
```

Host tunnel **managed locally** (`/etc/cloudflared/config.yml`, no token): add
the same rules to its `ingress:` before the final rule, then
`sudo systemctl restart cloudflared` (an SSH session going through it may
drop: keep a fallback session).

Last, for the check name only, a **proxied** CNAME `tunnel-check` →
`<tunnel id>.cfargotunnel.com` (DNS › Records). It never moves.

### 3.4 Starting the connector, plugging Caddy in

Caddy must be recreated **once** to join the `tunnel` network (a few seconds
of downtime: do it off-peak). The first `deploy.sh` of a release that
contains this network does it on its own; the command below is for setting
the tunnel up without shipping a release.

**Container.** Add `COMPOSE_PROFILES=tunnel` to the root `.env` (every later
`docker compose`, `deploy.sh` included, then knows the service), then:

```bash
$C up -d --no-deps --force-recreate caddy
$C up -d cloudflared
$C logs --tail=20 cloudflared          # « Registered tunnel connection » ×4
```

**Host.** Recreate Caddy the same way (`$C up -d --no-deps --force-recreate caddy`),
then check that `edge.sh` can read the service's state and that the host
reaches Caddy:

```bash
curl -s http://127.0.0.1:20241/ready              # {"status":200,"readyConnections":4,…}
curl -s -o /dev/null -w '%{http_code}\n' -H "Host: api.<domain>" \
  http://172.31.254.3:8080/api/v1/healthz/ready   # 200: the host reaches Caddy
```

Left alone, `cloudflared` serves its metrics on the first free port from
`localhost:20241` to `20245`. If the first `curl` does not answer, pin the
address with an environment variable of the service (never by rewriting its
command line, which carries the tunnel token):

```bash
sudo systemctl edit cloudflared
#   [Service]
#   Environment=TUNNEL_METRICS=127.0.0.1:20241
sudo systemctl restart cloudflared                # SSH through the tunnel: keep a fallback session
```

If the host gets no 200, a host firewall may filter traffic to the Docker
network (`OUTPUT` chain, rare): see §8.

### 3.5 `edge.sh` settings

API token: My Profile › API Tokens › *Create Token* › custom, permission
**Zone › DNS › Edit** (it includes reading), resource: **this zone only**;
client IP filtering on the server's addresses if possible, **IPv4 and IPv6**
(the server may reach Cloudflare over IPv6; a wrong or missing address gives
`10000 Authentication error`); note its expiry date in the calendar.

```bash
sudo mkdir -p /etc/natimai-ecommerce
sudo install -m 600 -o deploy -g deploy /dev/null /etc/natimai-ecommerce/edge.env
sudo -u deploy nano /etc/natimai-ecommerce/edge.env
```

```
CF_API_TOKEN=<Zone › DNS › Edit token>
CF_ZONE_ID=<Zone ID, on the domain's overview page>
TUNNEL_ID=<tunnel UUID>
ORIGIN_IPV4=<server's public IPv4>
ORIGIN_IPV6=<public IPv6, if an AAAA exists today; otherwise drop the line>
CLOUDFLARED_MODE=docker            # or host
TUNNEL_CHECK_HOST=tunnel-check.<domain>
```

`DOMAIN` is read from the root `.env`. `ORIGIN_IPV4` and `ORIGIN_IPV6` must be
**exactly** the current direct-access records, or `edge.sh status` shows
`autre` (other). Other optional settings (`CLOUDFLARED_METRICS`,
`TUNNEL_CADDY_IP`) are described at the top of `scripts/deploy/edge.sh`.

### 3.6 Check, then the first switch

```bash
scripts/deploy/edge.sh status
```

Expected: the four names in `direct`, then `✓ prête` for each path. Then,
off-peak:

```bash
scripts/deploy/edge.sh tunnel       # expected end: « ✓ voie tunnel en service »
scripts/deploy/edge.sh direct       # see the way back work once
```

Check in the browser (storefront, a sign-in, the admin), and the address the
API sees: the audit trail entry of an administrator sign-in must carry the
workstation's address, **never** `172.31.254.x`.

## 4. Switching

| Situation | Command |
|---|---|
| The tunnel fails (Cloudflare error 1033 or 502, `cloudflared` looping, Cloudflare Tunnel incident) | `scripts/deploy/edge.sh direct` |
| Direct access fails (error 521/522/526, firewall, certificate, IP change) | `scripts/deploy/edge.sh tunnel` |
| Back to the usual path, outage fixed | the same command towards the other path |
| The check itself is wrong and the path is known to be good | add `--force` |

Without `--force`, a switch to a path that does not answer is **refused
without writing anything**. Re-running a switch already done changes nothing.
Both paths down at once points at the server itself (Caddy, the API, the
machine): switching cannot help, see DEPLOYMENT.md §11.

**Without `edge.sh`** (SSH unreachable, token expired): DNS › Records, for
each of `<domain>`, `www.`, `api.` and `admin.`:

- to the tunnel: change the A record into a **CNAME**
  `<tunnel id>.cfargotunnel.com`, proxied; delete the AAAA if any;
- to direct access: change the CNAME into an **A** `<server IPv4>`, proxied;
  recreate the AAAA if there was one.

One name at a time: they serve separately (storefront, API, admin), so be
quick. Do not touch `tunnel-check.` nor the other records (MX, TXT).

⚠️ **Host connector**: if it is the one failing, SSH through Cloudflare fails
with it. Switch from the dashboard (above), then repair through the hosting
provider's console.

## 5. Firewall: keeping the direct path ready

While the tunnel carries the traffic, **keep 80 and 443 open to Cloudflare's
ranges**: that is what makes direct access an immediate fallback. They then
receive almost nothing.

Closing 80/443 is possible (no inbound web port at all): the certificate
keeps renewing through the tunnel, but going back to direct access first
needs the firewall reopened (the provider's firewall and the host's).
⚠️ `edge.sh` checks the direct path **from the server** (`--resolve` to
`127.0.0.1`): it does not see a firewall upstream and may call it ready while
Cloudflare cannot reach it. Reopen first, switch next; `edge.sh` reports an
API that stays silent through Cloudflare after the switch anyway.

With every inbound port closed, `cloudflared` is the server's only way in:
if it fails, neither the web nor SSH answer, and the way back goes through
the provider's console (reopen 80/443 to Cloudflare's ranges, DNS switch from
the Cloudflare dashboard, §4, then repair).

## 6. Day to day

- **Every week**, and after any change to Caddy, the firewall or the tunnel:
  `scripts/deploy/edge.sh status`. An unchecked fallback is no fallback. To
  be told, in `deploy`'s crontab (Monday, 19:07 UTC):

  ```
  7 19 * * 1 cd /home/deploy/natimai-ecommerce && scripts/deploy/edge.sh status 2>&1 >/dev/null | logger -t natimai-ecommerce-edge
  ```

  Only the failure lines (`✗ …`) reach the system journal
  (`journalctl -t natimai-ecommerce-edge`); nothing is written when both
  paths are ready.
- **Deploying**: `deploy.sh` recreates Caddy identically (same network, same
  address) and leaves `cloudflared` alone; nothing to do during a release
  that carries the tunnel, whatever path is in service.
- **Rolling back or deploying a release older than the tunnel** (one without
  `scripts/deploy/edge.sh`): switch to direct **first**,
  `scripts/deploy/edge.sh direct`. The old Compose files and Caddyfile have
  no `tunnel` network, no `:8080` listener and no `cloudflared` service
  (`--remove-orphans` deletes the container): on the tunnel, every name
  would answer Cloudflare 1033/502, and the old checkout no longer has
  `edge.sh` to switch back. Same for an automatic rollback of `deploy.sh`
  to such a release.
- **Updating the connector**: container, `CLOUDFLARED_VERSION` in `.env` then
  `$C up -d cloudflared` (a few seconds of reconnection; switch to `direct`
  first for none at all); host, `apt upgrade cloudflared`.
- **Tokens**: the tunnel's (file `secrets/cloudflared-token`) is renewed from
  the tunnel's page (*Refresh token*), then
  `$C up -d --force-recreate cloudflared`; `edge.sh`'s before its expiry.
- **Server IP change**: update `ORIGIN_IPV4/6` in `edge.env`, the firewall,
  and, if direct access is in service, the records (or switch to the tunnel
  for the time of the change).
- **Cloudflare's ranges** (`CADDY_TRUSTED_PROXIES`, DEPLOYMENT.md §9) only
  matter for the direct path; keep them current all the same.

## 7. What changes, what does not

| Subject | Direct access | Tunnel |
|---|---|---|
| Visitor address (login throttle, audit, `ADMIN_ALLOWED_IPS`) | `CF-Connecting-IP`, believed from Cloudflare's ranges | `CF-Connecting-IP`, believed from the `tunnel` network |
| Encryption Cloudflare → server | TLS, *Full (strict)* | encrypted tunnel to `cloudflared`, then HTTP on the local Docker network |
| WAF rules, bot protection, Cloudflare Access, rate limits | identical (set on the zone) | identical |
| Upload size | 16 MB (Caddy), 100 MB (Cloudflare) | identical |
| CSP, security headers | identical (Caddy) | identical |
| HTTP/3 to the server | 443/udp | not applicable |

A blocked response without CORS headers (WAF, `ADMIN_ALLOWED_IPS`) shows in
the browser as a « CORS error », on both paths.

## 8. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Cloudflare error **1033** or **530** after switching to the tunnel | no connector online for this tunnel | `edge.sh direct`, then `$C logs cloudflared` / `journalctl -u cloudflared` |
| **502** through the tunnel | route to a wrong address, or Caddy not on the `tunnel` network (not recreated, §3.4) | `$C exec caddy ip addr`: an address `172.31.254.3`; review the routes (§3.3) |
| Every visitor has the same address `172.31.254.x` (sign-in throttled for everyone after a few failures) | `TUNNEL_SUBNET` differs from the real subnet, or `CF-Connecting-IP` missing | `docker network inspect <project>_tunnel`; the same `TUNNEL_SUBNET` for Compose and Caddy (one `.env`) |
| `Pool overlaps with other one on this address space` at start | `TUNNEL_SUBNET` overlaps an existing network | pick another free `/29`, change `TUNNEL_SUBNET` **and** `TUNNEL_CADDY_IP`, the tunnel's routes, `edge.env` |
| `edge.sh status`: names in `autre` | records changed by hand, or wrong `ORIGIN_IPV4/6` in `edge.env` | compare DNS › Records and `edge.env`; `edge.sh direct` or `tunnel` restores the expected state |
| `edge.sh`: `API Cloudflare : … 10000 Authentication error` | the token's client IP filter does not admit the server's outgoing address; otherwise a wrong `CF_ZONE_ID` (the account's id instead of the zone's), a token for another zone, expired or without the DNS permission | `curl -s -H "Authorization: Bearer $CF_API_TOKEN" https://api.cloudflare.com/client/v4/user/tokens/verify`: failing, review the token and its IP filter; passing, review `CF_ZONE_ID` and the token's zone (§3.5) |
| `edge.sh` (host mode): « absent ou sans connexion » while the tunnel works | the host's metrics on another address | `sudo ss -ltnp \| grep cloudflared`; the service's `TUNNEL_METRICS` (§3.4) or `CLOUDFLARED_METRICS` in `edge.env` |
| The host gets no 200 from `172.31.254.3:8080` | host firewall filtering output to Docker networks | allow output to `TUNNEL_SUBNET` |
| `cloudflared` (container): `permission denied` on the token | file not readable by user 65532 | `sudo chown 65532:65532 /home/deploy/natimai-ecommerce/secrets/cloudflared-token` |
| Error 526 after going back to direct access | certificate expired during the tunnel period | `$C logs caddy \| grep -i acme`; go back to the tunnel while it renews |

## 9. Invariants (do not break)

- **Never `trusted_proxies private_ranges` on `:8080`**: only the `tunnel`
  subnet is believed on `CF-Connecting-IP`; otherwise any container on the
  application network chooses the address seen by the login throttle, the
  audit trail and the admin allowlist.
- In the Caddyfile's global options, the `servers :8080` block stays
  **before** the general `servers` block (the first matching block wins; the
  one without an address applies to every listener).
- **The `tunnel` network carries only Caddy and `cloudflared`** (plus the
  host, through the gateway).
- **`:8080` is never published** (`ports:`) nor opened in a firewall.
- **DNS is changed only by `edge.sh`** (or by hand, as a fallback).
- **No secret in process arguments nor in `.env`**: tunnel token in a file
  (`--token-file`), API token passed to `curl` through `-H @<(…)`.
- **Never `curl -f` on an API root to check a path**: it answers 404. The
  certificate is checked on any HTTP answer, readiness on its own route
  (regression test in `scripts/tests/test_edge_switch.sh`).
