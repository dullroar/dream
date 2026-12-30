"""Tests for the source adapter of the instructions, skills and documents.

All files are synthetic. Each test uses a temporary directory.
"""
from __future__ import annotations

import dataclasses
import os
import tempfile
import unittest
from pathlib import Path

from dream import pathsafe
from dream.adapters import documents, load_adapters
from dream.adapters.base import SourceAdapter, SourceContext
from dream.adapters.repository_memory import parse_watermark
from dream.config import default_config
from dream.records import content_hash
from dream.repo_identity import RepoIdentity

ADAPTER = documents.ADAPTER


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


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


class DocumentsAdapterTests(unittest.TestCase):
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

    def locators(self, **arguments):
        records, _coverage, _watermark = ADAPTER.collect(self.context(**arguments))
        return [record.locator for record in records]

    def test_adapter_is_loaded_by_module_name(self):
        found, _missing = load_adapters()
        self.assertIs(found["documents"], ADAPTER)
        self.assertIsInstance(ADAPTER, SourceAdapter)
        self.assertEqual(ADAPTER.name, "documents")

    def test_reject_plain_path_before_a_scan_can_start_at_the_filesystem_root(self):
        with self.assertRaisesRegex(TypeError, "RepoIdentity"):
            SourceContext(repo=self.root, config=default_config(), home=self.home)

    def test_root_guides_require_specific_opt_in(self):
        for name in ("HANDOFF.md", "ROADMAP.md", "ROUTING.md", "DISCOVERY.md"):
            write(self.root / name, "Example.\n")
        self.assertEqual(self.locators(), [])
        cfg = default_config()
        scope = dataclasses.replace(cfg.apply, allowed_paths=("HANDOFF.md",))
        self.assertEqual(self.locators(config=dataclasses.replace(cfg, apply=scope)), ["HANDOFF.md"])

    def test_instruction_files_found(self):
        expected = {
            "AGENTS.md": "# Root contract\n",
            "CLAUDE.md": "@AGENTS.md\n",
            "src/pkg/AGENTS.md": "# Nested contract\n",
            "src/pkg/deep/CLAUDE.md": "# Nested notes\n",
            ".claude/rules/style.md": "Use short sentences.\n",
            ".claude/rules/area/tests.md": "Use unittest.\n",
            ".github/copilot-instructions.md": "Follow AGENTS.md.\n",
            ".github/instructions/python.instructions.md": "Use pathlib.\n",
            ".github/instructions/sub/docs.instructions.md": "Use simple words.\n",
            ".claude/skills/alpha/SKILL.md": "---\nname: alpha\n---\n",
            ".agents/skills/beta/SKILL.md": "---\nname: beta\n---\n",
            ".github/skills/gamma/nested/SKILL.md": "---\nname: gamma\n---\n",
        }
        for relative, text in expected.items():
            write(self.root / relative, text)
        # The adapter does not read these files.
        write(self.root / "src" / "pkg" / "module.py", "print('source code')\n")
        write(self.root / ".claude" / "skills" / "alpha" / "helper.py", "print('helper')\n")
        write(self.root / ".claude" / "settings.json", "{}\n")
        write(self.root / ".github" / "workflows" / "ci.yml", "name: ci\n")
        write(self.root / "other" / "skills" / "delta" / "SKILL.md", "not a skill directory\n")
        write(self.root / "notes.md", "not a document\n")

        records, coverage, watermark = ADAPTER.collect(self.context())

        self.assertEqual({record.locator: record.content for record in records}, expected)
        self.assertEqual(
            [record.locator for record in records],
            sorted(expected, key=lambda path: path.split("/")),
        )
        for record in records:
            self.assertEqual(record.source, "documents")
            self.assertEqual(record.clone_id, "c" * 16)
            self.assertEqual(record.content_hash, content_hash(record.content))
        self.assertEqual(coverage.source, "documents")
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (12, 12, 0))
        self.assertEqual(
            parse_watermark(watermark),
            {record.locator: record.content_hash for record in records},
        )

    def test_trust_classes(self):
        instructions = [
            "AGENTS.md",
            "docs/AGENTS.md",
            "tools/CLAUDE.md",
            ".claude/rules/style.md",
            ".github/copilot-instructions.md",
            ".github/instructions/python.instructions.md",
            ".claude/skills/alpha/SKILL.md",
            ".agents/skills/beta/SKILL.md",
            ".github/skills/gamma/SKILL.md",
        ]
        approved = [
            "README.md",
            "README",
            "tools/README.rst",
            "docs/design.md",
            "docs/guides/deep/install.markdown",
            "specs/api.md",
            "plans/first/plan.md",
            "adr/0001-choice.md",
        ]
        for relative in instructions + approved:
            write(self.root / relative, f"text of {relative}\n")
        write(self.root / "docs" / "diagram.svg", "<svg/>\n")
        write(self.root / "docs" / "example.py", "print('example')\n")
        write(self.root / "src" / "docs" / "nested.md", "not below a document directory of the root\n")
        # The memory directory belongs to the adapter repository_memory.
        write(self.root / "memory" / "fact.md", "a memory\n")
        write(self.root / "memory" / "AGENTS.md", "# Memory index\n")
        write(self.root / "memory" / "area" / "README.md", "a nested memory file\n")

        records, coverage, _watermark = ADAPTER.collect(self.context())

        trust = {record.locator: record.trust for record in records}
        self.assertEqual(
            trust,
            {
                **{relative: "instructions" for relative in instructions},
                **{relative: "approved_spec" for relative in approved},
            },
        )
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.read, len(instructions) + len(approved))

    def test_configured_memory_directory_not_read(self):
        write(self.root / "docs" / "memory" / "fact.md", "a memory\n")
        write(self.root / "docs" / "memory" / "AGENTS.md", "# Memory index\n")
        write(self.root / "docs" / "guide.md", "a guide\n")
        write(self.root / "memory" / "README.md", "not the memory directory now\n")
        config = default_config()
        config = dataclasses.replace(
            config, repository=dataclasses.replace(config.repository, memory_directory="docs/memory")
        )
        self.assertEqual(self.locators(config=config), ["docs/guide.md", "memory/README.md"])

    def test_skipped_directories(self):
        write(self.root / "AGENTS.md", "# Root contract\n")
        write(self.root / "docs" / "guide.md", "a guide\n")
        for name in sorted(pathsafe.SKIPPED_DIRS):
            self.assertTrue(pathsafe.is_skipped_dir(name))
            write(self.root / name / "AGENTS.md", "in a skipped directory\n")
            write(self.root / name / "README.md", "in a skipped directory\n")
            write(self.root / "docs" / name / "inner.md", "in a skipped directory\n")
            write(self.root / "src" / name / "pkg" / "CLAUDE.md", "in a skipped directory\n")
        write(self.root / ".claude" / "skills" / "Node_Modules" / "x" / "SKILL.md", "in a skipped directory\n")

        records, coverage, watermark = ADAPTER.collect(self.context())

        self.assertEqual([record.locator for record in records], ["AGENTS.md", "docs/guide.md"])
        for record in records:
            self.assertNotIn("skipped directory", record.content)
        self.assertEqual(sorted(parse_watermark(watermark)), ["AGENTS.md", "docs/guide.md"])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read), (2, 2))

    def test_restricted_file_excluded(self):
        marker = "content of a restricted file"
        restricted = [
            ".claude/rules/.env",
            ".claude/rules/credentials.json",
            ".github/instructions/auth.json",
            "README.key",
            "tools/readme.pem",
        ]
        for relative in restricted:
            self.assertTrue(documents.redact.is_restricted_path(relative))
            write(self.root / relative, marker + "\n")
        write(self.root / ".claude" / "rules" / "style.md", "Use short sentences.\n")
        write(self.root / ".claude" / "rules" / ".env.example", "NAME=<value>\n")
        write(self.root / "README.md", "# Project\n")

        records, coverage, watermark = ADAPTER.collect(self.context())

        self.assertEqual(
            [record.locator for record in records],
            [".claude/rules/.env.example", ".claude/rules/style.md", "README.md"],
        )
        for record in records:
            self.assertNotIn(marker, record.content)
        for relative in restricted:
            self.assertNotIn(relative, parse_watermark(watermark))
        # A restricted file is left out on purpose. The coverage is complete.
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (8, 3, 5))

    @needs_symlink
    def test_symlinks_not_followed_outside(self):
        marker = "content outside the repository"
        write(self.outside / "private.md", marker + "\n")
        write(self.outside / "folder" / "inner.md", marker + "\n")
        write(self.outside / "id_rsa", marker + "\n")
        write(self.root / "docs" / "real.md", "real\n")
        os.symlink(self.outside / "private.md", self.root / "docs" / "link.md")
        os.symlink(self.outside / "folder", self.root / "docs" / "linked", target_is_directory=True)
        os.symlink(self.outside / "folder", self.root / "specs", target_is_directory=True)
        os.symlink(self.outside / "id_rsa", self.root / "AGENTS.md")
        os.symlink(self.root / "docs" / "real.md", self.root / "CLAUDE.md")

        records, coverage, _watermark = ADAPTER.collect(self.context())

        self.assertEqual([record.locator for record in records], ["CLAUDE.md", "docs/real.md"])
        for record in records:
            self.assertNotIn(marker, record.content)
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (4, 2, 2))

    def test_watermark_marks_changes(self):
        write(self.root / "AGENTS.md", "same\n")
        write(self.root / "docs" / "edit.md", "before\n")
        write(self.root / "docs" / "gone.md", "gone\n")

        first = ADAPTER.collect_delta(self.context())
        self.assertEqual(first.changed, ("AGENTS.md", "docs/edit.md", "docs/gone.md"))
        self.assertEqual(first.deleted, ())

        second = ADAPTER.collect_delta(self.context(watermark=first.watermark))
        self.assertEqual(len(second.records), 3)
        self.assertEqual(second.changed, ())
        self.assertEqual(second.deleted, ())
        self.assertEqual(second.watermark, first.watermark)

        write(self.root / "docs" / "edit.md", "after\n")
        write(self.root / "README.md", "new\n")
        (self.root / "docs" / "gone.md").unlink()

        third = ADAPTER.collect_delta(self.context(watermark=first.watermark))
        self.assertEqual(third.changed, ("README.md", "docs/edit.md"))
        self.assertEqual([record.content for record in third.changed_records()], ["new\n", "after\n"])
        self.assertEqual(third.deleted, ("docs/gone.md",))
        self.assertNotIn("docs/gone.md", parse_watermark(third.watermark))

        records, _coverage, watermark = ADAPTER.collect(self.context(watermark=first.watermark))
        self.assertEqual(tuple(records), third.records)
        self.assertEqual(watermark, third.watermark)

    def test_unreadable_content_is_partial_not_deleted(self):
        write(self.root / "README.md", "good\n")
        write(self.root / "docs" / "odd.md", "text\n")
        first = ADAPTER.collect_delta(self.context())
        (self.root / "docs" / "odd.md").write_bytes(b"\xff\xfe not valid text\n")
        (self.root / "docs" / "image.md").write_bytes(b"\x00\x01\x02")
        (self.root / "docs" / "large.md").write_bytes(b"x" * (pathsafe.DEFAULT_LIMIT_BYTES + 1))

        delta = ADAPTER.collect_delta(self.context(watermark=first.watermark))

        self.assertEqual([record.locator for record in delta.records], ["README.md"])
        self.assertEqual(delta.coverage.status, "partial")
        self.assertIn("not-utf-8", delta.coverage.reason)
        self.assertIn("too-large", delta.coverage.reason)
        self.assertEqual((delta.coverage.found, delta.coverage.read, delta.coverage.excluded), (4, 1, 1))
        self.assertEqual(delta.unread, ("docs/large.md", "docs/odd.md"))
        self.assertEqual(delta.deleted, ())
        self.assertEqual(delta.watermark, first.watermark)

    def test_configuration_turns_kinds_off(self):
        write(self.root / "AGENTS.md", "contract\n")
        write(self.root / ".claude" / "rules" / "style.md", "rule\n")
        write(self.root / ".claude" / "skills" / "alpha" / "SKILL.md", "skill\n")
        write(self.root / "README.md", "document\n")
        first = ADAPTER.collect_delta(self.context())
        self.assertEqual(len(first.records), 4)

        config = default_config()
        no_instructions = dataclasses.replace(config, sources=dataclasses.replace(config.sources, instructions=False))
        delta = ADAPTER.collect_delta(self.context(watermark=first.watermark, config=no_instructions))
        self.assertEqual(
            [record.locator for record in delta.records],
            [".claude/skills/alpha/SKILL.md", "README.md"],
        )
        self.assertEqual(delta.coverage.status, "complete")
        self.assertIn("instructions", delta.coverage.reason)
        # A file that the configuration turns off is not a deleted file.
        self.assertEqual(delta.deleted, ())
        self.assertEqual(delta.watermark, first.watermark)

        no_skills = dataclasses.replace(config, sources=dataclasses.replace(config.sources, skills=False))
        self.assertEqual(
            self.locators(config=no_skills),
            [".claude/rules/style.md", "AGENTS.md", "README.md"],
        )

    def test_empty_repository(self):
        write(self.root / "src" / "module.py", "print('source code')\n")
        records, coverage, watermark = ADAPTER.collect(self.context())
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.found, 0)
        self.assertEqual(parse_watermark(watermark), {})


if __name__ == "__main__":
    unittest.main()
