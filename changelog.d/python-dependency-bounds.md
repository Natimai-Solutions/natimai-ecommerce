### Changed

- Backend dependencies: every direct dependency is capped at its next major
  (next minor for a 0.x version), so a lock refresh can no longer pull an
  untested major; Dependabot raises the cap in its own pull request.
  `sqlalchemy[asyncio]` is declared directly (capped below 2.1) so greenlet,
  which every async session call goes through, stays installed.
