### Changed

- Frontends: Node 26, the LTS line « Lithium » since 28 October 2026, in the
  storefront and back-office images (`node:26-alpine`, was `node:24-alpine`)
  and in the CI (`node-version: 26`); `@types/node` 26. Node 26 no longer
  ships corepack: the images install pnpm with npm, at the version of the
  root `packageManager` (10.0.0). The storefront's runner no longer deletes
  corepack and yarn, which the Node 26 images do not contain.
- Docs: the README and the contribution guide ask for Node 26 (was « Node
  22+ »); the deployment guide's example base images are the current ones
  (`node:26-alpine`, `python:3.14-slim`).
