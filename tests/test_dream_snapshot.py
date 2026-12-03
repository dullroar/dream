"""Tests for the snapshot of all sources and the delta since the last dream.

Run me when: I change src/dream/snapshot.py.
"""
import dataclasses
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import adapters, repo_identity, snapshot
from dream.config import Config, Sources
from dream.state import StateStore

COMMIT_OPTIONS = (
    "-c",
    "user.name=Synthetic Author",
    "-c",
    "user.email=author@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def versions_with_prompts(prompts):
    def versions():
        result = snapshot.default_versions()
        result["prompts"] = prompts
        return result

    return versions


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self.tmp),
            "DREAM_CONFIG_DIR": str(self.tmp / "config"),
            "DREAM_STATE_DIR": str(self.tmp / "state"),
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
        self.write("README.md", "# Synthetic project\n")
        self.write("memory/one.md", "---\ngist: one\n---\nFact one.\n")
        self.write("memory/deep/two.md", "---\ngist: two\n---\nFact two.\n")
        self.commit("first commit")
        self.store = StateStore(self.tmp / "state")
        self.addCleanup(self.store.close)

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
        self.git("add", "-A")
        self.git(*COMMIT_OPTIONS, "commit", "-q", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def take(self, config=None, **kwargs):
        identity = repo_identity.resolve(self.repo)
        return snapshot.take(identity, config or Config(), self.store, self.home, **kwargs)

    def complete_dream(self, **kwargs):
        """Take a snapshot and save its watermarks, as a dream that completes does."""
        result = self.take(**kwargs)
        snapshot.save_watermarks(self.store, result)
        return result

    def test_same_input_same_snapshot_hash(self):
        first = self.take()
        second = self.take()
        self.assertRegex(first.snapshot_hash, r"^[0-9a-f]{64}$")
        self.assertEqual(first.snapshot_hash, second.snapshot_hash)
        self.assertEqual(first.to_dict(), second.to_dict())
        # The hash is over a canonical form: sorted keys and no whitespace.
        text = snapshot.canonical_json({"b": [1, 2], "a": {"d": 1, "c": 2}})
        self.assertEqual(text, '{"a":{"c":2,"d":1},"b":[1,2]}')
        # A different input gives a different hash.
        self.write("memory/one.md", "---\ngist: one\n---\nFact one, changed.\n")
        self.assertNotEqual(first.snapshot_hash, self.take().snapshot_hash)

    def test_snapshot_content(self):
        result = self.take()
        self.assertEqual(result.head, self.git("rev-parse", "HEAD"))
        self.assertEqual(result.clone_id, repo_identity.resolve(self.repo).clone_id)
        self.assertEqual(sorted(result.files["repository_memory"]), ["memory/deep/two.md", "memory/one.md"])
        self.assertIn("README.md", result.files["documents"])
        self.assertEqual(len(result.coverage), len(adapters.ADAPTER_MODULES))
        self.assertEqual(result.watermarks["git_history"], result.head)
        for name in ("record_schema", "prompts", "output_schemas", "config"):
            self.assertIn(name, result.versions)
        # The first snapshot has all records in the delta.
        self.assertTrue(result.has_relevant_change)
        self.assertEqual(result.delta.records, result.records)
        # The function does not write the watermarks.
        self.assertEqual(self.store.list_watermarks(result.clone_id), {})
        # The data of the snapshot has no record content.
        self.assertNotIn("Fact one", json.dumps(result.to_dict()))

    def test_changed_file_in_delta_only(self):
        self.complete_dream()
        self.write("memory/one.md", "---\ngist: one\n---\nFact one, changed.\n")
        result = self.take()
        self.assertTrue(result.has_relevant_change)
        self.assertEqual(result.changed_versions, ())
        self.assertEqual([record.locator for record in result.delta.records], ["memory/one.md"])
        self.assertIn("changed", result.delta.records[0].content)
        self.assertEqual(result.delta.deleted, ())
        # The other records are in the snapshot, but not in the delta.
        locators = {record.locator for record in result.records}
        self.assertIn("memory/deep/two.md", locators)
        self.assertIn("README.md", locators)

    def test_deleted_path_in_delta(self):
        self.complete_dream()
        (self.repo / "memory" / "deep" / "two.md").unlink()
        result = self.take()
        self.assertTrue(result.has_relevant_change)
        self.assertEqual(result.delta.records, ())
        self.assertEqual(result.delta.deleted, ("memory/deep/two.md",))

    def test_new_commit_in_delta(self):
        self.complete_dream()
        self.write("src/code.txt", "code\n")
        head = self.commit("second commit")
        result = self.take()
        self.assertEqual(result.head, head)
        self.assertEqual([record.locator for record in result.delta.records], [head])

    def test_prompt_version_change_invalidates(self):
        self.complete_dream(versions=versions_with_prompts("1"))
        same = self.take(versions=versions_with_prompts("1"))
        self.assertFalse(same.has_relevant_change)

        result = self.take(versions=versions_with_prompts("2"))
        self.assertTrue(result.has_relevant_change)
        self.assertEqual(result.changed_versions, ("prompts",))
        # All records are in scope, also the commit that the last dream read.
        self.assertEqual(result.delta.records, result.records)
        sources = {record.source for record in result.delta.records}
        self.assertEqual(sources, {"repository_memory", "git_history", "documents"})
        self.assertNotEqual(result.snapshot_hash, same.snapshot_hash)

    def test_schema_and_config_change_invalidate(self):
        self.complete_dream()

        def other_schema():
            result = snapshot.default_versions()
            result["output_schemas"] = "9"
            return result

        result = self.take(versions=other_schema)
        self.assertEqual(result.changed_versions, ("output_schemas",))
        self.assertEqual(result.delta.records, result.records)

        config = Config(sources=dataclasses.replace(Sources(), skills=False))
        result = self.take(config=config)
        self.assertEqual(result.changed_versions, ("config",))
        self.assertTrue(result.has_relevant_change)

        # A value that is not policy-relevant does not change the version.
        config = Config(budget=dataclasses.replace(Config().budget, max_cost_usd=1.0))
        self.assertFalse(self.take(config=config).has_relevant_change)

    def test_no_change_detected(self):
        first = self.complete_dream()
        self.assertTrue(first.has_relevant_change)
        result = self.take()
        self.assertFalse(result.has_relevant_change)
        self.assertTrue(result.delta.is_empty)
        self.assertEqual(result.changed_versions, ())
        # The snapshot still has the current records of the repository.
        self.assertIn("memory/one.md", {record.locator for record in result.records})
        # A second dream with no change keeps the result stable.
        snapshot.save_watermarks(self.store, result)
        self.assertFalse(self.take().has_relevant_change)

    def test_missing_adapter_reported(self):
        found, missing = adapters.load_adapters()
        self.assertEqual(missing, [])
        found = dict(found)
        del found["codex"]
        with mock.patch.object(adapters, "load_adapters", return_value=(found, ["codex"])):
            result = self.take()
        by_source = {report.source: report for report in result.coverage}
        self.assertEqual(by_source["codex"].status, "unavailable")
        self.assertEqual(by_source["codex"].reason, "adapter not implemented")
        self.assertEqual(len(result.coverage), len(adapters.ADAPTER_MODULES))
        # The other adapters ran.
        self.assertEqual(by_source["repository_memory"].status, "complete")

    def test_disabled_source_does_not_run(self):
        config = Config(sources=dataclasses.replace(Sources(), repository_memory=False, git=False))
        result = self.take(config=config)
        by_source = {report.source: report for report in result.coverage}
        self.assertEqual(by_source["repository_memory"].status, "disabled")
        self.assertEqual(by_source["git_history"].status, "disabled")
        self.assertEqual({record.source for record in result.records}, {"documents"})

    def test_earlier_decisions_come_from_the_given_store(self):
        clone_id = repo_identity.resolve(self.repo).clone_id
        self.complete_dream()
        self.store.add_decision(clone_id, "fingerprint-1", "rejected")
        result = self.take()
        self.assertEqual([record.source for record in result.delta.records], ["earlier_dreams"])
        self.assertIn("rejected", result.delta.records[0].content)


if __name__ == "__main__":
    unittest.main()
