# Changelog fragments

Each pull request adds **its own file** here instead of editing
`CHANGELOG.md`. Several PRs open at once, all of them to be brought up to
date with `main` before merging, all inserted their entry at the same place
of the changelog: every merge put the others in conflict. Separate files
never conflict.

## Writing one

- One file per change, named after it: `changelog.d/<short-topic>.md`
  (`freight-billing-basis.md`, `payment-reject.md`). Pick a name no other open
  PR uses; the branch name works.
- Content: Keep a Changelog sections, in English, each with its `-` entries:

  ```markdown
  ### Added

  - Logistics routes: an import route says how its freight is billed…

  ### Fixed

  - Product page: the price follows the cart's import route…
  ```

  The sections are `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`,
  `Security`. An entry may run over several lines (indented) or hold a nested
  list.
- `python3 scripts/release/changelog.py check` validates the fragments (the CI
  runs it on every PR); `preview` prints the next release's notes.

## At release

*Actions → « Préparer une version » → Run workflow* (docs/DEPLOYMENT.md §8.1)
runs, on a branch `release/vX.Y.Z` and in the pull request it opens:

```bash
python3 scripts/release/changelog.py release X.Y.Z
```

It moves the entries still under « [Unreleased] » in `CHANGELOG.md` and every
fragment under `## [X.Y.Z] - <date>`, section by section, and deletes the
fragments. Nothing is written if one of them cannot be read as above. Merging
that pull request tags `vX.Y.Z` and publishes the release, whose notes are
that section. The command also works by hand, from a checkout.
