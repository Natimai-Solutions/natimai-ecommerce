### Added

- Release: `release.yml` (and `deploy.yml`) refuse to build when
  `VITE_API_URL` is not `https://api.<domain>`, the only origin Caddy serves
  the API on, or does not match `VITE_PUBLIC_SITE_URL`
  (`scripts/release/check-vite-urls.py`); a missing `VITE_PUBLIC_SITE_URL`
  is a warning, and a `www.` storefront origin is refused (Caddy redirects
  it to the bare domain). v1.0.1 was built with the storefront origin as the API's and
  took the shop down once deployed.
- The frontend images carry the origins they were built with as labels
  (`solutions.natimai.vite-api-url`, `solutions.natimai.vite-public-site-url`
  on the storefront), set by their Dockerfiles.
- `scripts/deploy/deploy.sh` compares that label with `VITE_API_URL` in the
  server's `.env` before the dump, the migrations and the switch, and stops
  with both values when they differ. After the API health check it also
  checks that the storefront and the admin answer on their public URLs
  (`DOMAIN` from `.env`) and that the storefront's scripts call the `.env`'s
  API origin; otherwise it rolls back like a failed API health check.

### Changed

- `scripts/deploy/deploy.sh` shows the previous version as its tag
  (`v1.0.1`, it printed `1.0.1`) and says « même version, redéployée » when
  the running version is deployed again; its rollback message names the
  previous version the same way.
- `scripts/release/changelog.py release` also moves the `[Unreleased]`
  compare link to the new tag and adds the version's own link.
