"""Exercise Git preflight on synthetic repositories. No provider or remote calls."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dream import cli
from dream.commands import kickoff
from dream.commands.kickoff import inventory, verify
from dream.errors import UsageError


class KickoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.seed = Path(holder.name) / "seed"
        cls.seed.mkdir()
        template = Path(holder.name) / "empty-template"
        template.mkdir()
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update({
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
        })

        def git(*args):
            return subprocess.run(
                ["git", *args], cwd=cls.seed, env=env, check=True, capture_output=True, text=True
            ).stdout.strip()

        git("init", "-q", "-b", "main", f"--template={template}")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "core.autocrlf", "false")
        for path, body in {
            "memory/lesson.md": "One useful fact.\n",
            "plans/archive/old/spec.md": "historical\n",
            "docs/guide.md": "guide\n",
            ".github/workflows/test.yml": "name: test\n",
            "pyproject.toml": "[tool.ruff]\n",
        }.items():
            file = cls.seed / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(body, encoding="utf-8", newline="\n")
        git("add", ".")
        git("commit", "-qm", "Base")
        cls.seed_base = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/main", cls.seed_base)
        git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        patcher = patch.dict(os.environ, {
            "DREAM_STATE_DIR": state.name, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.temp.name).resolve()
        shutil.copytree(self.seed, self.root, dirs_exist_ok=True)
        self.base = self.seed_base

    def write(self, path, body):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8", newline="\n")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def command(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(cli.main(["kickoff", "--repo", str(self.root), "--json", *args]), 0)
        return json.loads(output.getvalue())

    def marker(self):
        return self.command("--marker")

    def mark_branch(self, branch="kickoff"):
        marker = self.marker()
        self.git("switch", "-qc", branch)
        self.write("docs/guide.md", "audited guide\n")
        self.git("commit", "-qam", "Fix guide", "-m", marker["trailer"])
        return marker, self.git("rev-parse", "HEAD")

    def refresh_base(self):
        self.git("update-ref", "refs/remotes/origin/main", self.git("rev-parse", "main"))

    def test_pending_marker_matches_unchanged_base_even_from_cached_ref(self):
        self.assertTrue(inventory(self.root, None)["repeat"]["proceed"])
        marker, commit = self.mark_branch()
        self.assertIn(f"<!-- {marker['trailer']} -->", marker["pr_body"])
        self.assertIn(f"Dream kickoff run. Audited `{self.base[:12]}`.", marker["pr_body"])
        self.git("update-ref", "refs/remotes/origin/kickoff", commit)
        self.git("switch", "-q", "main")
        self.git("branch", "-D", "kickoff")
        repeat = inventory(self.root, None)["repeat"]
        self.assertFalse(repeat["proceed"])
        self.assertEqual((repeat["state"], repeat["marker_commit"]), ("pending", commit))
        override = self.command("--full-audit")["repeat"]
        self.assertTrue(override["proceed"])
        self.assertTrue(override["overridden"])

    def test_merged_marker_and_empty_commits_match_unchanged_tree(self):
        marker, branch_commit = self.mark_branch()
        for mode in ("merge", "squash"):
            with self.subTest(mode=mode):
                self.git("switch", "-q", "main")
                if mode == "merge":
                    self.git("merge", "--no-ff", "-qm", "Merge kickoff", "kickoff")
                    expected = branch_commit
                else:
                    self.git("merge", "--squash", "-q", "kickoff")
                    self.git("commit", "-qm", "Squash kickoff", "-m", marker["trailer"])
                    expected = self.git("rev-parse", "HEAD")
                self.git("commit", "--allow-empty", "-qm", "Empty commit")
                self.refresh_base()
                repeat = inventory(self.root, None)["repeat"]
                self.assertFalse(repeat["proceed"])
                self.assertEqual((repeat["state"], repeat["marker_commit"]), ("merged", expected))
                self.write("docs/guide.md", "new evidence\n")
                self.git("commit", "-qam", "Change base tree")
                self.refresh_base()
                self.assertTrue(inventory(self.root, None)["repeat"]["proceed"])
                self.git("reset", "--hard", self.base)
                self.refresh_base()

    def test_clean_record_blocks_only_the_audited_tree(self):
        self.assertFalse(self.command("--record-clean", "--dry-run")["recorded"])
        self.assertTrue(inventory(self.root, None)["repeat"]["proceed"])
        self.assertTrue(self.command("--record-clean")["recorded"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        repeat = inventory(self.root, None)["repeat"]
        self.assertFalse(repeat["proceed"])
        self.assertEqual(repeat["marker_commit"], self.base)
        self.assertIn("clean audit", repeat["reason"])
        self.write("docs/guide.md", "new evidence\n")
        self.git("commit", "-qam", "Change base tree")
        self.refresh_base()
        self.assertTrue(inventory(self.root, None)["repeat"]["proceed"])

    def test_older_marker_allows_a_new_audit(self):
        _, commit = self.mark_branch()
        with patch.object(kickoff, "KICKOFF_VERSION", kickoff.KICKOFF_VERSION + 1):
            repeat = inventory(self.root, None)["repeat"]
            self.assertTrue(repeat["proceed"])
            self.assertEqual(repeat["marker_commit"], commit)
            self.assertIn("older kickoff version", repeat["reason"])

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
        self.assertTrue(any("no matching Dream-Kickoff trailer" in issue
                            for issue in verify(self.root, inventory(self.root, None))["issues"]))
        self.git("commit", "--amend", "-qm", "Fix guide", "-m", self.marker()["trailer"])
        result = verify(self.root, inventory(self.root, None))
        self.assertTrue(result["passed"], result["issues"])
        self.assertEqual(result["changed_paths"], ["docs/guide.md"])
        self.write("docs/guide.md", "dirty\n")
        self.assertFalse(verify(self.root, inventory(self.root, None))["passed"])

    def test_scope_includes_reverted_code_and_executable_docs(self):
        marker, _ = self.mark_branch()
        self.write("src/main.py", "pass\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Code", "-m", marker["trailer"])
        self.git("rm", "-q", "src/main.py")
        self.git("update-index", "--chmod=+x", "docs/guide.md")
        self.git("commit", "-qm", "Revert and change mode", "-m", marker["trailer"])
        result = verify(self.root, inventory(self.root, None))
        self.assertFalse(result["passed"])
        for path in ("src/main.py", "docs/guide.md"):
            self.assertTrue(any("outside Dream scope" in issue and path in issue for issue in result["issues"]))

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
