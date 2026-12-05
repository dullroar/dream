"""Tests for the source adapter of the export files that the user supplies.

All content is synthetic. Each test uses a temporary state directory. No test
reads the real home.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream.adapters import imported, load_adapters
from dream.adapters.base import SourceAdapter, SourceContext
from dream.config import default_config
from dream.records import record_schema
from dream.repo_identity import RepoIdentity
from dream.schema_check import validate

ADAPTER = imported.ADAPTER
CLONE_ID = "c" * 16
OTHER_CLONE_ID = "d" * 16

MEMORY_TEXT = "# Build facts\n\nRun make test before a commit.\n"


def _can_symlink() -> bool:
    """Return true when this platform and this user can make a symlink."""
    if not hasattr(os, "symlink"):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.symlink(os.path.join(tmp, "target"), os.path.join(tmp, "link"))
        except (OSError, NotImplementedError):
            return False
    return True


CAN_SYMLINK = _can_symlink()
needs_symlink = unittest.skipUnless(CAN_SYMLINK, "os.symlink is not permitted on this platform")


def line(role: str, text: str, second: int = 1) -> str:
    return json.dumps({"timestamp": f"2026-02-01T08:00:{second:02d}Z", "role": role, "text": text})


def tree_state(root: Path) -> dict[str, str]:
    """Return a map from each file below the root to the hash of its content."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class ImportedAdapterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        self.state = self.base / "state"
        self.state.mkdir()
        patcher = mock.patch.dict(os.environ, {"DREAM_STATE_DIR": str(self.state)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.base / "repo"
        (self.root / ".git").mkdir(parents=True)
        self.home = self.base / "home"
        self.home.mkdir()
        self.imports = self.state / "imports" / CLONE_ID

    # Helpers

    def put(self, name: str, content: str | bytes, clone_id: str = CLONE_ID) -> Path:
        """Write one import file for a clone."""
        folder = self.state / "imports" / clone_id
        folder.mkdir(parents=True, exist_ok=True)
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        (folder / name).write_bytes(data)
        return folder / name

    def context(self, watermark=None, config=None, clone_id=CLONE_ID):
        repo = RepoIdentity(
            root=self.root,
            git_dir=self.root / ".git",
            common_dir=self.root / ".git",
            head="0" * 40,
            branch="main",
            clone_id=clone_id,
            worktree_id="w" * 16,
        )
        return SourceContext(repo=repo, config=config or default_config(), home=self.home, watermark=watermark)

    def collect(self, **arguments):
        return ADAPTER.collect(self.context(**arguments))

    # The required tests

    def test_import_has_provenance(self):
        self.put("copilot-memory.md", MEMORY_TEXT)
        self.put("session.jsonl", line("user", "Why does the build fail?", 1) + "\n\n" + line("assistant", "It needs config/build.toml.", 2) + "\n")

        records, coverage, watermark = self.collect()

        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (2, 2, 0))
        self.assertEqual(coverage.format_version, "import-jsonl-1; import-md-1")
        self.assertEqual(
            [(r.locator, r.trust, r.start, r.end, r.timestamp, r.content) for r in records],
            [
                ("import:copilot-memory.md", "agent_memory", 1, 3, "", MEMORY_TEXT),
                ("import:session.jsonl", "transcript", 1, 1, "2026-02-01T08:00:01Z", "user: Why does the build fail?"),
                (
                    "import:session.jsonl",
                    "transcript",
                    3,
                    3,
                    "2026-02-01T08:00:02Z",
                    "assistant: It needs config/build.toml.",
                ),
            ],
        )
        schema = record_schema()
        for record in records:
            self.assertEqual(record.source, "imported")
            self.assertEqual(record.clone_id, CLONE_ID)
            self.assertTrue(record.locator.startswith("import:"))
            self.assertEqual(validate(record.to_dict(), schema), [])
        self.assertEqual(len({record.evidence_id for record in records}), 3)
        self.assertIsInstance(watermark, str)

    def test_file_outside_import_directory_refused(self):
        # A file of a different clone, and a file in a different location.
        self.put("other.md", "# Other\n\nA fact of the other clone.\n", clone_id=OTHER_CLONE_ID)
        outside = self.base / "outside.md"
        outside.write_text("# Outside\n\nA fact from outside.\n", encoding="utf-8")
        self.put("mine.md", MEMORY_TEXT)

        # A clone identifier that points at a different directory is refused.
        for clone_id in ("..", f"../{OTHER_CLONE_ID}", f"{CLONE_ID}/../{OTHER_CLONE_ID}", str(self.base), ""):
            with self.subTest(clone_id=clone_id):
                records, coverage, _watermark = self.collect(clone_id=clone_id)
                self.assertEqual(records, [])
                self.assertEqual(coverage.status, "failed")
                self.assertIn("clone identifier", coverage.reason)

        # The adapter reads only the directory of its clone.
        records, coverage, _watermark = self.collect()
        self.assertEqual([record.locator for record in records], ["import:mine.md"])
        self.assertEqual(coverage.status, "complete", coverage.reason)

        # A subdirectory is not read.
        (self.imports / "nested").mkdir()
        (self.imports / "nested" / "deep.md").write_text("# Deep\n", encoding="utf-8")
        records, coverage, _watermark = self.collect()
        self.assertEqual([record.locator for record in records], ["import:mine.md"])
        self.assertEqual(coverage.status, "partial")
        self.assertIn("subdirectories", coverage.reason)

        if CAN_SYMLINK:
            # A link in the import directory to a file outside it is refused.
            os.symlink(outside, self.imports / "link.md")
            records, coverage, _watermark = self.collect()
            self.assertEqual([record.locator for record in records], ["import:mine.md"])
            self.assertEqual(coverage.status, "partial")
            self.assertIn("refused", coverage.reason)
            self.assertIn("link.md", coverage.reason)
        for record in records:
            self.assertNotIn("outside", record.content)
            self.assertNotIn("other clone", record.content)

    def test_unknown_format_is_failed(self):
        cases = {
            "export.csv": "timestamp,role,text\n",
            "noextension": "text\n",
            "not-json.jsonl": "this is not JSON\n",
            "list.jsonl": "[1, 2]\n",
            "missing-key.jsonl": json.dumps({"timestamp": "2026-02-01T08:00:00Z", "role": "user"}) + "\n",
            "wrong-type.jsonl": json.dumps({"timestamp": 5, "role": "user", "text": "A"}) + "\n",
            "binary.md": b"# Title\x00\x01\n",
            "not-utf8.md": b"# Title \xff\xfe\n",
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                good = self.put("good.md", MEMORY_TEXT)
                bad = self.put(name, content)
                records, coverage, watermark = self.collect(watermark="earlier")
                self.assertEqual(records, [])
                self.assertEqual(coverage.status, "failed")
                self.assertIn("format that the adapter does not know", coverage.reason)
                self.assertIn(name, coverage.reason)
                self.assertEqual(coverage.read, 0)
                self.assertEqual(watermark, "earlier")
                bad.unlink()
                good.unlink()

    # More tests

    def test_loader_finds_adapter(self):
        found, _missing = load_adapters()
        self.assertIs(found["imported"], ADAPTER)
        self.assertIsInstance(ADAPTER, SourceAdapter)
        self.assertEqual(ADAPTER.name, "imported")

    def test_no_directory_is_unavailable(self):
        records, coverage, watermark = self.collect(watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertTrue(coverage.reason)
        self.assertEqual(watermark, "earlier")

    def test_content_is_redacted(self):
        secret = "".join(["gh", "p_", "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"])
        self.put("notes.md", f"# Notes\n\nThe token is {secret} for the demo.\n")
        self.put("chat.jsonl", line("user", f"Use {secret} now.") + "\n")

        records, coverage, _watermark = self.collect()

        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual(len(records), 2)
        for record in records:
            self.assertNotIn(secret, record.content)
            self.assertIn("[REDACTED:", record.content)

    def test_restricted_and_hidden_names_are_excluded(self):
        self.put("auth.json", "{}\n")
        self.put(".hidden.md", "# Hidden\n")
        self.put("mine.md", MEMORY_TEXT)

        records, coverage, _watermark = self.collect()

        self.assertEqual([record.locator for record in records], ["import:mine.md"])
        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (3, 1, 2))

    def test_session_history_off_excludes_json_lines(self):
        self.put("mine.md", MEMORY_TEXT)
        self.put("chat.jsonl", line("user", "A question.") + "\n")
        config = default_config()
        config = dataclasses.replace(
            config, repository=dataclasses.replace(config.repository, include_session_history=False)
        )

        records, coverage, _watermark = self.collect(config=config)

        self.assertEqual([record.trust for record in records], ["agent_memory"])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.excluded, 1)
        self.assertIn("session history", coverage.reason)

    def test_watermark_changes_only_with_the_files(self):
        path = self.put("mine.md", MEMORY_TEXT)
        _records, _coverage, first = self.collect()
        _records, _coverage, second = self.collect(watermark=first)
        self.assertEqual(first, second)

        path.write_text(MEMORY_TEXT + "\nA new fact.\n", encoding="utf-8")
        records, _coverage, third = self.collect(watermark=first)
        self.assertNotEqual(first, third)
        self.assertIn("A new fact.", records[0].content)

    def test_adapter_is_read_only(self):
        self.put("mine.md", MEMORY_TEXT)
        self.put("chat.jsonl", line("user", "A question.") + "\n")
        self.put("bad.csv", "a,b\n")
        before = tree_state(self.base)
        self.collect()
        self.assertEqual(tree_state(self.base), before)

    def test_crlf_and_empty_files(self):
        self.put("empty.md", "\n")
        self.put("windows.md", "# Title\r\n\r\nA fact.\r\n")
        self.put("windows.jsonl", line("user", "A question.") + "\r\n")

        records, coverage, _watermark = self.collect()

        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual(
            [(record.locator, record.end, record.content) for record in records],
            [
                ("import:windows.jsonl", 1, "user: A question."),
                ("import:windows.md", 3, "# Title\n\nA fact.\n"),
            ],
        )

    @needs_symlink
    def test_linked_import_directory_is_refused(self):
        target = self.base / "elsewhere"
        target.mkdir()
        (target / "stolen.md").write_text("# Elsewhere\n", encoding="utf-8")
        (self.state / "imports").mkdir()
        os.symlink(target, self.imports, target_is_directory=True)

        records, coverage, _watermark = self.collect()

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertIn("outside", coverage.reason)


if __name__ == "__main__":
    unittest.main()
