#!/usr/bin/env python3
"""Changelog fragments: one file per change, folded into CHANGELOG.md at release.

Every pull request used to add its entry at the top of « ## [Unreleased] » in
CHANGELOG.md. With several PRs open at once and branches that must be up to
date with main before merging, each merge put the others in conflict on that
one file (December 2026). A PR now adds its own file under ``changelog.d/``:
two PRs never touch the same lines.

    python3 scripts/release/changelog.py check            # validate the fragments
    python3 scripts/release/changelog.py preview          # the next release's notes
    python3 scripts/release/changelog.py release 1.4.0    # fold them into CHANGELOG.md
    python3 scripts/release/changelog.py latest           # the latest released version
    python3 scripts/release/changelog.py next minor       # the version to release
    python3 scripts/release/changelog.py notes 1.4.0      # a released version's notes

A fragment is Markdown: one or more Keep a Changelog headings (``### Added``,
``### Changed``, ``### Deprecated``, ``### Removed``, ``### Fixed``,
``### Security``), each followed by its ``-`` entries. ``release`` merges the
entries still under « [Unreleased] » in CHANGELOG.md with every fragment,
section by section (fragments in file-name order), writes them under
``## [X.Y.Z] - <date>``, leaves an empty « [Unreleased] », moves the
« [Unreleased]: …/compare/vA.B.C...HEAD » link to the new tag (adding the
``[X.Y.Z]`` compare link) and deletes the fragments. ``latest``, ``next`` and
``notes`` serve the release workflows (.github/workflows/prepare-release.yml,
tag-release.yml, release.yml). Standard library only: it runs wherever
``python3`` does.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHANGELOG = ROOT / "CHANGELOG.md"
FRAGMENTS = ROOT / "changelog.d"
#: Keep a Changelog's sections, in its order.
SECTIONS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
UNRELEASED = "## [Unreleased]"
_HEADING = re.compile(r"^### (.+?)\s*$")
_OTHER_HEADING = re.compile(r"^#{1,6}(\s|$)")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
#: A released version's heading: ``## [X.Y.Z] - <date>``.
_RELEASED = re.compile(r"^## \[(?P<version>\d+\.\d+\.\d+)\]", re.M)
#: A link reference definition (``[1.0.0]: https://…``), at the bottom of the file.
_LINK_DEFINITION = re.compile(r"^\[[^\]]+\]: \S+")
BUMPS = ("patch", "minor", "major")
#: The link reference of the Unreleased heading, at the bottom of CHANGELOG.md.
_UNRELEASED_LINK = re.compile(
    r"^\[Unreleased\]: (?P<base>\S+)/compare/(?P<previous>\S+)\.\.\.HEAD[ \t]*$", re.M
)


class FragmentError(ValueError):
    """A fragment or the Unreleased block cannot be folded as written."""


def fragment_paths(directory: Path = FRAGMENTS) -> list[Path]:
    """The fragments, in file-name order (README.md is the directory's help)."""
    if not directory.is_dir():
        return []
    paths = []
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or path.name.lower() == "readme.md":
            continue
        # Anything else is meant as a fragment: a misnamed one (« .markdown »,
        # « .MD », no extension, a sub-directory) would be skipped silently by
        # « check » and left out of the release notes.
        if not path.is_file() or not path.name.endswith(".md"):
            raise FragmentError(
                f"{path.relative_to(directory.parent)}: a fragment is a "
                "« <topic>.md » file directly in changelog.d/"
            )
        paths.append(path)
    return paths


def parse_sections(text: str, source: str) -> dict[str, list[str]]:
    """``{section: [entry blocks]}`` of a fragment or of the Unreleased block.

    An entry is a ``-`` line with its continuation lines (indented, or a
    nested list), kept verbatim. Text before the first heading, an unknown
    heading or a heading with no entry is an error: it would be lost.
    """
    sections: dict[str, list[str]] = {}
    current: str | None = None
    entry: list[str] = []

    def flush() -> None:
        if current is not None and entry:
            block = "\n".join(entry).rstrip()
            if block:
                sections.setdefault(current, []).append(block)
        entry.clear()

    for number, line in enumerate(text.splitlines(), start=1):
        heading = _HEADING.match(line)
        if heading:
            flush()
            name = heading.group(1)
            if name not in SECTIONS:
                raise FragmentError(
                    f"{source}:{number}: unknown section « {name} » "
                    f"(expected one of {', '.join(SECTIONS)})"
                )
            current = name
            sections.setdefault(current, [])
            continue
        if _OTHER_HEADING.match(line):
            # Kept as an entry's continuation it would land in CHANGELOG.md
            # as a heading of its own and cut the version's notes in two.
            raise FragmentError(
                f"{source}:{number}: only « ### Section » headings are allowed"
            )
        if not line.strip():
            if entry:
                entry.append("")
            continue
        if current is None:
            raise FragmentError(
                f"{source}:{number}: text before the first « ### Section » heading"
            )
        if line.startswith("- "):
            flush()
            entry.append(line)
        elif entry:
            entry.append(line)
        else:
            raise FragmentError(
                f"{source}:{number}: an entry starts with « - » under its section"
            )
    flush()
    empty = [name for name, entries in sections.items() if not entries]
    if empty:
        raise FragmentError(f"{source}: section(s) with no entry: {', '.join(empty)}")
    if not sections:
        raise FragmentError(f"{source}: no entry")
    return sections


def split_changelog(text: str) -> tuple[str, str, str]:
    """``(head up to and including the Unreleased heading, its body, the rest)``."""
    lines = text.splitlines(keepends=True)
    try:
        start = next(i for i, line in enumerate(lines) if line.rstrip() == UNRELEASED)
    except StopIteration as exc:
        raise FragmentError(f"CHANGELOG.md: no « {UNRELEASED} » heading") from exc
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return "".join(lines[: start + 1]), "".join(lines[start + 1 : end]), "".join(lines[end:])


def merge(blocks: list[dict[str, list[str]]]) -> dict[str, list[str]]:
    merged: dict[str, list[str]] = {}
    for sections in blocks:
        for name, entries in sections.items():
            merged.setdefault(name, []).extend(entries)
    return merged


def render(sections: dict[str, list[str]]) -> str:
    parts = []
    for name in SECTIONS:
        entries = sections.get(name)
        if entries:
            parts.append(f"### {name}\n\n" + "\n".join(entries) + "\n")
    return "\n".join(parts)


def collect(changelog: Path, directory: Path) -> tuple[str, str, str, dict[str, list[str]], list[Path]]:
    head, body, rest = split_changelog(changelog.read_text(encoding="utf-8"))
    blocks = []
    if body.strip():
        blocks.append(parse_sections(body, "CHANGELOG.md [Unreleased]"))
    paths = fragment_paths(directory)
    for path in paths:
        blocks.append(parse_sections(path.read_text(encoding="utf-8"), str(path.relative_to(directory.parent))))
    return head, body, rest, merge(blocks), paths


def relink(text: str, version: str) -> str:
    """Point the Unreleased compare link at ``vversion`` and add ``[version]``'s
    link (``…/compare/<previous>...vversion``) under it; unchanged without one."""
    match = _UNRELEASED_LINK.search(text)
    if not match:
        return text
    base, previous = match.group("base"), match.group("previous")
    lines = (
        f"[Unreleased]: {base}/compare/v{version}...HEAD\n"
        f"[{version}]: {base}/compare/{previous}...v{version}"
    )
    return text[: match.start()] + lines + text[match.end() :]


def release(
    version: str,
    date: dt.date,
    changelog: Path = CHANGELOG,
    directory: Path = FRAGMENTS,
) -> list[Path]:
    """Fold the Unreleased entries and the fragments under ``version``;
    return the fragments removed."""
    if not _VERSION.match(version):
        raise FragmentError(f"version « {version} »: X.Y.Z expected (no « v »)")
    head, _body, rest, sections, paths = collect(changelog, directory)
    if f"## [{version}]" in rest:
        raise FragmentError(f"CHANGELOG.md already has a « [{version}] » section")
    if not sections:
        raise FragmentError("nothing to release: no Unreleased entry, no fragment")
    notes = render(sections)
    changelog.write_text(
        f"{head}\n## [{version}] - {date.isoformat()}\n\n{notes}\n{relink(rest, version)}",
        encoding="utf-8",
    )
    for path in paths:
        path.unlink()
    return paths


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def released_versions(changelog: Path = CHANGELOG) -> list[str]:
    """The ``## [X.Y.Z]`` headings, top of the file first."""
    return _RELEASED.findall(changelog.read_text(encoding="utf-8"))


def latest(changelog: Path = CHANGELOG) -> str:
    """The latest released version: the first ``## [X.Y.Z]`` heading."""
    versions = released_versions(changelog)
    if not versions:
        raise FragmentError("CHANGELOG.md: no released « ## [X.Y.Z] » section")
    return versions[0]


def next_version(wanted: str = "", changelog: Path = CHANGELOG) -> str:
    """The version to release: ``wanted`` as X.Y.Z (a leading « v » is
    dropped), or ``patch`` / ``minor`` / ``major`` (empty = ``patch``) applied
    to the latest released version. It must be above every released one."""
    wanted = wanted.strip()
    versions = released_versions(changelog)
    if not versions:
        raise FragmentError("CHANGELOG.md: no released « ## [X.Y.Z] » section")
    highest = max(versions, key=_key)
    bump = wanted.lower() or "patch"
    if bump in BUMPS:
        major, minor, patch = _key(versions[0])
        version = {
            "patch": f"{major}.{minor}.{patch + 1}",
            "minor": f"{major}.{minor + 1}.0",
            "major": f"{major + 1}.0.0",
        }[bump]
    else:
        version = wanted[1:] if wanted.startswith(("v", "V")) else wanted
        if not _VERSION.match(version):
            raise FragmentError(
                f"version « {wanted} »: X.Y.Z, patch, minor or major expected"
            )
        # 1.04.0 would make a tag v1.04.0 that no comparison orders as meant.
        version = ".".join(str(part) for part in _key(version))
    if _key(version) <= _key(highest):
        raise FragmentError(
            f"version {version}: must be above the latest released version ({highest})"
        )
    return version


def notes(version: str, changelog: Path = CHANGELOG) -> str:
    """The entries of the released ``## [version]`` section, without its
    heading nor the link definitions that close the file."""
    lines = changelog.read_text(encoding="utf-8").splitlines()
    heading = f"## [{version}]"
    try:
        start = next(
            i for i, line in enumerate(lines)
            if line == heading or line.startswith(heading + " ")
        )
    except StopIteration as exc:
        raise FragmentError(f"CHANGELOG.md: no « {heading} » section") from exc
    body: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## ") or _LINK_DEFINITION.match(line):
            break
        body.append(line)
    text = "\n".join(body).strip()
    if not text:
        raise FragmentError(f"CHANGELOG.md: « {heading} » has no entry")
    return text + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="validate the fragments and the Unreleased block")
    sub.add_parser("preview", help="print the next release's notes")
    rel = sub.add_parser("release", help="fold everything under a version")
    rel.add_argument("version", help="X.Y.Z, the tag without its « v »")
    rel.add_argument("--date", help="YYYY-MM-DD (default: today, local time)")
    sub.add_parser("latest", help="print the latest released version")
    nxt = sub.add_parser("next", help="print the version to release, validated")
    nxt.add_argument(
        "version", nargs="?", default="",
        help="X.Y.Z, or patch / minor / major (default: patch)",
    )
    nts = sub.add_parser("notes", help="print a released version's notes")
    nts.add_argument("version", help="X.Y.Z")
    args = parser.parse_args(argv)
    try:
        if args.command == "latest":
            print(latest())
            return 0
        if args.command == "next":
            print(next_version(args.version))
            return 0
        if args.command == "notes":
            print(notes(args.version), end="")
            return 0
        if args.command == "release":
            date = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
            removed = release(args.version, date)
            print(f"CHANGELOG.md: [{args.version}] written, {len(removed)} fragment(s) folded.")
            for path in removed:
                print(f"  removed {path.relative_to(ROOT)}")
            return 0
        _head, _body, _rest, sections, paths = collect(CHANGELOG, FRAGMENTS)
        if args.command == "preview":
            print(render(sections), end="")
        else:
            print(f"{len(paths)} fragment(s) OK.")
        return 0
    except FragmentError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
