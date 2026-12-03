"""Tests for the Git history adapter.

Run me when: I change src/dream/adapters/git_history.py.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import adapters, repo_identity
from dream.adapters import git_history
from dream.adapters.base import SourceContext
from dream.config import Config

AUTHOR_NAME = "Synthetic Author"
AUTHOR_EMAIL = "author@example.invalid"
COMMIT_OPTIONS = (
    "-c",
    f"user.name={AUTHOR_NAME}",
    "-c",
    f"user.email={AUTHOR_EMAIL}",
    "-c",
    "commit.gpgsign=false",
)


class GitAdapterTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        # Git must not use the configuration of the user, and must not find a
        # repository above the temporary directory.
        env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self.tmp),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The patch restores these variables when the test stops.
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            os.environ.pop(name, None)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")

    def git(self, *args):
        result = subprocess.run(
            ["git", *args],
            cwd=str(self.repo),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, f"git {args} failed: {result.stderr}")
        return result.stdout.strip()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def commit(self, subject):
        """Commit all changes of the work tree. Return the commit hash."""
        self.git("add", "-A")
        self.git(*COMMIT_OPTIONS, "commit", "-q", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def collect(self, watermark=None, adapter=None, config=None):
        context = SourceContext(
            repo=repo_identity.resolve(self.repo),
            config=Config() if config is None else config,
            home=self.home,
            watermark=watermark,
        )
        return (adapter or git_history.ADAPTER).collect(context)

    def test_changes_since_watermark(self):
        self.write("one.txt", "one\n")
        first = self.commit("add one")
        self.write("two.txt", "two\n")
        second = self.commit("add two")
        self.write("one.txt", "one, changed\n")
        self.write("docs/three.txt", "three\n")
        third = self.commit("change one and add three")

        records, coverage, watermark = self.collect(watermark=first)

        self.assertEqual([record.locator for record in records], [second, third])
        self.assertEqual(watermark, third)
        self.assertEqual((coverage.status, coverage.found, coverage.read), ("complete", 2, 2))
        self.assertEqual(coverage.source, "git_history")
        for record in records:
            self.assertEqual(record.source, "git_history")
            self.assertEqual(record.trust, "implementation")
            self.assertEqual(record.clone_id, repo_identity.resolve(self.repo).clone_id)
            self.assertRegex(record.timestamp, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertNotIn(AUTHOR_NAME, record.content)
            self.assertNotIn(AUTHOR_EMAIL, record.content)
        last = json.loads(records[1].content)
        self.assertEqual(last["commit"], third)
        self.assertEqual(last["subject"], "change one and add three")
        self.assertEqual(last["date"], records[1].timestamp)
        self.assertEqual(last["added"], ["docs/three.txt"])
        self.assertEqual(last["changed"], ["one.txt"])
        self.assertEqual(last["renamed"], [])
        self.assertEqual(last["deleted"], [])

        # A second dream with the new watermark finds no new commit.
        records, coverage, again = self.collect(watermark=watermark)
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.found, coverage.read), ("complete", 0, 0))
        self.assertEqual(again, third)

    def test_rename_and_delete_reported(self):
        self.write("keep.txt", "keep\n")
        self.write("old_name.txt", "line 1\nline 2\nline 3\nline 4\n")
        self.write("remove.txt", "remove\n")
        self.write("comes_back.txt", "first life\n")
        first = self.commit("start")
        (self.repo / "old_name.txt").rename(self.repo / "new_name.txt")
        (self.repo / "remove.txt").unlink()
        (self.repo / "comes_back.txt").unlink()
        second = self.commit("rename and delete")
        self.write("comes_back.txt", "second life\n")
        self.commit("add a file again")

        records, coverage, _ = self.collect(watermark=first)

        self.assertEqual(coverage.status, "complete")
        change = json.loads(records[0].content)
        self.assertEqual(change["commit"], second)
        self.assertEqual(change["renamed"], [{"from": "old_name.txt", "to": "new_name.txt"}])
        self.assertEqual(change["deleted"], ["comes_back.txt", "remove.txt"])
        self.assertEqual(change["added"], [])
        self.assertEqual(git_history.deleted_and_renamed(records), ["old_name.txt", "remove.txt"])
        self.assertEqual(git_history.deleted_and_renamed(records[:1]), ["comes_back.txt", "old_name.txt", "remove.txt"])
        self.assertEqual(git_history.deleted_and_renamed([]), [])

    def test_repository_with_no_commit(self):
        records, coverage, watermark = self.collect()

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.found, 0)
        self.assertEqual(coverage.read, 0)
        self.assertIsNone(watermark)

    def test_commit_limit(self):
        hashes = []
        for number in range(5):
            self.write(f"file{number}.txt", f"{number}\n")
            hashes.append(self.commit(f"commit {number}"))

        records, coverage, watermark = self.collect(adapter=git_history.GitHistoryAdapter(commit_limit=3))

        self.assertEqual([record.locator for record in records], hashes[2:])
        self.assertEqual(watermark, hashes[4])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (5, 3, 2))

        # The limit comes from the configuration when the adapter has no limit of its own.
        config = SimpleNamespace(sources=Config().sources, limits=SimpleNamespace(max_git_commits=2))
        records, coverage, _ = self.collect(config=config)
        self.assertEqual([record.locator for record in records], hashes[3:])
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (5, 2, 3))

        # The default limit is larger than this history.
        records, coverage, _ = self.collect()
        self.assertEqual([record.locator for record in records], hashes)
        self.assertEqual((coverage.status, coverage.excluded), ("complete", 0))

        # More commits after the watermark than the limit: the newest commits, and a partial report.
        records, coverage, _ = self.collect(watermark=hashes[0], adapter=git_history.GitHistoryAdapter(commit_limit=3))
        self.assertEqual([record.locator for record in records], hashes[2:])
        self.assertEqual((coverage.status, coverage.found, coverage.read), ("partial", 4, 3))
        self.assertTrue(coverage.reason)

    def test_watermark_that_does_not_exist(self):
        hashes = []
        for number in range(3):
            self.write(f"file{number}.txt", f"{number}\n")
            hashes.append(self.commit(f"commit {number}"))
        missing = "0123456789abcdef" * 2 + "01234567"

        records, coverage, watermark = self.collect(watermark=missing, adapter=git_history.GitHistoryAdapter(commit_limit=2))

        self.assertEqual(coverage.status, "partial")
        self.assertIn("does not exist", coverage.reason)
        self.assertEqual([record.locator for record in records], hashes[1:])
        self.assertEqual(watermark, hashes[2])

    def test_watermark_not_in_history_of_head(self):
        self.write("base.txt", "base\n")
        self.commit("base")
        self.write("old.txt", "old\n")
        old = self.commit("old tip")
        # Rewrite the history: the old tip stays as an object, but HEAD does not contain it.
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.write("new.txt", "new\n")
        new = self.commit("new tip")

        records, coverage, watermark = self.collect(watermark=old)

        self.assertEqual(coverage.status, "partial")
        self.assertIn("rewritten", coverage.reason)
        self.assertEqual(len(records), 2)
        self.assertEqual(watermark, new)

    def test_watermark_that_is_not_a_hash_is_not_a_git_argument(self):
        self.write("one.txt", "one\n")
        head = self.commit("one")

        records, coverage, watermark = self.collect(watermark="--output=leak.txt")

        self.assertEqual(coverage.status, "partial")
        self.assertEqual([record.locator for record in records], [head])
        self.assertEqual(watermark, head)
        self.assertFalse((self.repo / "leak.txt").exists())

    def test_special_characters_do_not_make_a_false_commit(self):
        self.write("one.txt", "one\n")
        first = self.commit("one")
        fake = "\x1e" + "a" * 40 + "\x1f0\x1ffalse commit"
        self.write("two.txt", "two\n")
        second = self.commit("subject" + fake)

        records, _, _ = self.collect(watermark=first)

        self.assertEqual([record.locator for record in records], [second])
        self.assertEqual(json.loads(records[0].content)["added"], ["two.txt"])

    def test_source_disabled(self):
        self.write("one.txt", "one\n")
        self.commit("one")
        config = SimpleNamespace(sources=SimpleNamespace(git=False))

        records, coverage, watermark = self.collect(watermark="kept", config=config)

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "disabled")
        self.assertEqual(watermark, "kept")

    def test_git_not_available(self):
        self.write("one.txt", "one\n")
        self.commit("one")
        context = SourceContext(repo=repo_identity.resolve(self.repo), config=Config(), home=self.home, watermark="kept")

        with mock.patch.object(git_history.subprocess, "run", side_effect=FileNotFoundError(2, "No such file")):
            records, coverage, watermark = git_history.ADAPTER.collect(context)

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertTrue(coverage.reason)
        self.assertEqual(watermark, "kept")

    def test_loader_finds_the_adapter(self):
        found, missing = adapters.load_adapters()

        self.assertIs(found["git_history"], git_history.ADAPTER)
        self.assertNotIn("git_history", missing)
        self.assertEqual(git_history.ADAPTER.name, "git_history")


if __name__ == "__main__":
    unittest.main()
