"""Tests for the source adapter of the memory directory of the repository.

All files are synthetic. Each test uses a temporary directory.
"""
from __future__ import annotations

import dataclasses
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import pathsafe
from dream.adapters import load_adapters, repository_memory
from dream.adapters.base import SourceAdapter, SourceContext
from dream.config import default_config
from dream.records import content_hash
from dream.repo_identity import RepoIdentity

ADAPTER = repository_memory.ADAPTER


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


needs_symlink = unittest.skipUnless(_can_symlink(), "os.symlink is not permitted on this platform")
needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


class MemoryAdapterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(os.path.realpath(temporary.name))
        self.root = base / "repo"
        self.root.mkdir()
        self.outside = base / "outside"
        self.outside.mkdir()
        self.home = base / "home"
        self.home.mkdir()
        self.memory = self.root / "memory"

    def context(self, watermark=None, config=None):
        repo = RepoIdentity(
            root=self.root,
            git_dir=self.root / ".git",
            common_dir=self.root / ".git",
            head="0" * 40,
            branch="main",
            clone_id="c" * 16,
            worktree_id="w" * 16,
        )
        return SourceContext(repo=repo, config=config or default_config(), home=self.home, watermark=watermark)

    def test_adapter_is_loaded_by_module_name(self):
        found, _missing = load_adapters()
        self.assertIs(found["repository_memory"], ADAPTER)
        self.assertIsInstance(ADAPTER, SourceAdapter)
        self.assertEqual(ADAPTER.name, "repository_memory")

    def test_nested_files_found(self):
        front_matter = '---\ngist: "Read me when: you test"\n---\n\nA fact.\n'
        write(self.memory / "fact.md", front_matter)
        write(self.memory / "AGENTS.md", "# Index\n")
        write(self.memory / "area" / "AGENTS.md", "# Nested index\n")
        write(self.memory / "area" / "deep" / "er" / "note.txt", "no front matter\n")
        write(self.root / "docs" / "other.md", "not a memory\n")

        records, coverage, watermark = ADAPTER.collect(self.context())

        self.assertEqual(
            [record.locator for record in records],
            ["memory/AGENTS.md", "memory/area/AGENTS.md", "memory/area/deep/er/note.txt", "memory/fact.md"],
        )
        by_locator = {record.locator: record for record in records}
        # The front matter stays in the content. A file without front matter is permitted.
        self.assertEqual(by_locator["memory/fact.md"].content, front_matter)
        self.assertEqual(by_locator["memory/area/deep/er/note.txt"].content, "no front matter\n")
        for record in records:
            self.assertEqual(record.trust, "shared_memory")
            self.assertEqual(record.source, "repository_memory")
            self.assertEqual(record.clone_id, "c" * 16)
            self.assertEqual(record.content_hash, content_hash(record.content))
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (4, 4, 0))
        self.assertEqual(
            repository_memory.parse_watermark(watermark),
            {record.locator: record.content_hash for record in records},
        )

    def test_configured_directory(self):
        write(self.memory / "default.md", "default\n")
        write(self.root / "notes" / "shared" / "a.md", "configured\n")
        config = default_config()
        config = dataclasses.replace(
            config, repository=dataclasses.replace(config.repository, memory_directory="notes/shared")
        )
        records, coverage, _watermark = ADAPTER.collect(self.context(config=config))
        self.assertEqual([record.locator for record in records], ["notes/shared/a.md"])
        self.assertEqual(coverage.status, "complete")

    def test_missing_directory(self):
        records, coverage, watermark = ADAPTER.collect(self.context())
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.found, 0)
        self.assertEqual(coverage.reason, "no memory directory")
        self.assertEqual(repository_memory.parse_watermark(watermark), {})

    def test_empty_directory(self):
        self.memory.mkdir()
        (self.memory / "empty-subdirectory").mkdir()
        records, coverage, _watermark = ADAPTER.collect(self.context())
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.found, 0)
        self.assertEqual(coverage.reason, "")

    @needs_git
    def test_untracked_file_read(self):
        write(self.memory / "tracked.md", "tracked\n")
        write(self.memory / "untracked.md", "untracked\n")
        write(self.memory / "local" / "ignored.md", "ignored\n")
        write(self.root / ".gitignore", "memory/local/\n")
        for arguments in (["init", "-q"], ["add", ".gitignore", "memory/tracked.md"]):
            subprocess.run(["git", *arguments], cwd=self.root, check=True, capture_output=True)
        listed = subprocess.run(
            ["git", "ls-files"], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.split()
        self.assertEqual(listed, [".gitignore", "memory/tracked.md"])

        records, coverage, _watermark = ADAPTER.collect(self.context())

        self.assertEqual(
            {record.locator: record.content for record in records},
            {
                "memory/tracked.md": "tracked\n",
                "memory/untracked.md": "untracked\n",
                "memory/local/ignored.md": "ignored\n",
            },
        )
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.read, 3)

    @needs_symlink
    def test_restricted_file_never_opened(self):
        value = "ENV-" + "VALUE-" + "0123456789"
        write(self.memory / "fact.md", "fact\n")
        write(self.memory / ".env", f"SETTING={value}\n")
        write(self.memory / "sub" / ".env.local", f"SETTING={value}\n")
        opened = []
        real_open = io.open

        def spy(file, *args, **kwargs):
            opened.append(os.path.basename(os.fspath(file)))
            return real_open(file, *args, **kwargs)

        # Path.read_bytes and the binary check both open through io.open.
        with mock.patch("io.open", spy), mock.patch("builtins.open", spy):
            delta = ADAPTER.collect_delta(self.context())

        self.assertIn("fact.md", opened)
        self.assertEqual([record.locator for record in delta.records], ["memory/fact.md"])
        self.assertNotIn(".env", opened)
        self.assertNotIn(".env.local", opened)
        self.assertNotIn(".env", delta.watermark)
        self.assertEqual(delta.coverage.status, "complete")
        self.assertEqual((delta.coverage.found, delta.coverage.read, delta.coverage.excluded), (3, 1, 2))

    @needs_symlink
    def test_symlink_outside_not_followed(self):
        marker = "content outside the repository"
        write(self.outside / "private.txt", marker + "\n")
        write(self.outside / "folder" / "inner.md", marker + "\n")
        write(self.memory / "real.md", "real\n")
        os.symlink(self.outside / "private.txt", self.memory / "link.md")
        os.symlink(self.outside / "folder", self.memory / "linked-folder", target_is_directory=True)

        delta = ADAPTER.collect_delta(self.context())

        self.assertEqual([record.locator for record in delta.records], ["memory/real.md"])
        for record in delta.records:
            self.assertNotIn(marker, record.content)
        self.assertNotIn("link", delta.watermark)
        self.assertEqual(delta.coverage.status, "complete")
        self.assertEqual((delta.coverage.found, delta.coverage.read, delta.coverage.excluded), (3, 1, 2))

    @needs_symlink
    def test_memory_directory_is_symlink_to_outside(self):
        write(self.outside / "private.txt", "content outside the repository\n")
        os.symlink(self.outside, self.memory, target_is_directory=True)
        records, coverage, _watermark = ADAPTER.collect(self.context())
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertNotEqual(coverage.reason, "")

    def test_watermark_skips_unchanged(self):
        write(self.memory / "same.md", "same\n")
        write(self.memory / "sub" / "edit.md", "before\n")
        write(self.memory / "sub" / "gone.md", "gone\n")

        first = ADAPTER.collect_delta(self.context())
        self.assertEqual(first.changed, ("memory/same.md", "memory/sub/edit.md", "memory/sub/gone.md"))
        self.assertEqual(first.deleted, ())

        # No change: all records are present, and no record is marked.
        second = ADAPTER.collect_delta(self.context(watermark=first.watermark))
        self.assertEqual(len(second.records), 3)
        self.assertEqual(second.changed, ())
        self.assertEqual(second.changed_records(), ())
        self.assertEqual(second.deleted, ())
        self.assertEqual(second.watermark, first.watermark)

        write(self.memory / "sub" / "edit.md", "after\n")
        write(self.memory / "new.md", "new\n")
        (self.memory / "sub" / "gone.md").unlink()

        third = ADAPTER.collect_delta(self.context(watermark=first.watermark))
        self.assertEqual(
            [record.locator for record in third.records],
            ["memory/new.md", "memory/same.md", "memory/sub/edit.md"],
        )
        self.assertEqual(third.changed, ("memory/new.md", "memory/sub/edit.md"))
        self.assertEqual(
            [record.content for record in third.changed_records()],
            ["new\n", "after\n"],
        )
        self.assertEqual(third.deleted, ("memory/sub/gone.md",))
        self.assertNotEqual(third.watermark, first.watermark)
        self.assertNotIn("memory/sub/gone.md", repository_memory.parse_watermark(third.watermark))

        # The interface method returns the same records and the same watermark.
        records, coverage, watermark = ADAPTER.collect(self.context(watermark=first.watermark))
        self.assertEqual(tuple(records), third.records)
        self.assertEqual(watermark, third.watermark)
        self.assertEqual(coverage.status, "complete")

    def test_bad_watermark_makes_all_records_new(self):
        write(self.memory / "a.md", "a\n")
        for text in ("not json", "[]", '{"version": 99, "files": {}}', '{"version": 1, "files": {"a": 1}}'):
            with self.subTest(watermark=text):
                delta = ADAPTER.collect_delta(self.context(watermark=text))
                self.assertEqual(delta.changed, ("memory/a.md",))
                self.assertEqual(delta.deleted, ())
                self.assertEqual(repository_memory.parse_watermark(delta.watermark), {"memory/a.md": content_hash("a\n")})

    def test_unreadable_content_is_partial_not_deleted(self):
        write(self.memory / "good.md", "good\n")
        write(self.memory / "odd.md", "text\n")
        first = ADAPTER.collect_delta(self.context())
        (self.memory / "odd.md").write_bytes(b"\xff\xfe not valid text\n")
        (self.memory / "image.bin").write_bytes(b"\x00\x01\x02")
        (self.memory / "large.md").write_bytes(b"x" * (pathsafe.DEFAULT_LIMIT_BYTES + 1))

        delta = ADAPTER.collect_delta(self.context(watermark=first.watermark))

        self.assertEqual([record.locator for record in delta.records], ["memory/good.md"])
        self.assertEqual(delta.coverage.status, "partial")
        self.assertIn("not-utf-8", delta.coverage.reason)
        self.assertIn("too-large", delta.coverage.reason)
        self.assertEqual((delta.coverage.found, delta.coverage.read, delta.coverage.excluded), (4, 1, 1))
        self.assertEqual(delta.unread, ("memory/large.md", "memory/odd.md"))
        # The file that the adapter could not read is not a deleted file.
        self.assertEqual(delta.deleted, ())
        self.assertEqual(delta.watermark, first.watermark)

    def test_disabled_source(self):
        write(self.memory / "a.md", "a\n")
        config = default_config()
        config = dataclasses.replace(config, sources=dataclasses.replace(config.sources, repository_memory=False))
        records, coverage, watermark = ADAPTER.collect(self.context(watermark="earlier", config=config))
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "disabled")
        self.assertEqual(watermark, "earlier")

    def test_memory_path_is_a_file(self):
        write(self.memory, "a file, not a directory\n")
        records, coverage, _watermark = ADAPTER.collect(self.context())
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")


if __name__ == "__main__":
    unittest.main()
