### Changed

- Changelog: a pull request adds its entry as a file under `changelog.d/`
  instead of editing `CHANGELOG.md`, where every PR inserted at the same place
  and each merge put the others in conflict.
  `scripts/release/changelog.py release X.Y.Z` folds the fragments (and the
  entries still under « [Unreleased] ») into `CHANGELOG.md` before a tag;
  `check` runs in CI on every PR, and the script has its own tests in the
  « scripts » job.
- CI and security scans: a pull request that only touches documentation
  (Markdown, `docs/`, `changelog.d/`) no longer runs the test jobs, CodeQL or
  the image builds and Trivy scans; gitleaks still runs, and « CI verte » goes
  green.
