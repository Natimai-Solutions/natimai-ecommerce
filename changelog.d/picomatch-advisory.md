### Security

- `pnpm audit` no longer ignores GHSA-fc5q-39xc-vjpf (`picomatch`): the
  advisory is gone from npm's advisory data, and both locked versions (2.3.2,
  4.0.7) are the latest of their lines and patched for the `picomatch`
  advisories that remain. The `pnpm.auditConfig` block is removed.
- Development tooling refreshed within its ranges for the advisories
  `pnpm audit` reported (none of them in the production dependencies):
  `cross-spawn` 7.1.2, `minimatch` 11.0.12 (through `typescript-eslint` and
  `@typescript-eslint/*` 8.75.0), `@intlify/shared` and
  `@intlify/message-compiler` 11.4.28, `vitest` and `@vitest/*` 4.1.12.
  `pnpm audit` reports no vulnerability.
