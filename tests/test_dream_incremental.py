"""End-to-end tests of the incremental dream: the watermarks and the cost of an unchanged repository.

Run me when: I change how or when the watermarks move (src/dream/engine.py,
src/dream/orchestrator.py or src/dream/snapshot.py).

No test uses the network or a model. The provider is the fake provider with the name of a
real provider, because the policy accepts only the real names. Each test uses a temporary
repository, a temporary home and temporary state and configuration directories.
"""
import dataclasses
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import batch_runner, contracts, engine, orchestrator, phases, policy, pricing, repo_identity
from dream import snapshot, sync_runner
from dream.config import Apply, Budget, Config, Limits, Models
from dream.errors import DreamError
from dream.providers.base import ProviderError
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


def make_config():
    return Config(
        models=Models(provider=PROVIDER, extraction=SMALL, consolidation=LARGE),
        budget=Budget(max_cost_usd=100.0),
        limits=Limits(max_input_tokens=20000, max_output_tokens=500),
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


def locators(data):
    """Return all values of the key ``locator`` in JSON data."""
    found = set()
    if isinstance(data, dict):
        for key, value in data.items():
            if key == "locator" and isinstance(value, str):
                found.add(value)
            else:
                found |= locators(value)
    elif isinstance(data, list):
        for item in data:
            found |= locators(item)
    return found


class IncrementalTests(unittest.TestCase):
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
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.write("README.md", "# Synthetic project\n")
        self.write("memory/one.md", "---\ngist: one\n---\nFact one.\n")
        self.write("memory/deep/two.md", "---\ngist: two\n---\nFact two.\n")
        self.write("memory/three.md", "---\ngist: three\n---\nFact three.\n")
        self.git("add", "-A")
        self.git(*COMMIT_OPTIONS, "commit", "-q", "-m", "first commit")
        table_path = self.tmp / "pricing.toml"
        table_path.write_text(PRICE_TABLE, encoding="utf-8")
        self.table = pricing.load_table(table_path)
        self.identity = repo_identity.resolve(self.repo)
        self.config = make_config()
        policy.authorize(self.identity, PROVIDER, "personal")
        self.store = StateStore()
        self.addCleanup(self.store.close)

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

    def provider(self, seen=None):
        def answer(request):
            if seen is not None:
                seen.append(request)
            return respond(request)

        return FakeProvider(answer, name=PROVIDER)

    def start(self, provider, mode=orchestrator.MODE_NOW, **options):
        values = {"home": self.home, "table": self.table, **options}
        return orchestrator.start(
            self.identity, self.config, self.store, provider, mode, orchestrator.Options(**values)
        )

    def run_now(self, run, provider):
        return sync_runner.run_now(run, provider, self.config, identity=self.identity, table=self.table)

    def dream(self, provider):
        """Run one complete dream in the immediate mode. Return the start result and the run result."""
        started = self.start(provider)
        self.assertEqual(started.result, orchestrator.STARTED, started.message)
        result = self.run_now(started.run, provider)
        self.assertEqual(result.state, engine.READY_FOR_REVIEW)
        return started, result

    def marks(self):
        return self.store.list_watermarks(self.identity.clone_id)

    def mark_run_ids(self):
        rows = self.store._all(
            "SELECT source, run_id FROM watermarks WHERE clone_id = ?", (self.identity.clone_id,)
        )
        return {row["source"]: row["run_id"] for row in rows}

    @staticmethod
    def total(provider):
        return sum(provider.calls.values())

    # ----- required tests

    def test_second_run_with_no_change_makes_zero_calls(self):
        first = self.provider()
        started, _ = self.dream(first)
        self.assertGreater(first.calls["send"], 0)
        self.assertIn(snapshot.SNAPSHOT_SOURCE, self.marks())

        # The second dream in each mode stops before any paid work.
        for mode in orchestrator.MODES:
            with self.subTest(mode=mode):
                second = self.provider()
                again = self.start(second, mode)
                self.assertEqual(again.result, orchestrator.NO_NEW_INPUT)
                self.assertEqual(again.requests, 0)
                self.assertIsNone(again.run)
                self.assertEqual(self.total(second), 0)
        self.assertEqual([row["run_id"] for row in self.store.list_runs()], [started.run_id])

        # A dry run agrees: a real run makes zero requests.
        dry = self.start(self.provider(), dry_run=True)
        self.assertFalse(dry.inventory.has_relevant_change)
        self.assertEqual(dry.inventory.records_in_scope, 0)

    def test_only_selected_guides_return_on_git_change(self):
        self.config = dataclasses.replace(self.config, apply=Apply(("README.md",)))
        self.write("docs/other.md", "# Other\n")
        self.dream(self.provider())
        self.assertEqual(self.start(self.provider()).result, orchestrator.NO_NEW_INPUT)
        self.write("server.py", "# Implementation is local.\n")
        self.git("add", "server.py")
        self.git(*COMMIT_OPTIONS, "commit", "-q", "-m", "Migrate server")
        self.identity = repo_identity.resolve(self.repo)
        started, _ = self.dream(self.provider())
        self.assertEqual(locators(started.run.read_artifact(engine.CHUNKS)), {"README.md", self.identity.head})
        self.assertEqual(self.start(self.provider()).result, orchestrator.NO_NEW_INPUT)

    def test_one_changed_source_sends_only_its_delta(self):
        started, _ = self.dream(self.provider())
        first_locators = locators(started.run.read_artifact(engine.CHUNKS))
        self.assertIn("memory/one.md", first_locators)
        self.assertIn("memory/three.md", first_locators)

        self.write("memory/one.md", "---\ngist: one\n---\nFact one, now changed.\n")
        seen = []
        provider = self.provider(seen)
        again = self.start(provider)

        self.assertEqual(again.result, orchestrator.STARTED)
        self.assertEqual(again.inventory.changed_versions, ())
        self.assertEqual(again.inventory.records_in_scope, 1)
        self.assertEqual(locators(again.run.read_artifact(engine.CHUNKS)), {"memory/one.md"})

        result = self.run_now(again.run, provider)
        self.assertEqual(result.state, engine.READY_FOR_REVIEW)
        extract = [request for request in seen if request.request_id.startswith(phases.EXTRACT)]
        self.assertEqual(len(extract), 1)
        self.assertIn("Fact one, now changed.", extract[0].user)
        for text in ("Fact two.", "Fact three.", "# Synthetic project"):
            self.assertFalse(any(text in request.user for request in seen), text)

        # The watermarks now hold the change. A third dream makes zero calls.
        third = self.provider()
        self.assertEqual(self.start(third).result, orchestrator.NO_NEW_INPUT)
        self.assertEqual(self.total(third), 0)

    def test_watermark_advances_only_after_results_are_stored(self):
        provider = FailingProvider(respond, name=PROVIDER)
        started = self.start(provider)
        run = started.run
        self.assertEqual(self.marks(), {})
        last = run.phases()[-1]

        # The first consolidate request fails. The extract phase is parsed, the run is not finished.
        provider.fail_at = provider_extract_count(run) + 1
        with self.assertRaises(ProviderError):
            self.run_now(run, provider)
        self.assertEqual(run.phase_state(phases.EXTRACT), engine.PHASE_PARSED)
        self.assertNotEqual(run.phase_state(last), engine.PHASE_PARSED)
        self.assertEqual(self.marks(), {})

        # Record what was stored at the moment the watermarks moved.
        seen = []
        original = engine.Run.save_watermarks

        def spy(this):
            seen.append(
                {
                    "results": this.has_artifact(engine.results_name(last)),
                    "upstream": [this.phase_state(p) for p in this.phases()[:-1]],
                    "marks": dict(self.marks()),
                }
            )
            return original(this)

        with mock.patch.object(engine.Run, "save_watermarks", spy):
            result = self.run_now(run, provider)

        self.assertEqual(result.state, engine.READY_FOR_REVIEW)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0]["results"])
        self.assertEqual(seen[0]["upstream"], [engine.PHASE_PARSED] * (len(run.phases()) - 1))
        self.assertEqual(seen[0]["marks"], {})
        marks = self.marks()
        self.assertIn(snapshot.SNAPSHOT_SOURCE, marks)
        self.assertEqual(set(self.mark_run_ids().values()), {run.run_id})
        # The saved watermarks are the watermarks of the snapshot of the run.
        stored = run.read_artifact(engine.SNAPSHOT)
        saved = json.loads(marks[snapshot.SNAPSHOT_SOURCE])
        self.assertEqual(saved["versions"], stored["versions"])
        self.assertEqual(saved["files"], stored["files"])
        for source, value in stored["watermarks"].items():
            self.assertEqual(marks[source], value)
        taken = snapshot.take(self.identity, self.config, self.store, self.home, orchestrator.versions)
        self.assertFalse(taken.has_relevant_change)

    def test_failed_run_does_not_advance_watermark(self):
        # The model gives text that is not JSON: the first phase fails and the run fails.
        broken = FakeProvider(lambda request: "this is not JSON", name=PROVIDER)
        started = self.start(broken)
        with self.assertRaises(DreamError):
            self.run_now(started.run, broken)
        self.assertEqual(started.run.state, engine.FAILED)
        self.assertEqual(self.marks(), {})

        # A batch run that is cancelled does not move a watermark.
        holder = self.provider()
        holder.hold_all = True
        batch = self.start(holder, orchestrator.MODE_BATCH)
        self.assertEqual(batch.result, orchestrator.STARTED)
        batch_runner.advance(batch.run, holder, self.config, identity=self.identity, table=self.table, poll=False)
        cancelled = batch_runner.cancel(batch.run, holder, self.config, table=self.table)
        self.assertEqual(cancelled.state, engine.CANCELLED)
        self.assertEqual(self.marks(), {})

        # The next dream is not skipped: it sends the same input again.
        provider = self.provider()
        again = self.start(provider)
        self.assertEqual(again.result, orchestrator.STARTED)
        self.assertEqual(again.inventory.records_in_scope, again.inventory.records_found)
        self.run_now(again.run, provider)
        self.assertGreater(provider.calls["send"], 0)
        self.assertIn(snapshot.SNAPSHOT_SOURCE, self.marks())

    def test_contract_change_invalidates(self):
        first, _ = self.dream(self.provider())
        records_found = first.inventory.records_found

        # The output schemas change: a dry run shows that all records are in scope again.
        changed = contracts.contract_version() + "-changed"
        with mock.patch.object(contracts, "contract_version", return_value=changed):
            dry = self.start(self.provider(), dry_run=True)
        self.assertIn("output_schemas", dry.inventory.changed_versions)
        self.assertTrue(dry.inventory.has_relevant_change)
        self.assertEqual(dry.inventory.records_in_scope, records_found)

        # The prompt version changes: the run is not skipped and all records are sent.
        original = contracts.prompt_version
        provider = self.provider()
        with mock.patch.object(contracts, "prompt_version", side_effect=lambda phase: original(phase) + 1):
            again = self.start(provider)
        self.assertEqual(again.result, orchestrator.STARTED)
        self.assertIn("prompts", again.inventory.changed_versions)
        self.assertEqual(again.inventory.records_in_scope, records_found)
        self.assertGreater(again.requests, 0)

    def test_pending_review_is_not_billed_again(self):
        first = self.provider()
        started, result = self.dream(first)
        sent = first.calls["send"]
        self.assertEqual(result.requests_sent, sent)
        run = started.run
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        costs = self.store.list_costs(run.run_id)

        # The user did not review the run. A new dream in each mode sends nothing.
        for mode in orchestrator.MODES:
            with self.subTest(mode=mode):
                provider = self.provider()
                again = self.start(provider, mode)
                self.assertEqual(again.result, orchestrator.NO_NEW_INPUT)
                self.assertEqual(self.total(provider), 0)

        # The same run, continued, sends nothing and adds no cost.
        provider = self.provider()
        again = self.run_now(run, provider)
        self.assertEqual(again.requests_sent, 0)
        self.assertEqual(self.total(provider), 0)
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.assertEqual(self.store.list_costs(run.run_id), costs)
        self.assertEqual(len(self.store.list_runs()), 1)

    # ----- more tests

    def test_full_audit_after_a_dream_sends_the_same_requests(self):
        first, _ = self.dream(self.provider())

        # Without a change the next dream is skipped. A full audit is not skipped.
        self.assertEqual(self.start(self.provider()).result, orchestrator.NO_NEW_INPUT)
        provider = self.provider()
        audit = self.start(provider, full_audit=True)
        self.assertEqual(audit.result, orchestrator.STARTED)
        self.run_now(audit.run, provider)
        for phase in first.run.phases():
            with self.subTest(phase=phase):
                before = first.run.read_artifact(engine.requests_name(phase))["requests"]
                after = audit.run.read_artifact(engine.requests_name(phase))["requests"]
                self.assertGreater(len(before), 0)
                self.assertEqual(before, after)

    def test_run_without_orchestrator_snapshot_saves_nothing(self):
        run = engine.Run.create(
            self.store, clone_id=self.identity.clone_id, mode="now", snapshot={"head": "x"}, chunks=[]
        )
        self.assertFalse(run.save_watermarks())
        self.assertEqual(self.marks(), {})


def provider_extract_count(run):
    """Return the number of extract requests of a run: one for each chunk."""
    return len(run.read_artifact(engine.CHUNKS))


if __name__ == "__main__":
    unittest.main()
