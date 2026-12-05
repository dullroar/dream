"""Tests for the batch mode: `dream submit`, `status`, `collect` and `cancel` with the Batch API.

Run me when: I change src/dream/batch_runner.py or src/dream/commands/submit.py, status.py,
collect.py or cancel.py.

No test uses the network or a model. The provider is the fake provider with the name of a
real provider, because the policy accepts only the real names. Each test checks with
`FakeProvider.calls` that the batch mode never makes a standard request.
"""
import contextlib
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import batch_runner, cli, engine, locks, orchestrator, phases, policy, pricing, repo_identity
from dream import sync_runner
from dream.commands import cancel as cancel_command
from dream.commands import collect as collect_command
from dream.commands import status as status_command
from dream.commands import submit as submit_command
from dream.config import Budget, Config, Limits, Models
from dream.errors import EXIT_FAILED, EXIT_OK, DreamError, LockedError
from dream.providers.base import BatchLookup
from dream.providers.fake import FakeProvider
from dream.state import StateStore

PROVIDER = "openai"
SMALL = "synthetic-small"
LARGE = "synthetic-large"
EVIDENCE = re.compile(r"E-[0-9a-f]{16}")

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

def make_config(max_cost=100.0, **limits):
    values = {"max_input_tokens": 20000, "max_output_tokens": 500}
    values.update(limits)
    return Config(
        models=Models(provider=PROVIDER, extraction=SMALL, consolidation=LARGE),
        budget=Budget(max_cost_usd=max_cost),
        limits=Limits(**values),
    )


def respond(request):
    """Give a valid output for each phase. The fake provider calls this function."""
    phase = request.request_id.split("-")[0]
    ids = sorted(set(EVIDENCE.findall(request.user)))
    if phase == "extract":
        observations = [
            {
                "operation": "remember",
                "statement": f"Fact of {item}.",
                "evidence_ids": [item],
                "confidence": 0.8,
                "uncertainty": "",
            }
            for item in ids
        ]
        return json.dumps({"observations": observations})
    if phase == "consolidate":
        action = {
            "operation": "remember",
            "kind": "add",
            "target": f"memory/new-{request.request_id[-8:]}.md",
            "new_target": "",
            "content": "---\ngist: new\n---\nA new fact.\n",
            "rationale": "The evidence shows it.",
            "evidence_ids": ids[:1],
            "risk": "low",
            "confidence": 0.8,
            "depends_on": [],
            "conflicts_needing_human": [],
        }
        return json.dumps({"actions": [action]})
    return json.dumps({"findings": []})


