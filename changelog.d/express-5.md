### Changed

- Storefront SSR server: Express 5.3 (was 4.22), with `@types/express` 5.0
  (also in the root `pnpm.overrides` entry). The page catch-all route is
  written `{*path}`, the route syntax of Express 5 (path-to-regexp 8), as in
  Quasar's own Express template; pages, nested paths, `robots.txt`,
  `sitemap.xml`, the RSS feed, `/favicon.ico`, `/branding/…` and the static
  files are routed as before. Static files now go out with the media types of
  `mime-types` 3: `text/javascript` for scripts (was
  `application/javascript`), `image/vnd.microsoft.icon` for the bundled
  `favicon.ico` (was `image/x-icon`). Dependabot keeps leaving the next
  Express major to a change of its own.
