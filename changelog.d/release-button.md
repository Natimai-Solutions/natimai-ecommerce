### Added

- Release from the GitHub interface, with no command on a workstation
  (DEPLOYMENT.md §8.1): *Actions → « Préparer une version »*
  (`.github/workflows/prepare-release.yml`) takes a version (`X.Y.Z`,
  `patch`, `minor` or `major`; empty = next patch), checks it is above the
  latest release and not tagged yet, folds `changelog.d/` into
  `CHANGELOG.md` on a branch `release/vX.Y.Z`, starts the CI on it and opens
  the pull request « Version X.Y.Z » (or, when the repository does not let
  Actions open pull requests, gives the link to open it by hand).
- `.github/workflows/tag-release.yml`: when a merge on `main` brings a
  `## [X.Y.Z]` section whose tag is missing, it tags the merge commit
  `vX.Y.Z` and starts `release.yml` on that tag. An existing tag is never
  moved; a tag created by hand keeps working as before.
- CI: on a `release/v*` pull request, the « Périmètre des changements » job
  fails when `changelog.d/` still holds fragments (brought in by *Update
  branch*), since they would not be folded into that version.
- `scripts/release/changelog.py latest`, `next [patch|minor|major|X.Y.Z]`
  and `notes X.Y.Z`.

### Changed

- `release.yml` can also be started by hand (or by `tag-release.yml`) on a
  tag reference, never on a branch; the signature identity stays
  `release.yml@refs/tags/vX.Y.Z`. The GitHub release it creates takes the
  version's `CHANGELOG.md` section as its notes (generated notes when the
  tag has none).
