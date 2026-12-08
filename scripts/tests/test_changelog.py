#!/usr/bin/env python3
"""Tests of scripts/release/changelog.py (run by CI's « scripts » job).

    python3 scripts/tests/test_changelog.py
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "release" / "changelog.py"
_spec = importlib.util.spec_from_file_location("changelog", _SCRIPT)
assert _spec and _spec.loader
changelog = importlib.util.module_from_spec(_spec)
sys.modules["changelog"] = changelog
_spec.loader.exec_module(changelog)

HEAD = """# Changelog

Intro.

## [Unreleased]
"""
OLD = """## [0.0.1] - 2026-07-07

First tagged state.
"""


class Workspace:
    def __init__(self, unreleased: str, fragments: dict[str, str]) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.changelog = root / "CHANGELOG.md"
        self.changelog.write_text(f"{HEAD}{unreleased}\n{OLD}", encoding="utf-8")
        self.directory = root / "changelog.d"
        self.directory.mkdir()
        (self.directory / "README.md").write_text("# Help, not a fragment\n")
        for name, text in fragments.items():
            (self.directory / name).write_text(text, encoding="utf-8")

    def release(self, version: str = "1.0.0") -> list[Path]:
        return changelog.release(
            version, dt.date(2026, 12, 5), self.changelog, self.directory
        )

    def close(self) -> None:
        self._tmp.cleanup()


class ReleaseTest(unittest.TestCase):
    def test_entries_and_fragments_fold_by_section_in_order(self) -> None:
        ws = Workspace(
            "\n### Fixed\n\n- Old fix.\n\n### Added\n\n- Old feature,\n  on two lines.\n\n### Fixed\n\n- Second old fix.\n",
            {
                "b-boat.md": "### Added\n\n- Boat billing.\n",
                "a-blockers.md": "### Fixed\n\n- Blockers.\n  - nested detail\n\n### Security\n\n- DOMPurify.\n",
            },
        )
        self.addCleanup(ws.close)
        removed = ws.release()
        self.assertEqual(sorted(p.name for p in removed), ["a-blockers.md", "b-boat.md"])
        self.assertEqual(
            sorted(p.name for p in ws.directory.iterdir()), ["README.md"]
        )
        self.assertEqual(
            ws.changelog.read_text(encoding="utf-8"),
            HEAD
            + "\n## [1.0.0] - 2026-12-05\n\n"
            + "### Added\n\n- Old feature,\n  on two lines.\n- Boat billing.\n\n"
            + "### Fixed\n\n- Old fix.\n- Second old fix.\n- Blockers.\n  - nested detail\n\n"
            + "### Security\n\n- DOMPurify.\n\n"
            + OLD,
        )

    def test_a_second_release_starts_from_an_empty_unreleased(self) -> None:
        ws = Workspace("", {"x.md": "### Changed\n\n- One.\n"})
        self.addCleanup(ws.close)
        ws.release("1.0.0")
        (ws.directory / "y.md").write_text("### Removed\n\n- Two.\n")
        ws.release("1.1.0")
        text = ws.changelog.read_text(encoding="utf-8")
        self.assertLess(text.index("## [1.1.0]"), text.index("## [1.0.0]"))
        self.assertIn("## [Unreleased]\n\n## [1.1.0] - 2026-12-05\n\n### Removed\n\n- Two.\n", text)

    def test_the_compare_links_follow_the_release(self) -> None:
        base = "https://github.com/o/r"
        ws = Workspace("", {"x.md": "### Added\n\n- X.\n"})
        self.addCleanup(ws.close)
        ws.changelog.write_text(
            ws.changelog.read_text(encoding="utf-8")
            + f"\n[Unreleased]: {base}/compare/v0.0.1...HEAD\n[0.0.1]: {base}/releases/tag/v0.0.1\n",
            encoding="utf-8",
        )
        ws.release("1.0.0")
        self.assertTrue(
            ws.changelog.read_text(encoding="utf-8").endswith(
                f"[Unreleased]: {base}/compare/v1.0.0...HEAD\n"
                f"[1.0.0]: {base}/compare/v0.0.1...v1.0.0\n"
                f"[0.0.1]: {base}/releases/tag/v0.0.1\n"
            )
        )

    def test_what_would_be_lost_is_refused(self) -> None:
        cases = {
            "unknown section": "### Improved\n\n- X.\n",
            "text before a heading": "Some text.\n\n### Added\n\n- X.\n",
            "empty section": "### Added\n\n### Fixed\n\n- X.\n",
            "no entry": "\n",
            "not a list": "### Added\n\nA paragraph.\n",
            "other heading level": "### Added\n\n- X.\n## Notes\nmore\n",
            "deeper heading": "### Added\n\n- X.\n#### Detail\n",
        }
        for label, text in cases.items():
            with self.subTest(label):
                ws = Workspace("", {"bad.md": text})
                self.addCleanup(ws.close)
                before = ws.changelog.read_text(encoding="utf-8")
                with self.assertRaises(changelog.FragmentError):
                    ws.release()
                # Nothing written, nothing deleted.
                self.assertEqual(ws.changelog.read_text(encoding="utf-8"), before)
                self.assertTrue((ws.directory / "bad.md").exists())

    def test_a_misnamed_fragment_is_refused(self) -> None:
        for name in ("x.markdown", "x.MD", "x.txt", "x"):
            with self.subTest(name):
                ws = Workspace("", {"ok.md": "### Added\n\n- A.\n", name: "### Added\n\n- B.\n"})
                self.addCleanup(ws.close)
                with self.assertRaises(changelog.FragmentError):
                    ws.release()
                self.assertTrue((ws.directory / "ok.md").exists())
        ws = Workspace("", {".gitkeep": "", "ok.md": "### Added\n\n- A.\n"})
        self.addCleanup(ws.close)
        self.assertEqual([p.name for p in ws.release()], ["ok.md"])

    def test_a_bad_version_or_a_released_one_is_refused(self) -> None:
        ws = Workspace("", {"x.md": "### Added\n\n- X.\n"})
        self.addCleanup(ws.close)
        for version in ("v1.0.0", "1.0", "0.0.1"):
            with self.subTest(version), self.assertRaises(changelog.FragmentError):
                ws.release(version)

    def test_nothing_to_release_is_refused(self) -> None:
        ws = Workspace("", {})
        self.addCleanup(ws.close)
        with self.assertRaises(changelog.FragmentError):
            ws.release()

    def test_the_repository_fragments_are_valid(self) -> None:
        """The real CHANGELOG.md and changelog.d/ fold as they are."""
        changelog.collect(changelog.CHANGELOG, changelog.FRAGMENTS)


class VersionTest(unittest.TestCase):
    """``latest``, ``next`` and ``notes``, read by the release workflows."""

    def released(self) -> Workspace:
        ws = Workspace("", {"x.md": "### Added\n\n- X.\n"})
        self.addCleanup(ws.close)
        ws.changelog.write_text(
            ws.changelog.read_text(encoding="utf-8")
            + "\n[Unreleased]: https://github.com/o/r/compare/v0.0.1...HEAD\n"
            + "[0.0.1]: https://github.com/o/r/releases/tag/v0.0.1\n",
            encoding="utf-8",
        )
        ws.release("1.2.3")
        return ws

    def test_latest_is_the_top_released_heading(self) -> None:
        ws = self.released()
        self.assertEqual(changelog.latest(ws.changelog), "1.2.3")
        self.assertEqual(changelog.released_versions(ws.changelog), ["1.2.3", "0.0.1"])

    def test_no_released_version_is_an_error(self) -> None:
        ws = Workspace("", {})
        self.addCleanup(ws.close)
        ws.changelog.write_text(HEAD, encoding="utf-8")
        with self.assertRaises(changelog.FragmentError):
            changelog.latest(ws.changelog)
        with self.assertRaises(changelog.FragmentError):
            changelog.next_version("", ws.changelog)

    def test_next_bumps_or_validates(self) -> None:
        ws = self.released()
        cases = {
            "": "1.2.4",
            "patch": "1.2.4",
            " Minor ": "1.3.0",
            "major": "2.0.0",
            "1.2.10": "1.2.10",
            "v1.3.0": "1.3.0",
            "01.3.0": "1.3.0",
        }
        for wanted, expected in cases.items():
            with self.subTest(wanted):
                self.assertEqual(changelog.next_version(wanted, ws.changelog), expected)

    def test_next_refuses_a_bad_or_an_old_version(self) -> None:
        ws = self.released()
        for wanted in ("1.2", "1.2.3.4", "1.2.3-rc1", "vv1.3.0", "next", "1.2.3", "1.2.2", "0.9.9"):
            with self.subTest(wanted), self.assertRaises(changelog.FragmentError):
                changelog.next_version(wanted, ws.changelog)

    def test_notes_print_the_section_without_heading_nor_links(self) -> None:
        ws = self.released()
        self.assertEqual(changelog.notes("1.2.3", ws.changelog), "### Added\n\n- X.\n")
        # The last section stops before the link definitions.
        self.assertEqual(changelog.notes("0.0.1", ws.changelog), "First tagged state.\n")
        with self.assertRaises(changelog.FragmentError):
            changelog.notes("1.2", ws.changelog)
        with self.assertRaises(changelog.FragmentError):
            changelog.notes("9.9.9", ws.changelog)

    def test_the_repository_has_a_latest_version(self) -> None:
        version = changelog.latest()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertTrue(changelog.notes(version))


if __name__ == "__main__":
    unittest.main(verbosity=2)
