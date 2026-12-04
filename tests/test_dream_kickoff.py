"""Exercise Git preflight on synthetic repositories. No provider or remote calls."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dream import cli
from dream.commands.kickoff import inventory, verify
from dream.errors import UsageError


class KickoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.write("memory/lesson.md", "One useful fact.\n")
        self.write("plans/archive/old/spec.md", "historical\n")
        self.write("docs/guide.md", "guide\n")
        self.write(".github/workflows/test.yml", "name: test\n")
        self.write("pyproject.toml", "[tool.ruff]\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def write(self, path, body):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def test_inventory_uses_committed_paths_and_read_only_local_refs(self):
        self.git("branch", "retained")
        self.write("memory/untracked.md", "Do not read this.\n")
        status = self.git("status", "--porcelain")
        result = inventory(self.root / "docs", None)
        self.assertTrue(result["dirty"])
        self.assertEqual(result["base_head"], self.base)
        self.assertEqual(result["distance"], {"behind": 0, "ahead": 0})
        self.assertEqual(result["paths"]["memory"], ["memory/lesson.md"])
        self.assertEqual(result["paths"]["archive"], ["plans/archive/old/spec.md"])
        self.assertEqual(result["paths"]["checks"], [".github/workflows/test.yml"])
        self.assertEqual(result["paths"]["format"], ["pyproject.toml"])
        branches = {row["ref"]: row for row in result["refs"]}
        self.assertTrue(branches["refs/heads/main"]["checked_out"])
        self.assertTrue(branches["refs/heads/retained"]["ancestor_of_cached_base"])
        self.assertFalse(branches["refs/heads/retained"]["checked_out"])
        self.assertEqual(status, self.git("status", "--porcelain"))

    def test_verify_passes_only_with_clean_divergence_free_topic_diff(self):
        self.assertFalse(verify(self.root, inventory(self.root, None))["passed"])
        self.git("switch", "-qc", "kickoff")
        self.assertFalse(verify(self.root, inventory(self.root, None))["passed"])
        self.write("docs/guide.md", "current guide\n")
        self.git("commit", "-qam", "Fix guide")
        result = verify(self.root, inventory(self.root, None))
        self.assertTrue(result["passed"])
        self.assertEqual(result["changed_paths"], ["docs/guide.md"])
        self.write("docs/guide.md", "dirty\n")
        self.assertFalse(verify(self.root, inventory(self.root, None))["passed"])

    def test_verify_refuses_behind_base_and_added_whitespace(self):
        self.git("switch", "-qc", "other")
        self.write("docs/new.md", "other\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Advance base")
        self.git("update-ref", "refs/remotes/origin/main", self.git("rev-parse", "HEAD"))
        self.git("switch", "-qc", "kickoff", "main")
        self.write("docs/guide.md", "new trailing space " + "\n")
        self.git("commit", "-qam", "Format regression")
        result = verify(self.root, inventory(self.root, None))
        self.assertFalse(result["passed"])
        self.assertTrue(any("cached base" in issue for issue in result["issues"]))
        self.assertTrue(any("diff --check" in issue for issue in result["issues"]))

    def test_ambiguous_or_invalid_base(self):
        self.git("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.git("branch", "master")
        self.assertIsNone(inventory(self.root, None)["base_ref"])
        self.assertEqual(inventory(self.root, "refs/heads/main")["base_head"], self.base)
        for ref in ("--all", "main~1", "does-not-exist"):
            with self.subTest(ref=ref), self.assertRaises(UsageError):
                inventory(self.root, ref)

    def test_cli_does_not_load_provider_configuration(self):
        output = io.StringIO()
        with patch("dream.cli.load_config", side_effect=AssertionError("provider configuration was read")):
            with contextlib.redirect_stdout(output):
                self.assertEqual(cli.main(["kickoff", "--repo", str(self.root), "--dry-run", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue())["head"], self.base)
