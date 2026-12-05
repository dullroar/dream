"""Tests for the approvals and rejections that the tool keeps across runs.

Run me when: I change src/dream/decisions.py.

All data is synthetic. The state directory is a temporary directory.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import decisions, engine, review
from dream.errors import UsageError
from dream.state import StateStore

CLONE = "clone-" + "a" * 16
OTHER_CLONE = "clone-" + "b" * 16
E1 = "E-00000000000000a1"
E2 = "E-00000000000000b2"
E3 = "E-00000000000000c3"


def make_action(identifier, target="memory/fact.md", content="One fact.\n", evidence=(E1,), **changes):
    action = {
        "action_id": identifier,
        "operation": "consolidate",
        "kind": "modify",
        "proposed_kind": "modify",
        "applicable": True,
        "target": target,
        "new_target": "",
        "content": content,
        "rationale": "A synthetic reason.",
        "evidence_ids": list(evidence),
        "risk": "low",
        "confidence": 0.9,
        "depends_on": [],
        "depends_on_ids": [],
        "conflicts_needing_human": [],
        "preimage_sha256": None,
        "diff": "",
        "warnings": [],
    }
    action.update(changes)
    return action


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        patcher = mock.patch.dict(
            os.environ,
            {"DREAM_STATE_DIR": str(base / "state"), "DREAM_CONFIG_DIR": str(base / "config")},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = StateStore()
        self.addCleanup(self.store.close)

    def make_run(self, actions, clone_id=CLONE):
        run = engine.Run.create(self.store, clone_id=clone_id, mode="immediate", provider="fake")
        review.store_validation(run, {"validated": actions, "rejected": []})
        return run

    # ----- fingerprints

    def test_fingerprint_ignores_whitespace_and_identifier(self):
        first = make_action("A-0000000000000001", content="One  fact.\n\nTwo.")
        second = make_action("A-0000000000000002", content=" One fact. Two.  ")
        self.assertEqual(decisions.fingerprint(first), decisions.fingerprint(second))
        third = make_action("A-0000000000000003", content="One fact. Three.")
        self.assertNotEqual(decisions.fingerprint(first), decisions.fingerprint(third))
        moved = make_action("A-0000000000000004", target="memory/other.md", content="One fact. Two.")
        self.assertNotEqual(decisions.fingerprint(first), decisions.fingerprint(moved))

    def test_evidence_hash_is_of_sorted_identifiers(self):
        first = make_action("A-0000000000000001", evidence=(E2, E1))
        second = make_action("A-0000000000000001", evidence=(E1, E2, E1))
        self.assertEqual(decisions.evidence_hash(first), decisions.evidence_hash(second))

    # ----- required tests

    def test_rejected_action_not_proposed_again(self):
        action = make_action("A-0000000000000001")
        run = self.make_run([action])
        decisions.record_proposed(run)
        keys = decisions.reject(run, ["A-0000000000000001"], "not true")
        self.assertEqual(keys, [decisions.fingerprint(action)])
        row = self.store.get_decision(CLONE, keys[0])
        self.assertEqual(row["decision"], decisions.STATE_REJECTED)
        self.assertEqual(row["evidence_hash"], decisions.evidence_hash(action))

        # A later run proposes the same change again with other whitespace and identifier.
        again = make_action("A-00000000000000ff", content="One   fact.")
        other = make_action("A-00000000000000ee", target="memory/new.md", content="New.")
        result = decisions.filter_rejected([again, other], CLONE, store=self.store)
        self.assertEqual([item["action_id"] for item in result.removed], ["A-00000000000000ff"])
        self.assertEqual([item["action_id"] for item in result.kept], ["A-00000000000000ee"])
        self.assertEqual(decisions.pending(CLONE, store=self.store), [])
        # Less evidence is not new evidence.
        subset = make_action("A-00000000000000dd", evidence=())
        self.assertEqual(len(decisions.filter_rejected([subset], CLONE, store=self.store).removed), 1)
        # Recording the later run does not make the rejected action pending again.
        later = self.make_run([again])
        self.assertEqual(decisions.record_proposed(later), [])
        self.assertEqual(decisions.pending(CLONE, store=self.store), [])
        entry = decisions.entries(CLONE, store=self.store)[0]
        self.assertEqual(entry["reason"], "not true")

    def test_new_evidence_permits_it_again(self):
        action = make_action("A-0000000000000001", evidence=(E1, E2))
        run = self.make_run([action])
        decisions.reject(run, ["A-0000000000000001"], "weak")
        same = make_action("A-0000000000000002", evidence=(E2, E1))
        more = make_action("A-0000000000000003", evidence=(E1, E3))
        result = decisions.filter_rejected([same, more], CLONE, store=self.store)
        self.assertEqual([item["action_id"] for item in result.kept], ["A-0000000000000003"])
        self.assertEqual([item["action_id"] for item in result.removed], ["A-0000000000000002"])
        # The new proposal is pending again.
        later = self.make_run([more])
        added = decisions.record_proposed(later)
        self.assertEqual([item["action_id"] for item in added], ["A-0000000000000003"])
        self.assertEqual(
            [item["action_id"] for item in decisions.pending(CLONE, store=self.store)], ["A-0000000000000003"]
        )

    def test_pending_survives_restart(self):
        first = make_action("A-0000000000000001")
        second = make_action("A-0000000000000002", target="memory/two.md", content="Two.")
        run = self.make_run([first, second])
        added = decisions.record_proposed(run)
        self.assertEqual(len(added), 2)
        decisions.approve(run, ["A-0000000000000001"])
        run_id = run.run_id
        self.store.close()

        # A new process: a new store and no run in memory.
        store = StateStore()
        self.addCleanup(store.close)
        left = decisions.pending(CLONE, store=store)
        self.assertEqual([item["action_id"] for item in left], ["A-0000000000000002"])
        self.assertEqual(left[0]["content"], "Two.")
        self.assertEqual(left[0]["evidence_ids"], [E1])
        # pending() opens the default store when none is given.
        self.assertEqual([item["action_id"] for item in decisions.pending(CLONE)], ["A-0000000000000002"])

        # A later run with the same proposals adds no new pending row.
        later = engine.Run.create(store, clone_id=CLONE, mode="immediate", provider="fake")
        review.store_validation(later, {"validated": [first, second], "rejected": []})
        self.assertEqual(decisions.record_proposed(later), [])
        rows = store.list_decisions(CLONE)
        self.assertEqual([row["decision"] for row in rows], ["pending", "pending", "approved"])

        # The pending action can be decided from a later run.
        decisions.reject(later, ["A-0000000000000002"], "no")
        self.assertEqual(decisions.pending(CLONE, store=store), [])
        reopened = engine.Run.open(store, run_id)
        self.assertEqual(reopened.run_id, run_id)

    def test_decisions_are_per_clone(self):
        action = make_action("A-0000000000000001")
        run = self.make_run([action])
        decisions.record_proposed(run)
        decisions.reject(run, ["A-0000000000000001"], "no")
        other_run = self.make_run([action], clone_id=OTHER_CLONE)
        added = decisions.record_proposed(other_run)
        self.assertEqual(len(added), 1)
        self.assertEqual(len(decisions.filter_rejected([action], OTHER_CLONE, store=self.store).kept), 1)
        self.assertEqual(len(decisions.filter_rejected([action], CLONE, store=self.store).removed), 1)
        self.assertEqual(len(decisions.pending(OTHER_CLONE, store=self.store)), 1)
        self.assertEqual(decisions.pending(CLONE, store=self.store), [])
        self.assertEqual(len(self.store.list_decisions(OTHER_CLONE)), 1)

    # ----- other rules

    def test_review_state_and_apply_state_are_separate(self):
        action = make_action("A-0000000000000001")
        run = self.make_run([action])
        (key,) = decisions.approve(run, ["A-0000000000000001"])
        entry = decisions.entries(CLONE, store=self.store)[0]
        self.assertEqual(entry["review_state"], decisions.STATE_APPROVED)
        self.assertEqual(entry["apply_state"], decisions.APPLY_NOT_APPLIED)
        decisions.set_apply_state(CLONE, [key], decisions.APPLY_APPLIED)
        entry = decisions.entries(CLONE, store=self.store)[0]
        self.assertEqual(entry["review_state"], decisions.STATE_APPROVED)
        self.assertEqual(entry["apply_state"], decisions.APPLY_APPLIED)
        with self.assertRaises(Exception):
            decisions.set_apply_state(CLONE, [key], "done")

    def test_unknown_identifier_and_recommendation_are_refused(self):
        recommendation = make_action(
            "A-0000000000000002", kind="recommend", applicable=False, target="AGENTS.md"
        )
        run = self.make_run([make_action("A-0000000000000001"), recommendation])
        with self.assertRaises(UsageError):
            decisions.approve(run, ["A-00000000000000aa"])
        with self.assertRaises(UsageError):
            decisions.approve(run, ["A-0000000000000002"])
        with self.assertRaises(UsageError):
            decisions.reject(run, [], "no")
        self.assertEqual(self.store.list_decisions(CLONE), [])
        # A recommendation can be rejected.
        decisions.reject(run, ["A-0000000000000002"], "not useful")
        self.assertEqual(self.store.list_decisions(CLONE)[0]["decision"], "rejected")


if __name__ == "__main__":
    unittest.main()
