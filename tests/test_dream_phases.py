"""Tests for the phase logic and the escalation routing.

Run me when: I change src/dream/phases.py or src/dream/routing.py.

No test uses the network or a model. The fake provider gives the results.
The state directory and the price table are in a temporary directory.
"""
import dataclasses
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import budget, engine, phases, pricing, routing, state
from dream import prepare as prep
from dream import request_builder as rb
from dream.config import Budget, Config, Escalation, Limits, Models
from dream.errors import BudgetError, DreamError
from dream.providers.base import (
    RESULT_EXPIRED,
    RESULT_FAILED,
    RESULT_SUCCEEDED,
    ModelResult,
)
from dream.providers.fake import FakeProvider
from dream.records import Record

SMALL = "fake-small"
LARGE = "fake-large"
EVIDENCE = re.compile(r"^<<<EVIDENCE (E-[0-9a-f]{16})>>>$", re.MULTILINE)

PRICE_TABLE = """\
version = 1
unit_tokens = 1000000

[fake."fake-small"]
currency = "USD"
date = "2026-01-01"
source = "https://example.invalid/prices"

[[fake."fake-small".tiers]]
standard_input = 1.0
standard_output = 2.0
batch_input = 0.5
batch_output = 1.0

[fake."fake-large"]
currency = "USD"
date = "2026-01-02"
source = "https://example.invalid/prices"

[[fake."fake-large".tiers]]
standard_input = 10.0
standard_output = 20.0
batch_input = 5.0
batch_output = 10.0
"""


def make_config(small=SMALL, large=LARGE, max_cost=100.0, max_retries=2, **escalation):
    return Config(
        models=Models(provider="fake", extraction=small, consolidation=large),
        budget=Budget(max_cost_usd=max_cost),
        limits=Limits(max_input_tokens=20000, max_output_tokens=500, max_retries=max_retries),
        escalation=Escalation(**escalation),
    )


def record(content, locator, source, trust):
    return Record.create(source=source, trust=trust, clone_id="clone-a", locator=locator, content=content)


def sample_records():
    return [
        record("Run the gate before each commit.\n", "memory/gate.md", "repository_memory", "shared_memory"),
        record("user: run the gate\nagent: the gate is ok\n", "session-1", "claude_code", "transcript"),
        record("user: the tests use unittest\n", "session-2", "codex", "transcript"),
        record("The tool has no dependency.\n", "docs/design.md", "documents", "instructions"),
    ]


def candidate(operation, evidence_ids, statement="A fact."):
    return {
        "operation": operation,
        "statement": statement,
        "evidence_ids": list(evidence_ids),
        "confidence": 0.8,
        "uncertainty": "",
    }


def action(evidence_ids, target="memory/gate.md"):
    return {
        "operation": "remember",
        "kind": "modify",
        "target": target,
        "new_target": "",
        "content": "New text.\n",
        "rationale": "The evidence shows it.",
        "evidence_ids": list(evidence_ids),
        "risk": "low",
        "confidence": 0.8,
        "depends_on": [],
        "conflicts_needing_human": [],
    }


def respond(request):
    """Give a valid output for each phase. The fake provider calls this function."""
    phase = request.request_id.split("-")[0]
    ids = EVIDENCE.findall(request.user)
    if phase == "extract":
        return json.dumps({"observations": [candidate("remember", [item], f"Fact of {item}.") for item in ids]})
    if phase == "consolidate":
        found = sorted(set(re.findall(r"E-[0-9a-f]{16}", request.user)))
        return json.dumps({"actions": [action(found[:1])]})
    return json.dumps({"findings": []})


class PhaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        patch = mock.patch.dict(
            os.environ,
            {"DREAM_STATE_DIR": str(root / "state"), "DREAM_CONFIG_DIR": str(root / "config")},
        )
        patch.start()
        self.addCleanup(patch.stop)
        table_path = root / "pricing.toml"
        table_path.write_text(PRICE_TABLE, encoding="utf-8")
        self.table = pricing.load_table(table_path)
        self.store = state.StateStore()
        self.addCleanup(self.store.close)
        self.provider = FakeProvider(respond)

    # ----- helpers

    def ctx(self, config=None, mode=pricing.MODE_STANDARD):
        return phases.PhaseContext(config or make_config(), "fake", mode, self.table)

    def new_run(self, config=None, records=None, run_phases=engine.PHASES):
        chunks, _ = prep.prepare(records or sample_records(), config or make_config())
        run = engine.Run.create(
            self.store,
            clone_id="clone-a",
            mode="now",
            provider="fake",
            snapshot={"records": len(chunks)},
            chunks=[chunk.to_dict() for chunk in chunks],
            phases=run_phases,
        )
        return run, chunks

    def send(self, requests):
        return [self.provider.send(request) for request in requests]

    def do_phase(self, run, phase, ctx):
        requests = getattr(phases, f"plan_{phase}")(run, ctx)
        if requests:
            phases.accept_results(run, phase, self.send(requests), ctx)
        return requests

    def good(self, request):
        return ModelResult(
            request.request_id, RESULT_SUCCEEDED, text=respond(request), input_tokens=300, output_tokens=60
        )

    def bad(self, request, retryable):
        return ModelResult(
            request.request_id, RESULT_FAILED, input_tokens=300, error="the provider failed", retryable=retryable
        )

    def row(self, run, request):
        return self.store.get_request(run.run_id, request.request_id)

    # ----- required tests

    def test_extract_one_request_per_chunk(self):
        config = make_config()
        run, chunks = self.new_run(config)
        self.assertEqual(len(chunks), 4)

        requests = phases.plan_extract(run, self.ctx(config))

        self.assertEqual(len(requests), len(chunks))
        expected = rb.extract_requests(chunks, SMALL, config)
        self.assertEqual(requests, expected)
        self.assertEqual(len({request.request_id for request in requests}), len(chunks))
        for request, chunk in zip(requests, chunks):
            self.assertEqual(EVIDENCE.findall(request.user), list(chunk.evidence_ids))
            self.assertEqual(request.model, SMALL)
        # The requests are stored: a new process reads the same requests.
        again = engine.Run.open(self.store, run.run_id)
        self.assertEqual(phases.load_requests(again, "extract"), requests)
        meta = phases.request_meta(again, "extract")
        self.assertEqual([meta[r.request_id]["chunk_id"] for r in requests], [c.chunk_id for c in chunks])
        rows = self.store.list_requests(run.run_id, "extract")
        self.assertEqual([row["request_id"] for row in rows], [request.request_id for request in requests])
        self.assertEqual({row["state"] for row in rows}, {engine.REQUEST_PENDING})
        self.assertEqual(run.phase_state("extract"), engine.PHASE_PENDING)
        self.assertFalse(phases.phase_complete(run, "extract"))
        self.assertEqual(phases.pending_requests(run, "extract"), requests)
        self.assertEqual(run.next_step().action, engine.ACTION_SUBMIT)

    def test_escalation_by_criteria(self):
        known = frozenset({"E-" + "a" * 16, "E-" + "b" * 16})
        first, second = sorted(known)
        config = make_config(max_candidates_per_request=3, high_risk_actions=("forget",))

        def group(*candidates):
            return routing.CandidateGroup(tuple(candidates), known)

        plain = group(candidate("remember", [first]), candidate("consolidate", [second]))
        self.assertFalse(routing.needs_stronger_model(plain, config))
        self.assertEqual(routing.escalation_reasons(plain, config), ())
        self.assertEqual(routing.model_for_group(plain, config), SMALL)

        cases = {
            routing.REASON_CONFLICT: group(candidate("reconcile", [first, second])),
            routing.REASON_MISSING_EVIDENCE: group(candidate("remember", ["E-" + "c" * 16])),
            routing.REASON_SIZE: group(*(candidate("remember", [first], f"Fact {n}.") for n in range(4))),
            routing.REASON_HIGH_RISK: group(candidate("forget", [first])),
        }
        for reason, item in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(routing.escalation_reasons(item, config), (reason,))
                self.assertTrue(routing.needs_stronger_model(item, config))
                self.assertEqual(routing.model_for_group(item, config), LARGE)
                # The function is deterministic.
                self.assertTrue(routing.needs_stronger_model(item, config))

        # Other forms of the criteria.
        opposite = group(candidate("promote", [first]), candidate("demote", [first]))
        self.assertEqual(routing.escalation_reasons(opposite, config), (routing.REASON_CONFLICT,))
        no_ids = group(candidate("remember", []))
        self.assertEqual(routing.escalation_reasons(no_ids, config), (routing.REASON_MISSING_EVIDENCE,))
        at_limit = group(*(candidate("remember", [first], f"Fact {n}.") for n in range(3)))
        self.assertFalse(routing.needs_stronger_model(at_limit, config))
        # A plain list of candidates is also a group. The tool does not know the identifiers then.
        self.assertFalse(routing.needs_stronger_model([candidate("remember", ["E-" + "c" * 16])], config))
        self.assertTrue(routing.needs_stronger_model([candidate("forget", [first])], config))

        # The configuration can turn off the conflict and the missing-evidence criteria.
        relaxed = make_config(
            max_candidates_per_request=3, high_risk_actions=("forget",), on_conflict=False, on_missing_evidence=False
        )
        self.assertFalse(routing.needs_stronger_model(cases[routing.REASON_CONFLICT], relaxed))
        self.assertFalse(routing.needs_stronger_model(cases[routing.REASON_MISSING_EVIDENCE], relaxed))
        self.assertTrue(routing.needs_stronger_model(cases[routing.REASON_SIZE], relaxed))

        # In a run: only the group that meets a criterion gets the stronger model.
        run, chunks = self.new_run(config)
        ctx = self.ctx(config)
        requests = phases.plan_extract(run, ctx)
        risky = requests[1].request_id
        results = []
        for request in requests:
            ids = EVIDENCE.findall(request.user)
            operation = "forget" if request.request_id == risky else "remember"
            text = json.dumps({"observations": [candidate(operation, ids)]})
            results.append(ModelResult(request.request_id, RESULT_SUCCEEDED, text=text, input_tokens=10))
        phases.accept_results(run, "extract", results, ctx)
        planned = phases.plan_consolidate(run, ctx)
        self.assertEqual(len(planned), 4)
        meta = phases.request_meta(run, "consolidate")
        strong = [request for request in planned if request.model == LARGE]
        self.assertEqual(len(strong), 1)
        self.assertEqual(meta[strong[0].request_id]["escalation_reasons"], [routing.REASON_HIGH_RISK])
        self.assertIn('"operation":"forget"', strong[0].user)
        for request in planned:
            if request.model == SMALL:
                self.assertEqual(meta[request.request_id]["escalation_reasons"], [])
                self.assertFalse(meta[request.request_id]["stronger_model"])

    def test_same_model_for_all_phases(self):
        config = make_config(small=SMALL, large=SMALL, max_candidates_per_request=1)
        self.assertTrue(routing.same_model_for_all_phases(config))
        self.assertEqual(routing.models_of(config), (SMALL,))
        risky = [candidate("forget", []), candidate("reconcile", ["E-" + "c" * 16])]
        # The group meets all four criteria, and there is no stronger model.
        self.assertEqual(len(routing.escalation_reasons(routing.CandidateGroup(tuple(risky), frozenset()), config)), 4)
        self.assertFalse(routing.needs_stronger_model(routing.CandidateGroup(tuple(risky), frozenset()), config))
        self.assertEqual(routing.model_for_group(risky, config), SMALL)

        def risky_respond(request):
            if request.request_id.startswith("extract-"):
                ids = EVIDENCE.findall(request.user)
                return json.dumps({"observations": [candidate("forget", ids), candidate("reconcile", ids)]})
            return respond(request)

        self.provider = FakeProvider(risky_respond)
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        models = set()
        for phase in engine.PHASES:
            requests = self.do_phase(run, phase, ctx)
            self.assertTrue(requests)
            models.update(request.model for request in requests)
            self.assertEqual(run.phase_state(phase), engine.PHASE_PARSED)
        self.assertEqual(models, {SMALL})
        meta = phases.request_meta(run, "consolidate")
        self.assertTrue(all(item["escalation_reasons"] for item in meta.values()))
        self.assertFalse(any(item["stronger_model"] for item in meta.values()))

    def test_budget_checked_before_each_phase(self):
        config = make_config()
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        seen = []
        real_check = budget.check

        def spy(store, run_id, estimate, ceiling):
            # Record what was stored at the time of the check.
            states = {phase: run.phase_state(phase) for phase in engine.PHASES}
            seen.append((estimate, ceiling, states, self.provider.standard_calls))
            return real_check(store, run_id, estimate, ceiling)

        counts = {}
        with mock.patch.object(budget, "check", side_effect=spy):
            for phase in engine.PHASES:
                before = len(seen)
                calls_before = self.provider.standard_calls
                requests = getattr(phases, f"plan_{phase}")(run, ctx)
                self.assertEqual(len(seen), before + 1, phase)
                estimate, ceiling, states, calls = seen[-1]
                # The check has the estimate of the whole phase, and it is before the store and the send.
                self.assertEqual(estimate.requests, len(requests))
                self.assertEqual(estimate, phases.estimate_requests(requests, ctx))
                self.assertGreater(estimate.amount, 0)
                self.assertEqual(ceiling, config.budget.max_cost_usd)
                self.assertIsNone(states[phase])
                self.assertEqual(calls, calls_before)
                counts[phase] = len(requests)
                phases.accept_results(run, phase, self.send(requests), ctx)
        self.assertEqual(len(seen), 3)
        costs = {row["phase"]: row for row in self.store.list_costs(run.run_id)}
        self.assertEqual(set(costs), set(engine.PHASES))
        for phase in engine.PHASES:
            self.assertGreater(costs[phase]["estimated"], 0)
            self.assertGreater(costs[phase]["actual"], 0)
            self.assertLessEqual(costs[phase]["actual"], costs[phase]["estimated"])

        # A ceiling that is too low stops the first phase. Nothing is stored and nothing is sent.
        low = make_config(max_cost=0.000001)
        run2, _ = self.new_run(low)
        calls = self.provider.standard_calls
        with self.assertRaises(BudgetError):
            phases.plan_extract(run2, self.ctx(low))
        self.assertIsNone(run2.phase_state("extract"))
        self.assertFalse(run2.has_artifact(engine.requests_name("extract")))
        self.assertEqual(self.store.list_requests(run2.run_id), [])
        self.assertEqual(self.provider.standard_calls, calls)

        # The check of a later phase counts the actual cost of the earlier phases.
        run3, _ = self.new_run(config)
        self.do_phase(run3, "extract", ctx)
        spent = budget.spent(self.store, run3.run_id)
        self.assertGreater(spent, 0)
        tight = self.ctx(make_config(max_cost=spent * 1.01))
        with self.assertRaises(BudgetError):
            phases.plan_consolidate(run3, tight)
        self.assertIsNone(run3.phase_state("consolidate"))
        self.assertTrue(phases.plan_consolidate(run3, ctx))

        # A model with no price stops the phase.
        unknown = make_config(small="model-with-no-price")
        run4, _ = self.new_run(unknown)
        with self.assertRaises(BudgetError):
            phases.plan_extract(run4, self.ctx(unknown))
        self.assertIsNone(run4.phase_state("extract"))

    def test_critique_is_optional(self):
        config = make_config()
        ctx = self.ctx(config)

        # Off: the run has no critique phase.
        run, _ = self.new_run(config, run_phases=("extract", "consolidate"))
        self.assertFalse(phases.critique_enabled(run))
        first = phases.estimate_run(run, ctx)
        self.assertEqual([item.phase for item in first.phases], ["extract", "consolidate"])
        self.do_phase(run, "extract", ctx)
        self.do_phase(run, "consolidate", ctx)
        calls = self.provider.standard_calls
        with mock.patch.object(budget, "check") as check:
            self.assertEqual(phases.plan_critique(run, ctx), [])
        check.assert_not_called()
        self.assertEqual(self.provider.standard_calls, calls)
        self.assertIsNone(run.phase_state("critique"))
        self.assertFalse(run.has_artifact(engine.requests_name("critique")))
        self.assertEqual(self.store.list_requests(run.run_id, "critique"), [])
        self.assertEqual(run.next_step().action, engine.ACTION_VALIDATE)

        # On: the first estimate, before any phase is planned, includes the critique phase.
        run_on, _ = self.new_run(config)
        self.assertTrue(phases.critique_enabled(run_on))
        estimate = phases.estimate_run(run_on, ctx)
        self.assertEqual([item.phase for item in estimate.phases], list(engine.PHASES))
        critique = estimate.phase("critique")
        self.assertTrue(critique.projected)
        self.assertEqual(critique.estimate.requests, 1)
        self.assertGreater(critique.estimate.amount, 0)
        self.assertAlmostEqual(estimate.amount, first.amount + critique.estimate.amount)
        self.assertFalse(estimate.phase("extract").projected)
        self.assertEqual(estimate.phase("extract").estimate, first.phase("extract").estimate)
        self.assertIn("critique", "\n".join(estimate.report_lines()))
        # The estimate stored nothing.
        self.assertIsNone(run_on.phase_state("extract"))
        self.assertEqual(self.store.list_costs(run_on.run_id), [])

        self.do_phase(run_on, "extract", ctx)
        with self.assertRaises(DreamError):
            phases.plan_critique(run_on, ctx)  # the consolidate phase is not parsed
        self.do_phase(run_on, "consolidate", ctx)
        requests = phases.plan_critique(run_on, ctx)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].model, LARGE)
        self.assertIn('"action_index":0', requests[0].user)
        # The projection was not lower than the estimate of the real request.
        self.assertGreaterEqual(critique.estimate.amount, phases.estimate_requests(requests, ctx).amount)
        accepted = phases.accept_results(run_on, "critique", self.send(requests), ctx)
        self.assertTrue(accepted.complete)
        self.assertEqual(run_on.phase_state("critique"), engine.PHASE_PARSED)
        self.assertEqual(run_on.next_step().action, engine.ACTION_VALIDATE)

    def test_retry_only_failed_retryable(self):
        config = make_config(max_retries=2)
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        ok, retry, final, invalid = phases.plan_extract(run, ctx)
        results = [
            self.good(ok),
            self.bad(retry, retryable=True),
            self.bad(final, retryable=False),
            ModelResult(invalid.request_id, RESULT_SUCCEEDED, text="{}", input_tokens=300, output_tokens=5),
        ]
        accepted = phases.accept_results(run, "extract", results, ctx)
        self.assertEqual(accepted.succeeded, (ok.request_id,))
        self.assertEqual(set(accepted.failed), {retry.request_id, final.request_id, invalid.request_id})
        self.assertEqual(accepted.retryable, (retry.request_id,))
        self.assertFalse(accepted.complete)
        self.assertFalse(phases.phase_complete(run, "extract"))
        self.assertEqual(run.phase_state("extract"), engine.PHASE_RESULTS_STORED)

        with mock.patch.object(budget, "check", wraps=budget.check) as check:
            again = phases.retry_set(run, "extract", ctx)
        self.assertEqual(again, [retry])
        # The cost ceiling is checked for the retry set, and only for it.
        check.assert_called_once()
        estimate = check.call_args.args[2]
        self.assertEqual(estimate.requests, 1)
        self.assertEqual(estimate, phases.estimate_requests([retry], ctx))
        # The retry set changed no state.
        self.assertEqual(self.row(run, retry)["state"], engine.REQUEST_FAILED)

        # A retry that the ceiling does not permit raises before a call.
        spent = budget.spent(self.store, run.run_id)
        with self.assertRaises(BudgetError):
            phases.retry_set(run, "extract", self.ctx(make_config(max_cost=spent)))

        # An expired request can be sent again also.
        cost_before = budget.spent(self.store, run.run_id)
        phases.mark_sent(run, "extract", [retry.request_id])
        self.assertEqual(self.row(run, retry)["state"], engine.REQUEST_SUBMITTED)
        self.assertEqual(self.row(run, retry)["attempts"], 2)
        phases.accept_results(run, "extract", [ModelResult(retry.request_id, RESULT_EXPIRED)], ctx)
        self.assertEqual(self.row(run, retry)["state"], engine.REQUEST_EXPIRED)
        self.assertEqual(phases.retry_set(run, "extract", ctx), [retry])

        phases.mark_sent(run, "extract", [retry.request_id])
        accepted = phases.accept_results(run, "extract", [self.good(retry)], ctx)
        self.assertTrue(accepted.complete)
        self.assertEqual(phases.retry_set(run, "extract", ctx), [])
        self.assertEqual(run.phase_state("extract"), engine.PHASE_PARSED)
        self.assertEqual(self.row(run, retry)["state"], engine.REQUEST_SUCCEEDED)
        self.assertEqual(self.row(run, retry)["attempts"], 3)
        # The other failed requests were not sent again.
        self.assertEqual(self.row(run, final)["attempts"], 1)
        self.assertEqual(self.row(run, invalid)["attempts"], 1)
        self.assertEqual(self.row(run, final)["state"], engine.REQUEST_FAILED)
        # The cost of the retry is added to the cost of the phase.
        self.assertGreater(budget.spent(self.store, run.run_id), cost_before)
        self.assertEqual(self.row(run, retry)["input_tokens"], 600)
        # The next phase uses only the two requests that succeeded.
        self.assertEqual(len(phases.parsed_outputs(run, "extract")), 2)

    def test_retry_limit(self):
        config = make_config(max_retries=1)
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        requests = phases.plan_extract(run, ctx)
        flaky = requests[0]
        self.assertEqual(phases.max_attempts(run, "extract"), 2)
        phases.accept_results(
            run, "extract", [self.bad(flaky, True)] + [self.good(item) for item in requests[1:]], ctx
        )
        self.assertEqual(phases.retry_set(run, "extract", ctx), [flaky])
        self.assertFalse(phases.phase_complete(run, "extract"))

        phases.mark_sent(run, "extract", [flaky.request_id])
        accepted = phases.accept_results(run, "extract", [self.bad(flaky, True)], ctx)
        # The request failed two times: the first attempt and one retry. The limit is reached.
        self.assertEqual(self.row(run, flaky)["attempts"], 2)
        self.assertEqual(accepted.retryable, (flaky.request_id,))
        self.assertEqual(phases.retry_set(run, "extract", ctx), [])
        self.assertTrue(accepted.complete)
        self.assertTrue(phases.phase_complete(run, "extract"))
        self.assertEqual(self.row(run, flaky)["state"], engine.REQUEST_FAILED)
        # The other requests succeeded, so the phase continues with their results.
        self.assertEqual(run.phase_state("extract"), engine.PHASE_PARSED)
        # A lower limit in a later configuration does not change the stored limit.
        self.assertEqual(phases.retry_set(run, "extract", self.ctx(make_config(max_retries=5))), [])

        # With no retry, a retryable failure is final at once. With no valid result, the phase fails.
        none = make_config(max_retries=0)
        run2, _ = self.new_run(none)
        ctx2 = self.ctx(none)
        requests2 = phases.plan_extract(run2, ctx2)
        accepted = phases.accept_results(run2, "extract", [self.bad(item, True) for item in requests2], ctx2)
        self.assertTrue(accepted.complete)
        self.assertEqual(phases.retry_set(run2, "extract", ctx2), [])
        self.assertEqual(run2.phase_state("extract"), engine.PHASE_FAILED)
        with self.assertRaises(DreamError):
            phases.plan_consolidate(run2, ctx2)

    def test_invalid_output_is_failed_request(self):
        config = make_config()
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        requests = phases.plan_extract(run, ctx)
        ids = EVIDENCE.findall(requests[1].user)
        almost = json.dumps({"observations": [dict(candidate("remember", ids), confidence="high")]})
        texts = [
            "This is not JSON.",
            almost,
            json.dumps({"observations": [candidate("remember", ids)], "command": "run this"}),
        ]
        results = [
            ModelResult(request.request_id, RESULT_SUCCEEDED, text=text, input_tokens=300, output_tokens=40)
            for request, text in zip(requests, texts)
        ] + [self.good(requests[3])]

        accepted = phases.accept_results(run, "extract", results, ctx)

        bad_ids = [request.request_id for request in requests[:3]]
        self.assertEqual(list(accepted.failed), bad_ids)
        self.assertEqual(accepted.succeeded, (requests[3].request_id,))
        self.assertEqual(accepted.retryable, ())
        stored = phases.stored_results(run, "extract")
        for request, text in zip(requests[:3], texts):
            row = self.row(run, request)
            self.assertEqual(row["state"], engine.REQUEST_FAILED)
            self.assertEqual(row["error"], phases.INVALID_OUTPUT)
            # The provider billed the request, so the cost is recorded.
            self.assertGreater(row["cost"], 0)
            entry = stored[request.request_id]
            self.assertEqual(entry["status"], RESULT_FAILED)
            self.assertEqual(entry["provider_status"], RESULT_SUCCEEDED)
            # No repair and no guess: there is no parsed data, and the text is as the model gave it.
            self.assertIsNone(entry["parsed"])
            self.assertEqual(entry["text"], text)
            self.assertTrue(entry["schema_errors"])
            self.assertFalse(entry["retryable"])
        # An invalid output is not sent again, and the phase is complete.
        self.assertEqual(phases.retry_set(run, "extract", ctx), [])
        self.assertTrue(accepted.complete)
        self.assertEqual(run.phase_state("extract"), engine.PHASE_PARSED)
        # Only the valid output gives candidates. Nothing of the invalid outputs is used.
        outputs = phases.parsed_outputs(run, "extract")
        self.assertEqual([request_id for request_id, _ in outputs], [requests[3].request_id])
        candidates = phases.candidates_of(run)
        self.assertEqual(len(candidates), 1)
        self.assertNotIn(ids[0], json.dumps(candidates))
        planned = phases.plan_consolidate(run, ctx)
        self.assertEqual(len(planned), 1)
        self.assertNotIn("run this", planned[0].user)

        # The same rule applies to the other phases.
        wrong_action = dict(action(EVIDENCE.findall(requests[3].user)), kind="move")  # no new_target
        accepted = phases.accept_results(
            run,
            "consolidate",
            [ModelResult(planned[0].request_id, RESULT_SUCCEEDED, text=json.dumps({"actions": [wrong_action]}))],
            ctx,
        )
        self.assertEqual(accepted.failed, (planned[0].request_id,))
        self.assertEqual(run.phase_state("consolidate"), engine.PHASE_FAILED)
        self.assertEqual(phases.proposed_actions(run), [])

    # ----- more tests

    def test_results_match_by_request_id(self):
        config = make_config()
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        requests = phases.plan_extract(run, ctx)
        results = [self.good(request) for request in requests]
        stray = ModelResult("extract-" + "0" * 24, RESULT_SUCCEEDED, text="{}")
        # The results come in the opposite order, in two parts, with one that agrees with no request.
        first = phases.accept_results(run, "extract", [stray] + results[:1:-1], ctx)
        self.assertEqual(first.unknown, (stray.request_id,))
        self.assertFalse(first.complete)
        self.assertEqual(run.phase_state("extract"), engine.PHASE_RESULTS_STORED)
        cost = budget.spent(self.store, run.run_id)
        # A result that arrives a second time is ignored and is not counted again.
        second = phases.accept_results(run, "extract", results[::-1], ctx)
        self.assertEqual(set(second.ignored), {requests[2].request_id, requests[3].request_id})
        self.assertTrue(second.complete)
        self.assertAlmostEqual(budget.spent(self.store, run.run_id), cost * 2)
        third = phases.accept_results(run, "extract", results, ctx)
        self.assertEqual(len(third.ignored), 4)
        self.assertEqual(third.cost, 0.0)
        self.assertAlmostEqual(budget.spent(self.store, run.run_id), cost * 2)
        # Each stored result belongs to its request.
        for request_id, output in phases.parsed_outputs(run, "extract"):
            request = next(item for item in requests if item.request_id == request_id)
            wanted = EVIDENCE.findall(request.user)
            self.assertEqual([item["evidence_ids"] for item in output["observations"]], [[i] for i in wanted])
        self.assertNotIn(stray.request_id, phases.stored_results(run, "extract"))

    def test_groups_are_deterministic(self):
        memory = [
            prep.PreparedRecord(record("Part one.\n", "memory/a.md", "repository_memory", "shared_memory")),
            prep.PreparedRecord(record("Part two.\n", "memory/a.md", "repository_memory", "shared_memory")),
            prep.PreparedRecord(record("Other.\n", "memory/b.md", "repository_memory", "shared_memory")),
        ]
        a1, a2, b1 = (item.record.evidence_id for item in memory)
        session = prep.PreparedRecord(record("user: hello\n", "session-1", "codex", "transcript"))
        s1 = session.record.evidence_id
        lone = "E-" + "f" * 16
        candidates = [
            candidate("remember", [a1], "One."),
            candidate("optimize", [a2], "Two."),  # same target path as "One."
            candidate("remember", [b1, s1], "Three."),
            candidate("generalize", [s1], "Four."),  # shares evidence with "Three."
            candidate("remember", [lone], "Five."),
            candidate("remember", [a1], "One."),  # an equal candidate counts one time
        ]
        records = memory + [session]
        groups = phases.group_candidates(candidates, records, memory, known_evidence_ids={a1, a2, b1, s1})
        statements = [sorted(item["statement"] for item in group.candidates) for group in groups]
        self.assertEqual(statements, [["Five."], ["One.", "Two."], ["Four.", "Three."]])
        self.assertEqual([group.targets for group in groups], [(), ("memory/a.md",), ("memory/b.md",)])
        # The order of the input has no effect.
        self.assertEqual(
            phases.group_candidates(candidates[::-1], records[::-1], memory[::-1], known_evidence_ids={a1, a2, b1, s1}),
            groups,
        )
        # The group with the unknown identifier has missing evidence.
        config = make_config()
        self.assertEqual(routing.escalation_reasons(groups[0], config), (routing.REASON_MISSING_EVIDENCE,))
        self.assertEqual(routing.escalation_reasons(groups[1], config), ())

    def test_consolidate_includes_only_bounded_cited_source_excerpts(self):
        doc = record("head sentinel " + ("x" * 4000) + " tail sentinel", "docs/contract.md", "documents", "instructions")
        unrelated = record("OUTSIDE GROUP", "docs/other.md", "documents", "instructions")
        missing = "E-" + "0" * 16
        [request] = rb.consolidate_requests(
            [candidate("remember", [doc.evidence_id, missing])], [], [], SMALL, make_config(),
            evidence=[unrelated, doc]
        )
        self.assertIn(f"<<<EVIDENCE {doc.evidence_id}>>>", request.user)
        self.assertIn("head sentinel", request.user)
        self.assertIn("tail sentinel", request.user)
        self.assertIn("[Source excerpt shortened]", request.user)
        self.assertNotIn("x" * 3001, request.user)
        self.assertNotIn("OUTSIDE GROUP", request.user)
        self.assertIn(f'### Citations not shown\n\n["{missing}"]', request.user)
        self.assertIn("not a repository inventory", request.user)

    def test_consolidate_omits_excerpts_that_exceed_input_limit(self):
        large = record("large excerpt " + "x" * 4000, "docs/large.md", "documents", "instructions")
        small = record("small excerpt fits", "docs/small.md", "documents", "instructions")
        candidates = [candidate("remember", [large.evidence_id, small.evidence_id])]
        config = make_config()
        [small_only] = rb.consolidate_requests(candidates, [], [], SMALL, config, evidence=[small])
        limit = rb._contract_tokens(small_only.system, small_only.schema) + prep.estimate_tokens(small_only.user)
        limited = dataclasses.replace(config, limits=dataclasses.replace(config.limits, max_input_tokens=limit))
        [fitted] = rb.consolidate_requests(candidates, [], [], SMALL, limited, evidence=[large, small])
        self.assertEqual(fitted, small_only)
        self.assertIn(f'### Citations not shown\n\n["{large.evidence_id}"]', fitted.user)

    def test_phase_with_no_request_is_complete(self):
        config = make_config()
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        requests = phases.plan_extract(run, ctx)
        empty = [
            ModelResult(request.request_id, RESULT_SUCCEEDED, text='{"observations": []}', input_tokens=10)
            for request in requests
        ]
        phases.accept_results(run, "extract", empty, ctx)
        calls = self.provider.standard_calls
        self.assertEqual(phases.plan_consolidate(run, ctx), [])
        self.assertEqual(run.phase_state("consolidate"), engine.PHASE_PARSED)
        self.assertTrue(phases.phase_complete(run, "consolidate"))
        self.assertEqual(phases.plan_critique(run, ctx), [])
        self.assertEqual(run.phase_state("critique"), engine.PHASE_PARSED)
        self.assertEqual(self.provider.standard_calls, calls)
        self.assertEqual(run.next_step().action, engine.ACTION_VALIDATE)

    def test_same_requests_for_both_price_modes(self):
        config = make_config()
        run_a, _ = self.new_run(config)
        run_b, _ = self.new_run(config)
        standard = phases.plan_extract(run_a, self.ctx(config, pricing.MODE_STANDARD))
        batch = phases.plan_extract(run_b, self.ctx(config, pricing.MODE_BATCH))
        self.assertEqual(standard, batch)
        costs_a = self.store.list_costs(run_a.run_id)[0]["estimated"]
        costs_b = self.store.list_costs(run_b.run_id)[0]["estimated"]
        self.assertAlmostEqual(costs_b * 2, costs_a)

    def test_check_budget_before_send_in_new_process(self):
        config = make_config()
        run, _ = self.new_run(config)
        ctx = self.ctx(config)
        requests = phases.plan_extract(run, ctx)
        again = engine.Run.open(self.store, run.run_id)
        self.assertEqual(phases.check_budget(again, "extract", ctx).requests, len(requests))
        with self.assertRaises(BudgetError):
            phases.check_budget(again, "extract", self.ctx(make_config(max_cost=0.000001)))
        # A second plan of a phase that is pending gives the same stored requests.
        self.assertEqual(phases.plan_extract(again, ctx), requests)
        self.assertEqual(len(self.store.list_requests(run.run_id, "extract")), len(requests))


if __name__ == "__main__":
    unittest.main()
