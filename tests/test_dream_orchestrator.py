"""Tests for the preflight, the snapshot, the prepare step and the early exit.

Run me when: I change src/dream/orchestrator.py.

No test uses the network or a model. The provider is the fake provider with the
name of a real provider, because the policy accepts only the real names. Each
test checks that the fake provider got no call.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import adapters, engine, locks, orchestrator, policy, pricing, repo_identity, snapshot
from dream.config import Budget, Config, Limits, Models
from dream.errors import EXIT_LOCKED, BudgetError, LockedError, NotAuthorizedError, UsageError
from dream.providers.fake import FakeProvider
from dream.records import Record
from dream.state import StateStore

PROVIDER = "openai"
SMALL = "synthetic-small"
LARGE = "synthetic-large"

COMMIT_OPTIONS = (
    "-c",
    "user.name=Synthetic Author",
    "-c",
    "user.email=author@example.invalid",
    "-c",
    "commit.gpgsign=false",
)

PRICE_TABLE = f"""\
version = 1
unit_tokens = 1000000

[{PROVIDER}."{SMALL}"]
currency = "USD"
date = "2026-01-01"
source = "https://example.invalid/prices"

[[{PROVIDER}."{SMALL}".tiers]]
standard_input = 1.0
standard_output = 2.0
batch_input = 0.5
batch_output = 1.0

[{PROVIDER}."{LARGE}"]
currency = "USD"
date = "2026-01-02"
source = "https://example.invalid/prices"

