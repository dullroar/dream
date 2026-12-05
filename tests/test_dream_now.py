"""Tests for the immediate mode: `dream-now`, the full pipeline with standard requests.

Run me when: I change src/dream/sync_runner.py, src/dream/provider_select.py,
src/dream/commands/now.py or src/dream/commands/authorize.py.

No test uses the network or a model. The provider is the fake provider with the
name of a real provider, because the policy accepts only the real names.
"""
import contextlib
import dataclasses
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import cli, engine, orchestrator, phases, policy, pricing, provider_select, repo_identity, snapshot
from dream import sync_runner
from dream.commands import authorize as authorize_command
from dream.commands import now as now_command
from dream.config import Budget, Config, Escalation, Limits, Models
from dream.errors import EXIT_OK, BudgetError, DreamError, NotAuthorizedError, UsageError
from dream.providers.base import ProviderError
from dream.providers.fake import BATCH_METHODS, FakeProvider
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
    return Config(
        models=Models(provider=PROVIDER, extraction=SMALL, consolidation=LARGE),
        budget=Budget(max_cost_usd=max_cost),
        limits=Limits(max_input_tokens=20000, max_output_tokens=500, **limits),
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


class FailingProvider(FakeProvider):
    """A fake provider whose call number `fail_at` fails as a network failure does."""

    fail_at = 0

    def send(self, request):
        if self.fail_at and self.calls["send"] + 1 == self.fail_at:
            self.calls["send"] += 1
            self.fail_at = 0
            raise ProviderError("the connection stopped")
        return super().send(request)


class ImmediateModeTests(unittest.TestCase):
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
        self.identity = repo_identity.resolve(self.repo)
        self.provider = FakeProvider(respond, name=PROVIDER)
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

    def authorize(self):
        policy.authorize(self.identity, PROVIDER, "personal")

    def store(self):
        store = StateStore()
        self.addCleanup(store.close)
        return store

    def now(self, *options, provider=None, config=None):
        """Run the command `dream now`. Return the exit code and the text of stdout."""
        args = cli.parse_args(["now", "--repo", str(self.repo), *options])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = now_command.execute(
                args, config or self.config, provider or self.provider, home=self.home, table=self.table
            )
        return code, out.getvalue()

    def prepared_run(self, store, config=None):
        """Return a run in the state `prepared`, as `orchestrator.start` makes it."""
        options = orchestrator.Options(home=self.home, table=self.table)
        started = orchestrator.start(
            self.identity, config or self.config, store, self.provider, orchestrator.MODE_NOW, options
        )
        self.assertEqual(started.result, orchestrator.STARTED)
        return started.run

    def run_now(self, run, provider=None, config=None):
        return sync_runner.run_now(
            run, provider or self.provider, config or self.config, identity=self.identity, table=self.table
        )

    def total_calls(self, provider=None):
        return sum((provider or self.provider).calls.values())

    # ----- required tests

    def test_full_run_reaches_ready_for_review(self):
        self.authorize()

        code, out = self.now("--json")

        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["result"], sync_runner.READY)
        result = data["run"]
        self.assertEqual(result["state"], engine.READY_FOR_REVIEW)
        self.assertGreater(result["requests_sent"], 0)
        self.assertEqual(result["requests_sent"], self.provider.calls["send"])
        self.assertGreater(result["estimated_cost"], 0)
        self.assertGreater(result["actual_cost"], 0)
        self.assertLessEqual(result["actual_cost"], result["estimated_cost"])
        self.assertGreater(result["validated"], 0)
        self.assertEqual(result["rejected"], 0)
        self.assertIn("dream review", data["review_command"])
        self.assertIn(result["run_id"], data["review_command"])

        store = self.store()
        run = engine.Run.open(store, result["run_id"])
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.assertEqual(run.phases(), list(engine.PHASES))
        for phase in engine.PHASES:
            self.assertEqual(run.phase_state(phase), engine.PHASE_PARSED)
            self.assertTrue(run.has_artifact(engine.results_name(phase)))
        rows = store.list_requests(run.run_id)
        self.assertEqual(len(rows), self.provider.calls["send"])
        self.assertEqual({row["state"] for row in rows}, {engine.REQUEST_SUCCEEDED})
        # The command changed no file of the repository.
        self.assertEqual(self.git("status", "--porcelain"), "")

        # A second call of `run_now` sends nothing and gives the same actions.
        before = self.provider.calls["send"]
        again = self.run_now(run)
        self.assertEqual(self.provider.calls["send"], before)
        self.assertEqual(again.requests_sent, 0)
        self.assertEqual(again.state, engine.READY_FOR_REVIEW)
        self.assertEqual(len(again.validated), result["validated"])
        for action in again.validated:
            self.assertTrue(action["target"].startswith("memory/"))
            self.assertTrue(action["semantic_review_needed"])

    def test_separate_review_reads_saved_validation_and_critique(self):
        from dream import review
        from dream.commands import review as review_command

        self.authorize()
        original = self.provider.send

        def send(request):
            result = original(request)
            if request.request_id.startswith("critique-"):
                return dataclasses.replace(
                    result, text=json.dumps({"findings": [{
                        "action_index": 0, "issue": "unsupported_claim",
                        "explanation": "Check the primary file, not just the summary.",
                    }]})
                )
            return result

        with mock.patch.object(self.provider, "send", side_effect=send):
            code, output = self.now("--json")
        self.assertEqual(code, EXIT_OK)
        run_id = json.loads(output)["run"]["run_id"]
        args = cli.parse_args(["review", "--repo", str(self.repo), "--run", run_id, "--json"])
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            self.assertEqual(review_command.execute(args, self.config), EXIT_OK)
        data = json.loads(captured.getvalue())
        self.assertEqual(data["critique_findings"][0]["issue"], "unsupported_claim")
        self.assertEqual(data["critique_findings"][0]["action_id"], data["actions"][0]["action_id"])
        run = engine.Run.open(self.store(), run_id)
        self.assertIn("## Model critique", (run.directory / review.REPORT_FILE).read_text(encoding="utf-8"))

    def test_separate_review_preserves_no_changes_and_preflight_estimate(self):
        from dream import review
        from dream.commands import review as review_command

        self.authorize()
        provider = FakeProvider(lambda request: '{"observations": []}', name=PROVIDER)
        code, output = self.now("--json", provider=provider)
        self.assertEqual(code, EXIT_OK)
        data = json.loads(output)
        run_id = data["run"]["run_id"]
        expected = data["start"]["inventory"]["estimate"]
        args = cli.parse_args(["review", "--repo", str(self.repo), "--run", run_id, "--json"])
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            self.assertEqual(review_command.execute(args, self.config), EXIT_OK)
        report = json.loads(captured.getvalue())
        self.assertEqual(report["result"], review.NO_CHANGES_PROPOSED)
        actual = {row["phase"]: row for row in report["cost"]["phases"]}
        for row in expected["phases"]:
            self.assertEqual(actual[row["phase"]]["estimated_input_tokens"], row["input_tokens"])
        run = engine.Run.open(self.store(), run_id)
        saved = json.loads((run.directory / review.VALIDATION_FILE).read_text(encoding="utf-8"))
        self.assertEqual(saved["estimate"], expected)
        self.assertEqual(saved["result"], review.NO_CHANGES_PROPOSED)

    def test_text_output_has_the_short_result(self):
        self.authorize()

        code, out = self.now()

        self.assertEqual(code, EXIT_OK)
        lines = out.splitlines()
        # The estimated cost comes first.
        self.assertIn("Estimated cost", lines[0])
        run_id = next(line for line in lines if line.startswith("Run: ")).split(": ", 1)[1]
        self.assertIn(f"State: {engine.READY_FOR_REVIEW}", lines)
        self.assertTrue(any(line.startswith("Actual cost") for line in lines))
        self.assertIn(f"To review, run: {now_command.review_command(self.identity.root, run_id)}", lines)

    def test_failure_is_resumable(self):
        self.authorize()
        provider = FailingProvider(respond, name=PROVIDER)
        provider.fail_at = 2
        store = self.store()
        run = self.prepared_run(store)

        with self.assertRaises(ProviderError):
            self.run_now(run, provider)

        # The first result is a checkpoint. The run is not finished and it did not fail.
        self.assertEqual(provider.calls["send"], 2)
        self.assertEqual(run.state, engine.RUNNING)
        stored = phases.stored_results(run, phases.EXTRACT)
        self.assertEqual(len(stored), 1)
        done = next(iter(stored))
        self.assertEqual(run.request_state(done), engine.REQUEST_SUCCEEDED)

        # A new process continues the run. The command starts no second run.
        seen = []
        resumed = FakeProvider(lambda request: seen.append(request.request_id) or respond(request), name=PROVIDER)
        code, out = self.now("--json", provider=resumed)

        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["run"]["run_id"], run.run_id)
        self.assertTrue(data["start"]["resumed"])
        self.assertEqual(data["run"]["state"], engine.READY_FOR_REVIEW)
        self.assertEqual(len(store.list_runs()), 1)
        # A request with a stored result is not sent again. Each other request is sent one time.
        self.assertNotIn(done, seen)
        self.assertEqual(len(seen), len(set(seen)))
        rows = store.list_requests(run.run_id)
        self.assertEqual(sorted(seen), sorted(row["request_id"] for row in rows if row["request_id"] != done))
        self.assertEqual({row["state"] for row in rows}, {engine.REQUEST_SUCCEEDED})

    def test_no_change_makes_zero_calls(self):
        self.authorize()
        store = self.store()
        taken = snapshot.take(self.identity, self.config, store, self.home, orchestrator.versions)
        snapshot.save_watermarks(store, taken)

        code, out = self.now()

        self.assertEqual(code, EXIT_OK)
        self.assertIn("zero requests", out)
        self.assertNotIn("Run: ", out)
        self.assertEqual(self.total_calls(), 0)
        self.assertEqual(store.list_runs(), [])

        code, out = self.now("--json")
        self.assertEqual(json.loads(out)["result"], orchestrator.NO_NEW_INPUT)
        self.assertIsNone(json.loads(out)["run"])
        self.assertEqual(self.total_calls(), 0)

    def test_not_authorized_makes_zero_calls(self):
        with self.assertRaises(NotAuthorizedError) as caught:
            self.now()
        self.assertIn("dream authorize", str(caught.exception))
        self.assertEqual(self.total_calls(), 0)
        store = self.store()
        self.assertEqual(store.list_runs(), [])

        # The user revokes the authorization after the run is prepared: `run_now` sends nothing.
        self.authorize()
        run = self.prepared_run(store)
        self.assertTrue(policy.revoke(self.identity.clone_id))
        with self.assertRaises(NotAuthorizedError):
            self.run_now(run)
        self.assertEqual(self.total_calls(), 0)
        self.assertEqual(run.state, engine.PREPARED)
        self.assertIsNone(run.phase_state(phases.EXTRACT))

    def test_no_batch_method_called(self):
        self.authorize()

        code, _ = self.now()

        self.assertEqual(code, EXIT_OK)
        self.assertGreater(self.provider.calls["send"], 0)
        self.assertEqual(self.provider.standard_calls, self.provider.calls["send"])
        self.assertEqual(self.provider.batch_calls, 0)
        for method in BATCH_METHODS:
            self.assertEqual(self.provider.calls[method], 0, method)

        # The immediate mode refuses a run of the batch mode.
        self.write("memory/one.md", "---\ngist: one\n---\nFact one, changed.\n")
        store = self.store()
        options = orchestrator.Options(home=self.home, table=self.table, full_audit=True)
        batch = orchestrator.start(self.identity, self.config, store, self.provider, orchestrator.MODE_BATCH, options)
        before = dict(self.provider.calls)
        with self.assertRaises(UsageError):
            self.run_now(batch.run)
        self.assertEqual(self.provider.calls, before)
        self.assertEqual(batch.run.state, engine.PREPARED)

    def test_budget_error_stops_before_phase(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)

        # A ceiling of almost zero stops the run before the first phase.
        with self.assertRaises(BudgetError):
            self.run_now(run, config=make_config(max_cost=0.0000001))
        self.assertEqual(self.total_calls(), 0)
        self.assertEqual(run.state, engine.PREPARED)
        self.assertIsNone(run.phase_state(phases.EXTRACT))
        self.assertFalse(run.has_artifact(engine.requests_name(phases.EXTRACT)))

        # A ceiling that permits only the extract phase stops the run before the consolidate phase.
        # Each consolidate request goes to the stronger model, which has a price 10 times higher.
        ctx = phases.PhaseContext(self.config, PROVIDER, pricing.MODE_STANDARD, self.table)
        extract = phases.estimate_run(run, ctx).phase(phases.EXTRACT).estimate
        tight = dataclasses.replace(
            make_config(max_cost=extract.amount), escalation=Escalation(high_risk_actions=("remember",))
        )
        with self.assertRaises(BudgetError) as caught:
            self.run_now(run, config=tight)
        self.assertIn("cost ceiling", str(caught.exception))
        self.assertEqual(self.provider.calls["send"], extract.requests)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_PARSED)
        self.assertIsNone(run.phase_state(phases.CONSOLIDATE))
        self.assertFalse(run.has_artifact(engine.requests_name(phases.CONSOLIDATE)))
        self.assertEqual(run.state, engine.RUNNING)

        # With a higher ceiling the run continues. The extract requests are not sent again.
        result = self.run_now(run)
        self.assertEqual(result.state, engine.READY_FOR_REVIEW)
        self.assertEqual(result.requests_sent, self.provider.calls["send"] - extract.requests)
        self.assertGreater(result.requests_sent, 0)

    def test_authorize_command_writes_policy(self):
        def call(*options):
            args = cli.parse_args(["authorize", "--repo", str(self.repo), *options])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = authorize_command.execute(args, self.config)
            return code, out.getvalue()

        self.assertIsNone(policy.find(self.identity.clone_id))

        # A dry run shows the data and writes nothing.
        code, out = call("--provider", PROVIDER, "--classification", "work", "--dry-run")
        self.assertEqual(code, EXIT_OK)
        self.assertIn(PROVIDER, out)
        self.assertFalse(policy.policy_path().exists())

        code, out = call("--provider", PROVIDER, "--classification", "work")
        self.assertEqual(code, EXIT_OK)
        # The output shows what will be sent to which provider.
        self.assertIn(f"Provider that gets the data: {PROVIDER}", out)
        self.assertIn("repository_memory", out)
        self.assertIn("Session transcripts of the agents: not permitted", out)
        self.assertTrue(policy.policy_path().is_file())
        entry = policy.find(self.identity.clone_id)
        self.assertEqual(entry.providers, (PROVIDER,))
        self.assertEqual(entry.classification, "work")
        self.assertEqual(entry.sources, ())
        self.assertEqual(policy.check(self.identity, PROVIDER), entry)

        # With --json the output is the entry.
        code, out = call("--provider", "anthropic", "--classification", "public", "--allow-transcripts", "--json")
        self.assertEqual(code, EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["clone_id"], self.identity.clone_id)
        self.assertEqual(data["providers"], ["anthropic"])
        self.assertEqual(data["classification"], "public")
        self.assertEqual(data["sources"], [policy.SOURCE_TRANSCRIPTS])
        self.assertEqual(dataclasses.asdict(policy.find(self.identity.clone_id))["providers"], ("anthropic",))

        # The classification is necessary. Without it the command writes nothing new.
        with self.assertRaises(UsageError):
            call("--provider", PROVIDER)
        self.assertEqual(policy.find(self.identity.clone_id).providers, ("anthropic",))

        code, out = call("--revoke")
        self.assertEqual(code, EXIT_OK)
        self.assertIn("removed", out)
        self.assertIsNone(policy.find(self.identity.clone_id))
        with self.assertRaises(NotAuthorizedError):
            policy.check(self.identity, "anthropic")

    # ----- more tests

    def test_request_limit_stops_the_run(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)

        with self.assertRaises(sync_runner.RequestLimitError) as caught:
            self.run_now(run, config=make_config(max_batch_requests=1))

        self.assertIn("max_batch_requests", str(caught.exception))
        self.assertEqual(self.total_calls(), 0)
        self.assertGreater(len(store.list_requests(run.run_id)), 1)
        # With the default limit the run continues.
        self.assertEqual(self.run_now(run).state, engine.READY_FOR_REVIEW)

    def test_failed_phase_fails_the_run(self):
        self.authorize()
        store = self.store()
        run = self.prepared_run(store)
        provider = FakeProvider(lambda request: "this is not JSON", name=PROVIDER)

        with self.assertRaises(DreamError) as caught:
            self.run_now(run, provider)

        self.assertIn("failed", str(caught.exception))
        self.assertEqual(run.state, engine.FAILED)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_FAILED)
        self.assertIsNone(run.phase_state(phases.CONSOLIDATE))
        self.assertEqual(provider.batch_calls, 0)

    def test_get_provider(self):
        with self.assertRaises(UsageError):
            provider_select.get_provider(Config())
        with self.assertRaises(UsageError):
            provider_select.get_provider(Config(models=Models(provider="no-such-provider")))
        for name in ("openai", "anthropic"):
            with self.subTest(provider=name):
                found = provider_select.get_provider(Config(models=Models(provider=name)))
                self.assertEqual(found.name, name)
        # A provider whose module does not exist gives a usage error.
        with mock.patch.object(provider_select.importlib, "import_module") as load:
            load.side_effect = ModuleNotFoundError(name="dream.providers.openai")
            with self.assertRaises(UsageError):
                provider_select.get_provider(Config(models=Models(provider="openai")))


if __name__ == "__main__":
    unittest.main()
