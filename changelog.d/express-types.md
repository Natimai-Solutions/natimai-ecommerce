### Fixed

- Storefront SSR server: the Express types follow the Express it runs
  (`@types/express` 4.17, was 5.0 for Express 4.22). A root
  `pnpm.overrides` entry keeps them there for `@types/compression`, which
  asks for any version, and Dependabot no longer proposes their next major.
  The Dependabot note on Express 5 is corrected: Quasar builds
  `dist/ssr/package.json` from `frontend/src-ssr/package.json`, so a bump
  there does take effect; Express 5 needs the page catch-all route of
  `src-ssr/middlewares/render.ts` to become `{*path}`.
- `frontend/src-ssr/pnpm-lock.yaml` is removed (and ignored): stale, and
  read by nothing, since `frontend/src-ssr` is a package of the root pnpm
  workspace, installed from the root lockfile by the CI and the image.