[[{PROVIDER}."{LARGE}".tiers]]
standard_input = 10.0
standard_output = 20.0
batch_input = 5.0
batch_output = 10.0
"""


def make_config(max_cost=100.0):
    return Config(
        models=Models(provider=PROVIDER, extraction=SMALL, consolidation=LARGE),
        budget=Budget(max_cost_usd=max_cost),
        limits=Limits(max_input_tokens=20000, max_output_tokens=500),
    )


def no_answer(request):
    raise AssertionError("the orchestrator must not send a request")


class OrchestratorTests(unittest.TestCase):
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
        self.git("add", "-A")
        self.git(*COMMIT_OPTIONS, "commit", "-q", "-m", "first commit")
        table_path = self.tmp / "pricing.toml"
        table_path.write_text(PRICE_TABLE, encoding="utf-8")
        self.table = pricing.load_table(table_path)
        self.store = StateStore(self.tmp / "state")
        self.addCleanup(self.store.close)
        self.identity = repo_identity.resolve(self.repo)
        self.provider = FakeProvider(no_answer, name=PROVIDER)
        self.config = make_config()

    # ----- helpers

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

    def authorize(self, sources=()):
        policy.authorize(self.identity, PROVIDER, "personal", sources)

    def options(self, **values):
        return orchestrator.Options(home=self.home, table=self.table, **values)

    def start(self, config=None, mode=orchestrator.MODE_NOW, **values):
        return orchestrator.start(
            self.identity, config or self.config, self.store, self.provider, mode, self.options(**values)
        )

    def complete_dream(self):
        """Save the watermarks of the current state, as a dream that completes does."""
        taken = snapshot.take(self.identity, self.config, self.store, self.home, orchestrator.versions)
        snapshot.save_watermarks(self.store, taken)
        return taken

    def assert_no_call(self):
        self.assertEqual(sum(self.provider.calls.values()), 0, self.provider.calls)

    def assert_no_run(self):
        self.assertEqual(self.store.list_runs(), [])
        self.assertFalse(engine.runs_dir().exists())

    # ----- required tests

    def test_dry_run_inventory_makes_no_call(self):
        # The repository has no policy entry. The dry run needs none.
        result = self.start(dry_run=True)

        self.assertEqual(result.result, orchestrator.INVENTORY)
        self.assertTrue(result.dry_run)
        self.assertIsNone(result.run)
        self.assert_no_call()
        self.assert_no_run()
        self.assertFalse(locks.locks_dir().exists())
        self.assertEqual(self.store.list_watermarks(self.identity.clone_id), {})

        inventory = result.inventory
        self.assertGreater(inventory.records_found, 0)
        self.assertEqual(inventory.records_in_scope, inventory.records_found)
        self.assertGreater(inventory.report.chunks, 0)
        self.assertGreater(inventory.input_tokens, 0)
        self.assertEqual(inventory.exclusions, ())
        self.assertIsNotNone(inventory.estimate)
        self.assertGreater(inventory.estimate.amount, 0)
        self.assertEqual([item.phase for item in inventory.estimate.phases], list(engine.PHASES))
        self.assertEqual(result.requests, inventory.requests)
        self.assertGreater(result.requests, 0)
        data = result.to_dict()
        self.assertEqual(data["inventory"]["counts"]["chunks"], inventory.report.chunks)
        self.assertEqual(data["inventory"]["estimate"]["amount"], inventory.estimate.amount)
        self.assertEqual(data["run_id"], "")

        # A model with no price does not stop the dry run. The inventory gives the reason.
        unknown = Config(models=Models(provider=PROVIDER, extraction="no-such-model", consolidation=LARGE))
        result = self.start(config=unknown, dry_run=True)
        self.assertIsNone(result.inventory.estimate)
        self.assertIn("cannot estimate the cost", result.inventory.estimate_note)
        # An estimate above the ceiling does not stop the dry run. The inventory tells it.
        result = self.start(config=make_config(max_cost=0.000001), dry_run=True)
        self.assertIn("more than the cost ceiling", result.inventory.estimate_note)
        self.assert_no_call()
        self.assert_no_run()

    def test_not_authorized_stops_before_snapshot_leaves(self):
        with mock.patch.object(snapshot, "take", wraps=snapshot.take) as take:
            with self.assertRaises(NotAuthorizedError) as caught:
                self.start()
            self.assertIn("dream authorize", str(caught.exception))
            take.assert_not_called()

            # An entry for a different provider is not sufficient.
            policy.authorize(self.identity, "anthropic", "personal")
            with self.assertRaises(NotAuthorizedError):
                self.start()
            take.assert_not_called()
        self.assert_no_call()
        self.assert_no_run()

    def test_no_change_exits_with_zero_requests(self):
        self.authorize()
        self.complete_dream()

        result = self.start()

        self.assertEqual(result.result, orchestrator.NO_NEW_INPUT)
        self.assertEqual(result.requests, 0)
        self.assertIsNone(result.run)
        self.assertIsNone(result.estimate)
        self.assertIn("zero requests", "\n".join(result.lines()))
        self.assert_no_call()
        self.assert_no_run()

        # A change in the repository gives a run again.
        self.write("memory/one.md", "---\ngist: one\n---\nFact one, changed.\n")
        result = self.start()
        self.assertEqual(result.result, orchestrator.STARTED)
        self.assertNotEqual(orchestrator.NO_NEW_INPUT, orchestrator.NO_CHANGES_PROPOSED)
        self.assertEqual(len(set(orchestrator.RESULTS)), len(orchestrator.RESULTS))
        self.assert_no_call()

    def test_full_audit_overrides_no_change(self):
        self.authorize()
        taken = self.complete_dream()
        self.assertEqual(self.start().result, orchestrator.NO_NEW_INPUT)

        result = self.start(full_audit=True)

        self.assertEqual(result.result, orchestrator.STARTED)
        self.assertTrue(result.full_audit)
        self.assertFalse(result.resumed)
        self.assertEqual(result.inventory.records_in_scope, len(taken.records))
        self.assertGreater(result.requests, 0)
        # The output states the estimated cost first.
        lines = result.lines()
        self.assertIn("Estimated cost", lines[0])
        self.assertLess(
            next(i for i, line in enumerate(lines) if "Estimated cost of all phases" in line),
            next(i for i, line in enumerate(lines) if "full audit" in line),
        )
        run = result.run
        self.assertEqual(run.state, engine.PREPARED)
        self.assertEqual(len(run.read_artifact(engine.CHUNKS)), result.inventory.report.chunks)
        self.assertTrue(run.read_artifact(engine.SNAPSHOT)["full_audit"])
        self.assert_no_call()

    def test_lock_held_gives_locked_error(self):
        self.authorize()
        with locks.repo_lock(self.identity.clone_id):
            with self.assertRaises(LockedError) as caught:
                self.start()
            self.assertEqual(caught.exception.exit_code, EXIT_LOCKED)
            self.assert_no_run()
            # The caller that holds the lock says so, and the work continues.
            result = self.start(lock_held=True)
            self.assertEqual(result.result, orchestrator.STARTED)
        self.assert_no_call()

    def test_estimate_shown_before_paid_work(self):
        self.authorize()

        # An estimate above the ceiling stops the work. No run stays.
        with self.assertRaises(BudgetError):
            self.start(config=make_config(max_cost=0.000001))
        self.assert_no_run()

        result = self.start()

        self.assertEqual(result.result, orchestrator.STARTED)
        estimate = result.estimate
        self.assertIsNotNone(estimate)
        self.assertGreater(estimate.amount, 0)
        self.assertEqual([item.phase for item in estimate.phases], list(engine.PHASES))
        lines = result.lines()
        self.assertIn("Estimated cost", lines[0])
        self.assertIn("price table with the date", lines[0])
        self.assertLess(
            next(i for i, line in enumerate(lines) if "Estimated cost of all phases" in line),
            lines.index(result.message),
        )
        # No paid work happened: no call, no request row, no phase row, no cost.
        self.assert_no_call()
        run = result.run
        self.assertEqual(self.store.list_requests(run.run_id), [])
        self.assertEqual(self.store.list_phases(run.run_id), [])
        self.assertEqual(self.store.list_costs(run.run_id), [])
        self.assertEqual(run.next_step().action, engine.ACTION_BUILD_REQUESTS)
        # The batch mode uses the batch prices. The critique phase is optional.
        batch = self.start(mode=orchestrator.MODE_BATCH, dry_run=True)
        self.assertLess(batch.estimate.amount, estimate.amount)
        short = self.start(dry_run=True, critique=False)
        self.assertEqual([item.phase for item in short.estimate.phases], ["extract", "consolidate"])
        self.assertLess(short.estimate.amount, estimate.amount)

    def test_coverage_in_report(self):
        self.authorize()

        result = self.start()

        coverage = result.inventory.coverage
        self.assertEqual(len(coverage), len(adapters.ADAPTER_MODULES))
        by_source = {item.source: item for item in coverage}
        self.assertEqual(by_source["repository_memory"].status, "complete")
        text = "\n".join(result.lines())
        self.assertIn("Coverage of the sources:", text)
        for item in coverage:
            self.assertIn(f"- {item.source}: {item.status}", text)
        self.assertEqual(
            [(item["source"], item["status"]) for item in result.to_dict()["inventory"]["coverage"]],
            [(item.source, item.status) for item in coverage],
        )
        manifest = result.run.manifest()
        self.assertEqual(
            [(item["source"], item["status"]) for item in manifest["coverage"]],
            [(item.source, item.status) for item in coverage],
        )
        self.assertEqual(manifest["provider"], PROVIDER)
        self.assertEqual(manifest["snapshot_hash"], result.inventory.snapshot_hash)
        self.assertEqual(manifest["repository"]["worktree_id"], self.identity.worktree_id)
        # The dry run and the no-change result have the same coverage report.
        dry = self.start(dry_run=True)
        self.assertEqual([item.source for item in dry.inventory.coverage], [item.source for item in coverage])
        self.assertEqual(dry.inventory.unfinished_run, result.run.run_id)
        self.assert_no_call()

    # ----- more tests

    def test_unfinished_run_comes_back(self):
        self.authorize()
        first = self.start()
        self.assertFalse(first.resumed)

        second = self.start()

        self.assertEqual(second.result, orchestrator.STARTED)
        self.assertTrue(second.resumed)
        self.assertEqual(second.run.run_id, first.run.run_id)
        self.assertEqual(len(self.store.list_runs()), 1)
        # A different mode never continues the run.
        with self.assertRaises(UsageError):
            self.start(mode=orchestrator.MODE_BATCH)
        # A run in a final state does not come back.
        first.run.transition(engine.CANCELLED)
        third = self.start()
        self.assertFalse(third.resumed)
        self.assertNotEqual(third.run.run_id, first.run.run_id)
        self.assert_no_call()

    def test_sources_unavailable_is_a_distinct_result(self):
        self.authorize()
        with mock.patch.object(adapters, "load_adapters", return_value=({}, list(adapters.ADAPTER_MODULES))):
            result = self.start()
        self.assertEqual(result.result, orchestrator.SOURCES_UNAVAILABLE)
        self.assertEqual(result.requests, 0)
        self.assertIsNone(result.run)
        self.assert_no_call()
        self.assert_no_run()

    def test_transcripts_need_their_own_permission(self):
        self.authorize()
        real_take = snapshot.take

        def take_with_transcript(*args, **kwargs):
            taken = real_take(*args, **kwargs)
            extra = Record.create(
                source="claude_code",
                trust="transcript",
                clone_id=self.identity.clone_id,
                locator="session-1",
                content="user: run the gate\n",
            )
            delta = snapshot.Delta(taken.delta.records + (extra,), taken.delta.deleted)
            return snapshot.Snapshot(
                clone_id=taken.clone_id,
                head=taken.head,
                files=taken.files,
                coverage=taken.coverage,
                watermarks=taken.watermarks,
                versions=taken.versions,
                records=taken.records + (extra,),
                delta=delta,
                changed_versions=taken.changed_versions,
            )

        with mock.patch.object(snapshot, "take", side_effect=take_with_transcript):
            with self.assertRaises(NotAuthorizedError) as caught:
                self.start()
            self.assertIn("--allow-transcripts", str(caught.exception))
            self.assert_no_run()
            self.authorize(sources=(policy.SOURCE_TRANSCRIPTS,))
            self.assertEqual(self.start().result, orchestrator.STARTED)
        self.assert_no_call()

    def test_unknown_mode_is_a_usage_error(self):
        with self.assertRaises(UsageError):
            self.start(mode="standard")
        self.assert_no_call()


if __name__ == "__main__":
    unittest.main()
