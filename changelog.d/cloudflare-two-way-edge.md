### Added

- Production entry: behind Cloudflare, traffic can now come in by two paths
  kept ready at the same time, direct access (ports 80/443, as before) or a
  Cloudflare tunnel (`cloudflared` → Caddy on `:8080`, a port never
  published, through a dedicated Docker network `tunnel` with a fixed
  subnet). Every site of the Caddyfile answers on both; on the tunnel path
  Caddy believes `CF-Connecting-IP` from the tunnel subnet only, so the login
  throttle, the audit trail and `ADMIN_ALLOWED_IPS` keep seeing the visitor.
  The `cloudflared` container is optional (Compose profile `tunnel`, token in
  `secrets/cloudflared-token`); new variables `TUNNEL_SUBNET`,
  `TUNNEL_CADDY_IP`, `CLOUDFLARED_VERSION`, `COMPOSE_PROFILES`.
- `scripts/deploy/edge.sh status | tunnel | direct`: checks both paths and
  switches the proxied DNS records of the four public names in one Cloudflare
  API transaction, refusing a path that does not answer (unless `--force`).
  Tested offline in CI (`scripts/tests/test_edge_switch.sh`), next to a new
  validation of the production Caddyfile. Guide: `docs/CLOUDFLARE_TUNNEL.md`.

### Changed

- The first deploy carrying this change recreates Caddy (a few seconds) to
  join the `tunnel` network, even without a tunnel: check beforehand that
  `172.31.254.0/29` overlaps no Docker network on the server, or set
  `TUNNEL_SUBNET` and `TUNNEL_CADDY_IP`.
- Before rolling back to, or deploying, a release older than this change
  while the DNS is on the tunnel, switch to direct (`edge.sh direct`): that
  release has no `tunnel` network, no `:8080` listener and no `cloudflared`
  service.