class BatchModeTests(unittest.TestCase):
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
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            os.environ.pop(name, None)
        self.home = self.tmp / "home"
        self.home.mkdir()
        table_path = self.tmp / "pricing.toml"
        table_path.write_text(PRICE_TABLE, encoding="utf-8")
        self.table = pricing.load_table(table_path)
        self.repo = self.make_repo("repo")
        self.identity = repo_identity.resolve(self.repo)
        self.provider = FakeProvider(respond, name=PROVIDER)
        self.config = make_config()

    # ----- helpers

    def git(self, repo, *args):
        result = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, f"git {args} failed: {result.stderr}")
        return result.stdout.strip()

    def write(self, repo, name, text):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def make_repo(self, name):
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.write(repo, "README.md", "# Synthetic project\n")
        for index in range(3):
            self.write(repo, f"memory/fact-{index}.md", f"---\ngist: fact {index}\n---\nFact {index}.\n")
        self.git(repo, "add", "-A")
        self.git(repo, *COMMIT_OPTIONS, "commit", "-q", "-m", "first commit")
        return repo

    def authorize(self, identity=None):
        policy.authorize(identity or self.identity, PROVIDER, "personal")

    def store(self):
        store = StateStore()
        self.addCleanup(store.close)
        return store

    def call(self, module, argv, *args, **kwargs):
        """Run one command module. Return the exit code and the text of stdout."""
        parsed = cli.parse_args(argv)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.execute(parsed, self.config, *args, **kwargs)
        return code, out.getvalue()

    def submit(self, *options, provider=None, repo=None):
        return self.call(
            submit_command,
            ["submit", "--repo", str(repo or self.repo), "--json", *options],
            provider or self.provider,
            home=self.home,
            table=self.table,
        )

    def collect_cmd(self, *options, provider=None, repo=None):
        return self.call(
            collect_command,
            ["collect", "--repo", str(repo or self.repo), "--json", *options],
            provider or self.provider,
            table=self.table,
        )

    def prepared_run(self, store, mode=orchestrator.MODE_BATCH, full_audit=False):
        options = orchestrator.Options(home=self.home, table=self.table, full_audit=full_audit)
        started = orchestrator.start(self.identity, self.config, store, self.provider, mode, options)
        self.assertEqual(started.result, orchestrator.STARTED)
        return started.run

    def ctx(self):
        return phases.PhaseContext(self.config, PROVIDER, pricing.MODE_BATCH, self.table)

    def collect(self, run, provider=None):
        return batch_runner.collect(
            run, provider or self.provider, self.config, identity=self.identity, table=self.table
        )

    def advance(self, run, provider=None, poll=True):
        return batch_runner.advance(
            run, provider or self.provider, self.config, identity=self.identity, table=self.table, poll=poll
        )

    def assert_no_standard_request(self, provider=None):
        provider = provider or self.provider
        self.assertEqual(provider.calls["send"], 0)
        self.assertEqual(provider.standard_calls, 0)

    def run_to_end(self, run, provider=None, limit=20):
        for _ in range(limit):
            result = self.collect(run, provider)
            if result.outcome not in (batch_runner.OUTCOME_SUBMITTED, batch_runner.OUTCOME_WAITING):
                return result
        self.fail("the run did not finish")

    # ----- required tests

    def test_separate_review_preserves_no_changes_and_preflight_estimate(self):
        from dream import review
        from dream.commands import review as review_command

        self.authorize()
        provider = FakeProvider(lambda request: '{"observations": []}', name=PROVIDER)
        run = self.prepared_run(self.store())
        result = self.run_to_end(run, provider)
        self.assertEqual(result.outcome, batch_runner.OUTCOME_READY)
        code, output = self.call(
            review_command, ["review", "--repo", str(self.repo), "--run", run.run_id, "--json"]
        )
        self.assertEqual(code, EXIT_OK)
        report = json.loads(output)
        self.assertEqual(report["result"], review.NO_CHANGES_PROPOSED)
        extract = next(row for row in report["cost"]["phases"] if row["phase"] == "extract")
        self.assertGreater(extract["estimated_input_tokens"], 0)

    def test_submit_returns_after_submission(self):
        self.authorize()
        self.provider.hold_all = True

        code, out = self.submit()

        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["result"], batch_runner.OUTCOME_SUBMITTED)
        run_id = data["run"]["run_id"]
        self.assertEqual(data["run"]["state"], engine.SUBMITTED)
        self.assertEqual(data["run"]["batches_submitted"], 1)
        # One submit and no wait: the command did not read the state of the batch.
        self.assertEqual(self.provider.calls["submit_batch"], 1)
        self.assertEqual(self.provider.calls["batch_status"], 0)
        self.assertEqual(self.provider.calls["batch_results"], 0)
        self.assert_no_standard_request()

        store = self.store()
        run = engine.Run.open(store, run_id)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_SUBMITTED)
        self.assertIsNone(run.phase_state(phases.CONSOLIDATE))
        self.assertEqual(store.get_phase(run_id, phases.EXTRACT)["batch_id"], self.provider.batch_ids[0])
        entries = batch_runner.load_ledger(run)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["label"], batch_runner.batch_label(run_id, phases.EXTRACT, 1))
        self.assertEqual(entries[0]["state"], batch_runner.ENTRY_SUBMITTED)
        rows = store.list_requests(run_id, phases.EXTRACT)
        self.assertEqual(sorted(entries[0]["request_ids"]), sorted(row["request_id"] for row in rows))
        self.assertEqual({row["state"] for row in rows}, {engine.REQUEST_SUBMITTED})

        # The text output has the run id and the real state.
        self.provider.hold_all = True
        code, text = self.call(
            submit_command, ["submit", "--repo", str(self.repo)], self.provider, home=self.home, table=self.table
        )
        self.assertEqual(code, EXIT_OK)
        self.assertIn(f"Run: {run_id}", text)
        self.assertIn(f"State: {engine.SUBMITTED}", text)

    def test_resume_does_not_submit_again(self):
        self.authorize()
        self.provider.hold_all = True
        self.submit()
        self.assertEqual(self.provider.calls["submit_batch"], 1)

        # A second submit continues the same run. It submits nothing.
        code, out = self.submit()

        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertTrue(data["start"]["resumed"])
        self.assertEqual(data["result"], batch_runner.OUTCOME_WAITING)
        self.assertEqual(data["run"]["batches_submitted"], 0)
        self.assertEqual(self.provider.calls["submit_batch"], 1)
        self.assertEqual(len(self.store().list_runs()), 1)

        # A collect while the batch runs submits nothing too.
        result = self.collect(engine.Run.open(self.store(), data["run"]["run_id"]))
        self.assertEqual(result.outcome, batch_runner.OUTCOME_WAITING)
        self.assertEqual(self.provider.calls["submit_batch"], 1)
        self.assert_no_standard_request()

    def test_collect_out_of_order_and_partial(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        self.provider.reverse_results = True
        self.advance(run, poll=False)
        ids = [r.request_id for r in phases.load_requests(run, phases.EXTRACT)]
        self.assertGreaterEqual(len(ids), 2, "the test needs two extract requests or more")
        held = ids[0]
        self.provider.unfinished = {held}

        result = self.collect(run)

        # The results came in the reverse order. Each one is matched by its request id.
        self.assertEqual(result.outcome, batch_runner.OUTCOME_WAITING)
        stored = phases.stored_results(run, phases.EXTRACT)
        self.assertEqual(sorted(stored), sorted(ids[1:]))
        for request_id in ids[1:]:
            self.assertEqual(run.request_state(request_id), engine.REQUEST_SUCCEEDED)
            self.assertEqual(stored[request_id]["status"], "succeeded")
        self.assertEqual(run.request_state(held), engine.REQUEST_SUBMITTED)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_RESULTS_STORED)
        self.assertIsNone(run.phase_state(phases.CONSOLIDATE))
        self.assertEqual(self.provider.calls["submit_batch"], 1)

        # The last result arrives. The phase is complete and the next phase is submitted.
        self.provider.finish()
        result = self.collect(run)
        self.assertEqual(result.outcome, batch_runner.OUTCOME_SUBMITTED)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_PARSED)
        self.assertEqual(run.phase_state(phases.CONSOLIDATE), engine.PHASE_SUBMITTED)
        self.assertEqual(self.provider.calls["submit_batch"], 2)
        final = self.run_to_end(run)
        self.assertEqual(final.outcome, batch_runner.OUTCOME_READY)
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.assertGreater(len(final.validated), 0)
        self.assert_no_standard_request()

    def test_duplicate_collect_is_harmless(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        self.advance(run, poll=False)
        self.provider.unfinished = {phases.load_requests(run, phases.EXTRACT)[0].request_id}
        self.collect(run)

        def snapshot():
            return (
                run.state,
                [(row["phase"], row["state"], row["batch_id"]) for row in store.list_phases(run.run_id)],
                [(row["request_id"], row["state"], row["attempts"], row["cost"]) for row in store.list_requests(run.run_id)],
                batch_runner.load_ledger(run),
                run.read_artifact(engine.results_name(phases.EXTRACT)),
            )

        before = snapshot()
        submits = self.provider.calls["submit_batch"]
        again = self.collect(run)
        self.assertEqual(again.outcome, batch_runner.OUTCOME_WAITING)
        self.assertEqual(again.submitted, 0)
        self.assertEqual(snapshot()[:4], before[:4])
        self.assertEqual(snapshot()[4], before[4])
        self.assertEqual(self.provider.calls["submit_batch"], submits)

        # At the end, a second collect changes nothing and calls no submit.
        self.provider.finish()
        final = self.run_to_end(run)
        self.assertEqual(final.outcome, batch_runner.OUTCOME_READY)
        calls = dict(self.provider.calls)
        rows = store.list_requests(run.run_id)
        again = self.collect(run)
        self.assertEqual(again.state, engine.READY_FOR_REVIEW)
        self.assertEqual(again.submitted, 0)
        self.assertEqual(self.provider.calls, calls)
        self.assertEqual(store.list_requests(run.run_id), rows)
        self.assert_no_standard_request()

    def test_expired_and_cancelled(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        self.advance(run, poll=False)
        ids = [r.request_id for r in phases.load_requests(run, phases.EXTRACT)]
        done = ids[0]
        self.provider.unfinished = set(ids[1:])
        self.collect(run)
        self.assertEqual(run.request_state(done), engine.REQUEST_SUCCEEDED)

        # The batch expires. Only the requests with no result are submitted again, in a new batch.
        self.provider.expire = True
        result = self.collect(run)
        self.provider.expire = False
        self.provider.finish()
        self.assertEqual(result.outcome, batch_runner.OUTCOME_SUBMITTED)
        entries = batch_runner.load_ledger(run)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["batch_state"], "expired")
        self.assertEqual(sorted(entries[1]["request_ids"]), sorted(ids[1:]))
        self.assertNotIn(done, entries[1]["request_ids"])
        self.assertEqual(entries[1]["label"], batch_runner.batch_label(run.run_id, phases.EXTRACT, 2))
        for request_id in ids[1:]:
            self.assertEqual(store.get_request(run.run_id, request_id)["attempts"], 2)
        self.assertEqual(store.get_request(run.run_id, done)["attempts"], 1)
        self.collect(run)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_PARSED)

        # The provider cancels the next batch. The run is cancelled and nothing is submitted again.
        self.assertEqual(run.phase_state(phases.CONSOLIDATE), engine.PHASE_SUBMITTED)
        self.provider.hold_all = True
        batch_id = store.get_phase(run.run_id, phases.CONSOLIDATE)["batch_id"]
        self.provider.cancel_batch(batch_id)
        submits = self.provider.calls["submit_batch"]
        result = self.collect(run)
        self.assertEqual(result.outcome, batch_runner.OUTCOME_CANCELLED)
        self.assertEqual(run.state, engine.CANCELLED)
        self.assertEqual(self.provider.calls["submit_batch"], submits)
        rows = store.list_requests(run.run_id, phases.CONSOLIDATE)
        self.assertEqual({row["state"] for row in rows}, {engine.REQUEST_CANCELLED})
        self.assertEqual(self.collect(run).outcome, batch_runner.OUTCOME_FINISHED)
        self.assertEqual(self.provider.calls["submit_batch"], submits)
        self.assert_no_standard_request()

    def test_expired_with_no_retry_expires_the_run(self):
        self.authorize()
        self.config = make_config(max_retries=0)
        store = self.store()
        run = self.prepared_run(store)
        self.provider.hold_all = True
        self.advance(run, poll=False)
        self.provider.expire = True

        result = self.collect(run)

        self.assertEqual(result.outcome, batch_runner.OUTCOME_EXPIRED)
        self.assertEqual(run.state, engine.EXPIRED)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_FAILED)
        self.assertEqual(self.provider.calls["submit_batch"], 1)
        self.assert_no_standard_request()

    def test_restart_between_phases(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        self.advance(run, poll=False)
        run_id = run.run_id
        # The process stops after the results of the extract phase are stored and before the parse.
        results = self.provider.batch_results(self.provider.batch_ids[0])
        phases.accept_results(run, phases.EXTRACT, results, self.ctx())
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_PARSED)
        store.close()

        # A new process with a new store and a new provider object continues.
        new_store = self.store()
        provider = FakeProvider(respond, name=PROVIDER)
        provider._batches = self.provider._batches
        reopened = engine.Run.open(new_store, run_id)
        result = self.collect(reopened, provider)

        # The extract batch is collected again, but its results are ignored. Consolidate is submitted.
        self.assertEqual(result.outcome, batch_runner.OUTCOME_SUBMITTED)
        self.assertEqual(provider.calls["submit_batch"], 1)
        self.assertEqual(reopened.phase_state(phases.CONSOLIDATE), engine.PHASE_SUBMITTED)
        for row in new_store.list_requests(run_id, phases.EXTRACT):
            self.assertEqual(row["attempts"], 1)
        final = self.run_to_end(engine.Run.open(new_store, run_id), provider)
        self.assertEqual(final.outcome, batch_runner.OUTCOME_READY)
        self.assert_no_standard_request(provider)
        self.assert_no_standard_request()

    def test_no_standard_request_made(self):
        self.authorize()
        self.provider.reverse_results = True
        code, out = self.submit()
        self.assertEqual(code, EXIT_OK)
        for _ in range(10):
            code, out = self.collect_cmd()
            self.assertEqual(code, EXIT_OK, out)
            if not json.loads(out)["runs"]:
                break
        store = self.store()
        runs = store.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["state"], engine.READY_FOR_REVIEW)
        self.assertGreater(self.provider.batch_calls, 0)
        self.assert_no_standard_request()
        # The send method of the provider is never reached, also if it raises.
        with mock.patch.object(self.provider, "send", side_effect=AssertionError("standard request")):
            self.collect(engine.Run.open(store, runs[0]["run_id"]))
        # The batch mode does not continue a run of the immediate mode.
        self.write(self.repo, "memory/fact-0.md", "---\ngist: changed\n---\nChanged.\n")
        now_run = self.prepared_run(store, mode=orchestrator.MODE_NOW)
        with self.assertRaises(DreamError):
            self.collect(now_run)
        self.assertEqual(now_run.state, engine.PREPARED)
        self.assert_no_standard_request()

    def test_ambiguous_submit_not_resubmitted(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        self.provider.ambiguous_submit = True

        with self.assertRaises(batch_runner.SubmitNotConfirmedError):
            self.advance(run, poll=False)

        entries = batch_runner.load_ledger(run)
        self.assertEqual(entries[0]["state"], batch_runner.ENTRY_UNCONFIRMED)
        self.assertGreater(entries[0]["submitted_after"], 0)
        self.assertEqual(store.get_phase(run.run_id, phases.EXTRACT)["error"], batch_runner.SUBMIT_NOT_CONFIRMED)
        self.assertEqual(self.provider.calls["submit_batch"], 1)

        # The provider has the batch: find_batch finds it and the tool does not submit again.
        self.provider.hold_all = True
        result = self.collect(run)
        self.provider.finish()
        self.assertEqual(self.provider.calls["find_batch"], 1)
        self.assertEqual(self.provider.calls["submit_batch"], 1)
        self.assertEqual(batch_runner.load_ledger(run)[0]["batch_id"], self.provider.batch_ids[0])
        self.assertNotEqual(result.outcome, batch_runner.OUTCOME_FAILED)

        # The answer "uncertain" stops the tool. It submits nothing.
        self.write(self.repo, "memory/fact-1.md", "---\ngist: changed\n---\nChanged.\n")
        self.run_to_end(run)
        other = self.prepared_run(store)
        provider = FakeProvider(respond, name=PROVIDER)
        provider.ambiguous_submit = True
        provider.store_on_ambiguous = False
        with self.assertRaises(batch_runner.SubmitNotConfirmedError):
            self.advance(other, provider, poll=False)
        with mock.patch.object(provider, "find_batch", return_value=BatchLookup.uncertain()):
            with self.assertRaises(batch_runner.UncertainBatchError) as caught:
                self.collect(other, provider)
        self.assertIn("submitted nothing", str(caught.exception))
        self.assertEqual(provider.calls["submit_batch"], 1)

        # The answer "none": the provider has no batch, so one new submit is safe.
        result = self.collect(other, provider)
        self.assertEqual(provider.calls["find_batch"], 1)
        self.assertEqual(provider.calls["submit_batch"], 2)
        self.assertEqual(result.outcome, batch_runner.OUTCOME_SUBMITTED)
        entries = batch_runner.load_ledger(other)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["state"], batch_runner.ENTRY_SUBMITTED)
        self.assertEqual(store.get_phase(other.run_id, phases.EXTRACT)["error"], "")
        self.assert_no_standard_request(provider)
        self.assert_no_standard_request()

    def test_downstream_phase_waits_for_upstream(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        self.advance(run, poll=False)
        ids = [r.request_id for r in phases.load_requests(run, phases.EXTRACT)]
        self.provider.unfinished = {ids[-1]}

        for _ in range(3):
            result = self.collect(run)
            self.assertEqual(result.outcome, batch_runner.OUTCOME_WAITING)
            self.assertIsNone(run.phase_state(phases.CONSOLIDATE))
            self.assertFalse(run.has_artifact(engine.requests_name(phases.CONSOLIDATE)))
            self.assertEqual(self.provider.calls["submit_batch"], 1)
        with self.assertRaises(DreamError):
            batch_runner.submit_phase(run, self.provider, phases.CONSOLIDATE, self.ctx(), [])
            run.check_upstream(phases.CONSOLIDATE)

        self.provider.finish()
        self.collect(run)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_PARSED)
        self.assertEqual(run.phase_state(phases.CONSOLIDATE), engine.PHASE_SUBMITTED)
        self.assert_no_standard_request()

    def test_status_lists_authorized_repositories(self):
        self.authorize()
        other_repo = self.make_repo("other")
        other = repo_identity.resolve(other_repo)
        self.authorize(other)
        hidden_repo = self.make_repo("hidden")
        self.provider.hold_all = True
        self.submit()
        self.submit(repo=other_repo)
        calls = dict(self.provider.calls)

        code, out = self.call(status_command, ["status", "--repo", str(self.repo), "--json", "--all"])

        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        roots = sorted(item["repo_root"] for item in data["pending"])
        self.assertEqual(roots, sorted([str(self.identity.root), str(other.root)]))
        self.assertNotIn(str(hidden_repo), out)
        self.assertEqual(data["completed"], [])
        for item in data["pending"]:
            self.assertEqual(item["state"], engine.SUBMITTED)
            self.assertEqual(item["phases"][phases.EXTRACT], engine.PHASE_SUBMITTED)

        # Without --all only the current repository.
        code, out = self.call(status_command, ["status", "--repo", str(self.repo), "--json"])
        data = json.loads(out)
        self.assertEqual([item["repo_root"] for item in data["pending"]], [str(self.identity.root)])

        # The text output has the pending and the completed runs.
        code, out = self.call(status_command, ["status", "--repo", str(self.repo), "--all"])
        self.assertIn("Pending runs: 2", out)
        self.assertIn("Completed runs: 0", out)
        # Status makes no provider call.
        self.assertEqual(self.provider.calls, calls)

        # collect --all collects the runs of both repositories. One failure does not stop the other.
        self.provider.finish()
        original = batch_runner.collect
        seen = []

        def first_fails(run, *args, **kwargs):
            seen.append(run.run_id)
            if len(seen) == 1:
                raise DreamError("synthetic failure")
            return original(run, *args, **kwargs)

        with mock.patch.object(batch_runner, "collect", side_effect=first_fails):
            code, out = self.collect_cmd("--all")
        self.assertEqual(code, EXIT_FAILED)
        reports = json.loads(out)["runs"]
        self.assertEqual(len(reports), 2)
        self.assertEqual(len(set(seen)), 2)
        self.assertEqual(sum(1 for item in reports if "error" in item), 1)
        self.assertEqual(sum(1 for item in reports if item.get("outcome") == batch_runner.OUTCOME_SUBMITTED), 1)

    def test_collect_lock_prevents_overlap(self):
        self.authorize()
        self.provider.hold_all = True
        self.submit()
        calls = dict(self.provider.calls)

        with locks.collect_lock():
            with self.assertRaises(LockedError):
                self.collect_cmd()
        self.assertEqual(self.provider.calls, calls)

        # Without the other holder, the command works.
        code, out = self.collect_cmd()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(json.loads(out)["runs"][0]["outcome"], batch_runner.OUTCOME_WAITING)
        self.assert_no_standard_request()

    def test_cancel_reports_provider_outcome(self):
        self.authorize()
        self.provider.hold_all = True
        _, out = self.submit()
        run_id = json.loads(out)["run"]["run_id"]

        code, out = self.call(
            cancel_command, ["cancel", "--repo", str(self.repo), "--json"], self.provider, table=self.table
        )

        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertEqual(self.provider.calls["cancel_batch"], 1)
        self.assertGreaterEqual(self.provider.calls["batch_status"], 1)
        self.assertEqual(data["run_id"], run_id)
        self.assertTrue(data["cancelled"])
        self.assertEqual(data["state"], engine.CANCELLED)
        self.assertEqual(list(data["batches"].values()), ["cancelled"])
        self.assertIn("does not delete data", data["note"])
        self.assertIn("can remain", data["note"])
        self.assertEqual(engine.Run.open(self.store(), run_id).state, engine.CANCELLED)

        # A batch that the provider finished before the cancel: the tool reports the real state.
        self.write(self.repo, "memory/fact-2.md", "---\ngist: changed\n---\nChanged.\n")
        self.provider.finish()
        _, out = self.submit()
        second = json.loads(out)["run"]["run_id"]
        self.assertNotEqual(second, run_id)
        code, text = self.call(cancel_command, ["cancel", "--repo", str(self.repo)], self.provider, table=self.table)
        self.assertEqual(code, EXIT_OK)
        self.assertIn("completed", text)
        self.assertIn("not cancelled", text)
        self.assertIn("does not delete data", text)
        self.assertNotEqual(engine.Run.open(self.store(), second).state, engine.CANCELLED)
        self.assert_no_standard_request()

    def test_changed_target_is_marked_stale(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        for _ in range(10):
            if run.phase_state(phases.CRITIQUE) is not None:
                break
            self.collect(run)
        self.assertEqual(run.phase_state(phases.CONSOLIDATE), engine.PHASE_PARSED)
        target = phases.proposed_actions(run)[0]["target"]
        # HEAD changes after the submit: a commit adds the target file.
        self.write(self.repo, target, "---\ngist: other\n---\nAnother text.\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, *COMMIT_OPTIONS, "commit", "-q", "-m", "second commit")

        final = self.run_to_end(run)

        # The run stays reviewable. The validation decides, and the changed action is marked stale.
        self.assertEqual(final.state, engine.READY_FOR_REVIEW)
        self.assertGreaterEqual(len(final.stale), 1)
        marked = [a for a in final.validated if a.get("stale")]
        marked += [entry["action"] for entry in final.rejected if entry.get("stale")]
        self.assertTrue(all(a["target"] == target for a in marked))
        self.assertEqual(len(marked), len(final.stale))
        self.assert_no_standard_request()

    def test_requests_equal_immediate_mode(self):
        self.authorize()
        store = self.store()
        batch_run = self.prepared_run(store)
        final = self.run_to_end(batch_run)
        self.assertEqual(final.outcome, batch_runner.OUTCOME_READY)

        now_provider = FakeProvider(respond, name=PROVIDER)
        # A full audit: the batch run saved the watermarks, so a plain start finds no new input.
        now_run = self.prepared_run(store, mode=orchestrator.MODE_NOW, full_audit=True)
        self.assertNotEqual(now_run.run_id, batch_run.run_id)
        sync_runner.run_now(now_run, now_provider, self.config, identity=self.identity, table=self.table)
        self.assertEqual(now_provider.batch_calls, 0)

        for phase in batch_run.phases():
            with self.subTest(phase=phase):
                batch_requests = batch_run.read_artifact(engine.requests_name(phase))["requests"]
                now_requests = now_run.read_artifact(engine.requests_name(phase))["requests"]
                self.assertGreater(len(batch_requests), 0)
                self.assertEqual(batch_requests, now_requests)
        self.assert_no_standard_request()


if __name__ == "__main__":
    unittest.main()
