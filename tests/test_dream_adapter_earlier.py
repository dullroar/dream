"""Tests for the adapter that reads the decisions of earlier dreams.

Run me when: I change src/dream/adapters/earlier_dreams.py.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import adapters
from dream.adapters import earlier_dreams
from dream.adapters.base import SourceContext
from dream.config import Config
from dream.state import DB_NAME, StateStore

CLONE = "clone-a"
OTHER_CLONE = "clone-b"


class EarlierDreamsAdapterTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state_dir = self.tmp / "state"
        patcher = mock.patch.dict(os.environ, {"DREAM_STATE_DIR": str(self.state_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def collect(self, clone_id=CLONE, watermark=None, adapter=None):
        context = SourceContext(
            repo=SimpleNamespace(clone_id=clone_id, root=self.tmp / "repo"),
            config=Config(),
            home=self.home,
            watermark=watermark,
        )
        return (adapter or earlier_dreams.ADAPTER).collect(context)

    def by_fingerprint(self, records):
        return {json.loads(record.content)["fingerprint"]: record for record in records}

    def test_rejected_and_accepted_returned(self):
        with StateStore() as store:
            store.add_decision(CLONE, "fp-accepted", "accepted", evidence_hash="ev-1")
            store.add_decision(CLONE, "fp-rejected", "rejected", evidence_hash="ev-2")
            store.add_decision(CLONE, "fp-superseded", "superseded")
            store.add_decision(CLONE, "fp-pending", "pending")
            newest_id = store.list_decisions(CLONE)[-1]["id"]

        records, coverage, watermark = self.collect()

        found = self.by_fingerprint(records)
        self.assertEqual(
            {name: json.loads(record.content)["decision"] for name, record in found.items()},
            {
                "fp-accepted": "accepted",
                "fp-rejected": "rejected",
                "fp-superseded": "superseded",
                "fp-pending": "pending",
            },
        )
        self.assertEqual(len(records), 4)
        self.assertEqual(json.loads(found["fp-rejected"].content)["evidence_hash"], "ev-2")
        for record in records:
            self.assertEqual(record.source, "earlier_dreams")
            self.assertEqual(record.trust, "inference")
            self.assertEqual(record.clone_id, CLONE)
            self.assertTrue(record.timestamp)
        self.assertEqual(found["fp-rejected"].locator, "decision/fp-rejected")
        self.assertEqual(
            (coverage.source, coverage.status, coverage.found, coverage.read),
            ("earlier_dreams", "complete", 4, 4),
        )
        self.assertEqual(watermark, str(newest_id))

    def test_other_repository_not_returned(self):
        with StateStore() as store:
            store.add_decision(CLONE, "fp-mine", "rejected")
            store.add_decision(OTHER_CLONE, "fp-theirs", "accepted", evidence_hash="ev-theirs")
            store.add_decision(OTHER_CLONE, "fp-mine", "accepted")

        records, coverage, _ = self.collect(CLONE)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].clone_id, CLONE)
        content = json.loads(records[0].content)
        self.assertEqual((content["fingerprint"], content["decision"]), ("fp-mine", "rejected"))
        self.assertEqual(content["earlier_decisions"], [])
        self.assertNotIn("fp-theirs", records[0].content)
        self.assertNotIn("ev-theirs", records[0].content)
        self.assertEqual((coverage.status, coverage.found), ("complete", 1))

        records, coverage, _ = self.collect("clone-with-no-decision")
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.found), ("complete", 0))

    def test_no_history(self):
        # There is no state database.
        records, coverage, watermark = self.collect(watermark=None)
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.found, coverage.read), ("complete", 0, 0))
        self.assertIsNone(watermark)
        self.assertFalse((self.state_dir / DB_NAME).exists(), "the adapter must not make the database")

        # There is a state database with no decision.
        StateStore().close()
        records, coverage, watermark = self.collect(watermark=None)
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.found, coverage.read), ("complete", 0, 0))
        self.assertIsNone(watermark)

    def test_newest_decision_wins_and_history_stays(self):
        with StateStore() as store:
            store.add_decision(CLONE, "fp-1", "pending")
            store.add_decision(CLONE, "fp-2", "accepted")
            store.add_decision(CLONE, "fp-1", "rejected")

        records, coverage, _ = self.collect()

        self.assertEqual(coverage.found, 2)
        content = json.loads(self.by_fingerprint(records)["fp-1"].content)
        self.assertEqual(content["decision"], "rejected")
        self.assertEqual([item["decision"] for item in content["earlier_decisions"]], ["pending"])

    def test_stable_evidence_id(self):
        with StateStore() as store:
            store.add_decision(CLONE, "fp-1", "rejected")
        first, _, first_mark = self.collect()
        second, _, second_mark = self.collect(watermark=first_mark)
        self.assertEqual([r.evidence_id for r in first], [r.evidence_id for r in second])
        self.assertEqual(first_mark, second_mark)

    def test_database_that_cannot_be_read(self):
        self.state_dir.mkdir()
        (self.state_dir / DB_NAME).write_bytes(b"this is not a database " * 64)

        records, coverage, watermark = self.collect(watermark="7")

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertTrue(coverage.reason)
        self.assertEqual(watermark, "7")

    def test_state_directory_argument(self):
        other = self.tmp / "other-state"
        with StateStore(other) as store:
            store.add_decision(CLONE, "fp-1", "accepted")
        adapter = earlier_dreams.EarlierDreamsAdapter(state_directory=other)
        records, coverage, _ = self.collect(adapter=adapter)
        self.assertEqual(len(records), 1)
        self.assertEqual(coverage.status, "complete")

    def test_loader_finds_the_adapter(self):
        found, _ = adapters.load_adapters()
        self.assertIs(found["earlier_dreams"], earlier_dreams.ADAPTER)
        self.assertEqual(earlier_dreams.ADAPTER.name, "earlier_dreams")


if __name__ == "__main__":
    unittest.main()
