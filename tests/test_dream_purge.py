"""Tests for the purge of old local artifacts.

Run me when: I change src/dream/retention.py or src/dream/commands/purge.py.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import cli, engine, locks, retention, state
from dream.commands import purge as purge_command
from dream.config import Config, Retention
from dream.errors import EXIT_LOCKED, EXIT_OK, UsageError


class PurgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state_dir = self.tmp / "state"
        patch = mock.patch.dict(
            os.environ,
            {"DREAM_STATE_DIR": str(self.state_dir), "DREAM_CONFIG_DIR": str(self.tmp / "config")},
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.store = state.StateStore()
        self.addCleanup(self.store.close)
        # The runs are made now. A purge that runs "40 days later" sees them as 40 days old.
        self.later = datetime.now(timezone.utc) + timedelta(days=40)

    def new_run(self, clone_id="clone-a", final=engine.FAILED):
        """Make a run with artifacts. `final=None` leaves the run unfinished."""
        run = engine.Run.create(
            self.store,
            clone_id=clone_id,
            mode="now",
            provider="fake",
            snapshot={"records": 2},
            chunks=[{"id": "c1"}],
        )
        if final is not None:
            run.transition(final)
        return run

    def call(self, argv, clone_id="clone-a"):
        """Run `execute` of the command with the arguments. Return (exit code, stdout)."""
        args = cli.parse_args(["purge", *argv])
        out = io.StringIO()
        identity = SimpleNamespace(clone_id=clone_id)
        with mock.patch.object(purge_command.repo_identity, "resolve", return_value=identity):
            with contextlib.redirect_stdout(out):
                code = purge_command.execute(args, Config())
        return code, out.getvalue()

    # ----- required tests

    def test_old_artifacts_removed(self):
        old = self.new_run(final=engine.FAILED)
        cancelled = self.new_run(final=engine.CANCELLED)
        self.assertTrue(old.directory.is_dir())

        # The runs are newer than the limit: nothing is deleted.
        report = retention.purge(self.store, 30, "clone-a")
        self.assertEqual(report.items, [])
        self.assertTrue(old.directory.is_dir())

        report = retention.purge(self.store, 30, "clone-a", now=self.later)
        self.assertEqual({item.run_id for item in report.items}, {old.run_id, cancelled.run_id})
        self.assertFalse(old.directory.exists())
        self.assertFalse(cancelled.directory.exists())
        self.assertEqual(report.problems, [])
        self.assertGreater(report.total_bytes, 0)
        self.assertFalse(report.dry_run)
        # The run row stays, so that the history of the runs is complete.
        self.assertEqual(self.store.get_run(old.run_id)["state"], engine.FAILED)
        # A second purge finds nothing.
        self.assertEqual(retention.purge(self.store, 30, "clone-a", now=self.later).items, [])

    def test_unfinished_run_kept(self):
        finished = self.new_run(final=engine.FAILED)
        prepared = self.new_run(final=None)
        running = self.new_run(final=engine.RUNNING)
        for item in (prepared, running):
            self.assertNotIn(item.state, engine.FINAL_RUN_STATES)

        report = retention.purge(self.store, 0, None, now=self.later)

        self.assertEqual([item.run_id for item in report.items], [finished.run_id])
        self.assertFalse(finished.directory.exists())
        for item in (prepared, running):
            self.assertTrue(item.directory.is_dir())
            self.assertEqual(item.read_artifact(engine.SNAPSHOT), {"records": 2})
            self.assertEqual(item.next_step().action, engine.ACTION_BUILD_REQUESTS)

    def test_decisions_kept(self):
        run = self.new_run(final=engine.FAILED)
        self.store.add_decision("clone-a", "f" * 16, "approved", run_id=run.run_id)
        self.store.add_decision("clone-a", "e" * 16, "rejected", run_id=run.run_id)
        self.store.set_cost(run.run_id, "extract", currency="USD", estimated=0.25, actual=0.2)
        self.store.set_watermark("clone-a", "git_history", "a" * 40, run_id=run.run_id)

        report = retention.purge(self.store, 30, "clone-a", now=self.later)

        self.assertEqual([item.run_id for item in report.items], [run.run_id])
        self.assertFalse(run.directory.exists())
        decisions = self.store.list_decisions("clone-a")
        self.assertEqual([row["decision"] for row in decisions], ["approved", "rejected"])
        self.assertEqual(self.store.get_decision("clone-a", "f" * 16)["run_id"], run.run_id)
        costs = self.store.list_costs(run.run_id)
        self.assertEqual(len(costs), 1)
        self.assertEqual((costs[0]["estimated"], costs[0]["actual"]), (0.25, 0.2))
        self.assertEqual(self.store.get_watermark("clone-a", "git_history"), "a" * 40)
        self.assertIsNotNone(self.store.get_run(run.run_id))

    def test_dry_run_lists_only(self):
        old = self.new_run(final=engine.FAILED)
        unfinished = self.new_run(final=None)
        before = sorted(path.name for path in old.directory.iterdir())

        report = retention.purge(self.store, 30, "clone-a", dry_run=True, now=self.later)

        self.assertTrue(report.dry_run)
        self.assertEqual([item.run_id for item in report.items], [old.run_id])
        self.assertEqual(report.items[0].path, old.directory)
        self.assertEqual(sorted(path.name for path in old.directory.iterdir()), before)
        self.assertTrue(unfinished.directory.is_dir())
        text = "\n".join(report.lines())
        self.assertIn(str(old.directory), text)
        self.assertIn("would delete", text)
        self.assertNotIn(unfinished.run_id, text)
        self.assertIn("Nothing was deleted", text)
        data = report.to_json()
        self.assertEqual([item["run_id"] for item in data["would_delete"]], [old.run_id])
        self.assertEqual(data["deleted"], [])
        # A purge without the dry run then deletes the same directory.
        retention.purge(self.store, 30, "clone-a", now=self.later)
        self.assertFalse(old.directory.exists())

    # ----- more tests

    def test_other_clone_kept(self):
        mine = self.new_run(clone_id="clone-a")
        other = self.new_run(clone_id="clone-b")
        report = retention.purge(self.store, 30, "clone-a", now=self.later)
        self.assertEqual([item.run_id for item in report.items], [mine.run_id])
        self.assertTrue(other.directory.is_dir())
        # No clone selects the runs of all clones.
        report = retention.purge(self.store, 30, None, now=self.later)
        self.assertEqual([item.run_id for item in report.items], [other.run_id])
        self.assertFalse(other.directory.exists())

    def test_default_limit_is_the_configuration(self):
        run = self.new_run()
        short = Config(retention=Retention(artifact_days=60))
        report = retention.purge(self.store, None, "clone-a", now=self.later, config=short)
        self.assertEqual(report.older_than_days, 60)
        self.assertTrue(run.directory.is_dir())
        # With no configuration file, the limit is the default of 30 days.
        report = retention.purge(self.store, None, "clone-a", now=self.later)
        self.assertEqual(report.older_than_days, Config().retention.artifact_days)
        self.assertFalse(run.directory.exists())

    def test_bad_limit_is_refused(self):
        run = self.new_run()
        for value in (-1, 1.5, "3", True):
            with self.subTest(value=value):
                with self.assertRaises(UsageError):
                    retention.purge(self.store, value, "clone-a", now=self.later)
        self.assertTrue(run.directory.is_dir())

    def test_run_waiting_for_review_kept(self):
        run = self.new_run(final=None)
        self.store.set_run_state(run.run_id, engine.READY_FOR_REVIEW)
        report = retention.purge(self.store, 0, None, now=self.later)
        self.assertEqual(report.items, [])
        self.assertTrue(run.directory.is_dir())

    def test_locked_repository_is_not_purged(self):
        run = self.new_run()
        other = self.new_run(clone_id="clone-b")
        with locks.repo_lock("clone-a"):
            report = retention.purge(self.store, 30, None, now=self.later)
        self.assertEqual([item.run_id for item in report.items], [other.run_id])
        self.assertEqual([problem.run_id for problem in report.problems], [run.run_id])
        self.assertTrue(report.problems[0].locked)
        self.assertTrue(run.directory.is_dir())
        self.assertIn("not deleted", "\n".join(report.lines()))

    def test_output_names_the_provider_retention(self):
        self.new_run()
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                report = retention.purge(self.store, 30, None, dry_run=dry_run, now=self.later)
                text = "\n".join(report.lines())
                self.assertIn("local files only", text)
                self.assertIn("retention rules of the provider", text)
                self.assertEqual(report.to_json()["notice"], retention.LOCAL_ONLY_NOTICE)

    def test_command_dry_run_then_delete(self):
        run = self.new_run()
        code, out = self.call(["--older-than-days", "0", "--dry-run"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn(str(run.directory), out)
        self.assertIn("retention rules of the provider", out)
        self.assertTrue(run.directory.is_dir())

        code, out = self.call(["--older-than-days", "0", "--json"])
        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertEqual([item["run_id"] for item in data["deleted"]], [run.run_id])
        self.assertEqual(data["notice"], retention.LOCAL_ONLY_NOTICE)
        self.assertFalse(run.directory.exists())

    def test_command_scope_and_default_limit(self):
        mine = self.new_run(clone_id="clone-a")
        other = self.new_run(clone_id="clone-b")
        # The default limit is 30 days: a new run stays.
        code, _ = self.call(["--all"])
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(mine.directory.is_dir())
        # Without --all, only the runs of the repository of --repo are deleted.
        self.call(["--older-than-days", "0"], clone_id="clone-b")
        self.assertTrue(mine.directory.is_dir())
        self.assertFalse(other.directory.exists())
        with locks.repo_lock("clone-a"):
            code, _ = self.call(["--older-than-days", "0", "--all"])
        self.assertEqual(code, EXIT_LOCKED)
        self.assertTrue(mine.directory.is_dir())

    def test_command_refuses_bad_days(self):
        for value in ("-1", "x", "1.5"):
            with self.subTest(value=value):
                with self.assertRaises(UsageError):
                    cli.parse_args(["purge", "--older-than-days", value])

    def test_nothing_calls_purge_automatically(self):
        """Only the command module names the retention module."""
        package = Path(retention.__file__).parent
        users = [
            path.relative_to(package).as_posix()
            for path in sorted(package.rglob("*.py"))
            if path.name != "retention.py" and "retention.purge" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(users, ["commands/purge.py"])


if __name__ == "__main__":
    unittest.main()
