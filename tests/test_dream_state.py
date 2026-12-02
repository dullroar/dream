"""Tests for the SQLite state store.

Run me when: I change src/dream/state.py.
"""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from dream import state
from dream.errors import DreamError


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_dir = Path(tmp.name) / "state"
        patch = mock.patch.dict(os.environ, {"DREAM_STATE_DIR": str(self.state_dir)})
        patch.start()
        self.addCleanup(patch.stop)

    def open(self):
        store = state.StateStore()
        self.addCleanup(store.close)
        return store

    def new_run(self, store, clone_id="clone-a"):
        return store.create_run(clone_id=clone_id, mode="now", provider="fake", head="abc123")

    # ----- required tests

    @unittest.skipUnless(os.name == "posix", "file modes are a POSIX function")
    def test_private_permissions(self):
        store = self.open()
        self.assertEqual(store.path, self.state_dir / "state.db")
        self.assertEqual(self.state_dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
        self.new_run(store)
        store.close()
        # A file with a wide mode becomes private again at the next open.
        os.chmod(store.path, 0o644)
        self.open()
        for path in self.state_dir.iterdir():
            self.assertEqual(path.stat().st_mode & 0o077, 0, path.name)

    def test_schema_version_recorded(self):
        store = self.open()
        self.assertEqual(store.schema_version(), state.SCHEMA_VERSION)
        store.close()
        with closing(sqlite3.connect(self.state_dir / "state.db")) as conn:
            rows = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchall()
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(rows, [(str(state.SCHEMA_VERSION),)])
        self.assertLessEqual(
            {"meta", "runs", "phases", "requests", "watermarks", "decisions", "costs"}, tables)

    def test_reopen_keeps_data(self):
        store = self.open()
        run_id = self.new_run(store)
        store.set_run_state(run_id, "running", snapshot_hash="snap-1")
        store.add_phase(run_id, "extract")
        store.update_phase(run_id, "extract", state="submitted", batch_id="batch-1")
        store.add_request(run_id, "extract", "req-1")
        store.update_request(run_id, "req-1", state="done", attempts=2,
                             input_tokens=100, output_tokens=20, cost=0.5)
        store.set_watermark("clone-a", "git_history", "abc123", run_id=run_id)
        store.add_decision("clone-a", "fp-1", "rejected", evidence_hash="ev-1", run_id=run_id)
        store.set_cost(run_id, "extract", currency="USD", estimated=1.0, price_date="2026-01-01")
        store.close()

        store = self.open()
        run = store.get_run(run_id)
        self.assertEqual(run["state"], "running")
        self.assertEqual(run["clone_id"], "clone-a")
        self.assertEqual(run["mode"], "now")
        self.assertEqual(run["head"], "abc123")
        self.assertEqual(run["snapshot_hash"], "snap-1")
        phase = store.get_phase(run_id, "extract")
        self.assertEqual((phase["state"], phase["batch_id"]), ("submitted", "batch-1"))
        request = store.get_request(run_id, "req-1")
        self.assertEqual(request["state"], "done")
        self.assertEqual(request["attempts"], 2)
        self.assertEqual(request["input_tokens"], 100)
        self.assertEqual(request["output_tokens"], 20)
        self.assertEqual(request["cost"], 0.5)
        self.assertEqual(store.get_watermark("clone-a", "git_history"), "abc123")
        decision = store.get_decision("clone-a", "fp-1")
        self.assertEqual(decision["decision"], "rejected")
        self.assertEqual(decision["evidence_hash"], "ev-1")
        costs = store.list_costs(run_id)
        self.assertEqual(len(costs), 1)
        self.assertEqual(costs[0]["estimated"], 1.0)
        self.assertEqual(store.schema_version(), state.SCHEMA_VERSION)

    def test_request_id_is_unique_per_run(self):
        store = self.open()
        run_a = self.new_run(store)
        run_b = self.new_run(store)
        store.add_request(run_a, "extract", "req-1")
        store.update_request(run_a, "req-1", state="submitted")
        with self.assertRaises(DreamError):
            store.add_request(run_a, "extract", "req-1")
        # The same pair fails in another phase also.
        with self.assertRaises(state.DuplicateError):
            store.add_request(run_a, "critique", "req-1")
        # The first row did not change.
        self.assertEqual(len(store.list_requests(run_a)), 1)
        self.assertEqual(store.get_request(run_a, "req-1")["state"], "submitted")
        self.assertEqual(store.get_request(run_a, "req-1")["phase"], "extract")
        # The same request id in another run is a different pair.
        store.add_request(run_b, "extract", "req-1")
        self.assertEqual(len(store.list_requests(run_b)), 1)
        # The store works after the failure.
        store.add_request(run_a, "extract", "req-2")
        self.assertEqual(len(store.list_requests(run_a)), 2)

    def test_newer_schema_refused(self):
        store = self.open()
        run_id = self.new_run(store)
        store.close()
        path = self.state_dir / "state.db"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'",
                         (str(state.SCHEMA_VERSION + 1),))
            conn.commit()
        before = path.read_bytes()
        with self.assertRaises(DreamError) as caught:
            state.StateStore()
        self.assertIn(str(state.SCHEMA_VERSION + 1), str(caught.exception))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.state_dir.iterdir()), ["state.db"])
        # The data is there for a newer version of the tool.
        with closing(sqlite3.connect(path)) as conn:
            rows = conn.execute("SELECT run_id FROM runs").fetchall()
        self.assertEqual(rows, [(run_id,)])

    # ----- more tests

    def test_uses_state_dir_from_userdirs(self):
        store = self.open()
        self.assertTrue((self.state_dir / "state.db").is_file())
        self.assertEqual(store.path.parent, self.state_dir)

    def test_run_ids_are_different_and_runs_are_listed_by_clone(self):
        store = self.open()
        run_a = self.new_run(store, "clone-a")
        run_b = self.new_run(store, "clone-b")
        self.assertNotEqual(run_a, run_b)
        self.assertEqual([run["run_id"] for run in store.list_runs("clone-a")], [run_a])
        self.assertEqual(len(store.list_runs()), 2)
        with self.assertRaises(state.DuplicateError):
            store.create_run(clone_id="clone-a", mode="now", run_id=run_a)

    def test_run_state_and_finish_time(self):
        store = self.open()
        run_id = self.new_run(store)
        self.assertEqual(store.get_run(run_id)["state"], "created")
        self.assertIsNone(store.get_run(run_id)["finished_at"])
        store.set_run_state(run_id, "done", finished=True)
        run = store.get_run(run_id)
        self.assertEqual(run["state"], "done")
        self.assertIsNotNone(run["finished_at"])
        self.assertEqual(run["head"], "abc123")

    def test_update_of_a_missing_row_fails(self):
        store = self.open()
        run_id = self.new_run(store)
        with self.assertRaises(DreamError):
            store.set_run_state("no-such-run", "done")
        with self.assertRaises(DreamError):
            store.update_phase(run_id, "extract", state="done")
        with self.assertRaises(DreamError):
            store.update_request(run_id, "req-9", state="done")
        self.assertIsNone(store.get_run("no-such-run"))
        self.assertIsNone(store.get_request(run_id, "req-9"))

    def test_phase_and_request_need_a_run(self):
        store = self.open()
        with self.assertRaises(DreamError):
            store.add_phase("no-such-run", "extract")
        with self.assertRaises(DreamError):
            store.add_request("no-such-run", "extract", "req-1")
        self.assertEqual(store.list_requests("no-such-run"), [])

    def test_phase_is_unique_per_run_and_keeps_error(self):
        store = self.open()
        run_id = self.new_run(store)
        store.add_phase(run_id, "extract")
        with self.assertRaises(state.DuplicateError):
            store.add_phase(run_id, "extract")
        store.update_phase(run_id, "extract", state="failed", error="timeout", finished=True)
        phase = store.get_phase(run_id, "extract")
        self.assertEqual((phase["state"], phase["error"]), ("failed", "timeout"))
        self.assertIsNotNone(phase["finished_at"])
        store.update_phase(run_id, "extract", state="pending", error=None)
        self.assertIsNone(store.get_phase(run_id, "extract")["error"])
        self.assertEqual([p["phase"] for p in store.list_phases(run_id)], ["extract"])

    def test_request_update_keeps_other_columns(self):
        store = self.open()
        run_id = self.new_run(store)
        store.add_request(run_id, "extract", "req-1")
        store.update_request(run_id, "req-1", attempts=1, error="rate limit")
        store.update_request(run_id, "req-1", state="done", input_tokens=7)
        request = store.get_request(run_id, "req-1")
        self.assertEqual(request["attempts"], 1)
        self.assertEqual(request["error"], "rate limit")
        self.assertEqual(request["state"], "done")
        self.assertEqual(request["input_tokens"], 7)
        self.assertEqual(store.list_requests(run_id, "critique"), [])
        self.assertEqual(len(store.list_requests(run_id, "extract")), 1)

    def test_watermark_is_per_clone_and_source(self):
        store = self.open()
        self.assertIsNone(store.get_watermark("clone-a", "git_history"))
        store.set_watermark("clone-a", "git_history", "v1")
        store.set_watermark("clone-a", "git_history", "v2")
        store.set_watermark("clone-a", "memory", "m1")
        store.set_watermark("clone-b", "git_history", "other")
        self.assertEqual(store.get_watermark("clone-a", "git_history"), "v2")
        self.assertEqual(store.list_watermarks("clone-a"), {"git_history": "v2", "memory": "m1"})
        self.assertEqual(store.get_watermark("clone-b", "git_history"), "other")

    def test_newest_decision_wins_and_history_stays(self):
        store = self.open()
        self.assertIsNone(store.get_decision("clone-a", "fp-1"))
        store.add_decision("clone-a", "fp-1", "rejected")
        store.add_decision("clone-a", "fp-1", "approved", evidence_hash="ev-2")
        store.add_decision("clone-b", "fp-1", "rejected")
        self.assertEqual(store.get_decision("clone-a", "fp-1")["decision"], "approved")
        self.assertEqual(
            [d["decision"] for d in store.list_decisions("clone-a")], ["rejected", "approved"])
        self.assertEqual(store.get_decision("clone-b", "fp-1")["decision"], "rejected")

    def test_cost_keeps_estimate_when_actual_arrives(self):
        store = self.open()
        run_id = self.new_run(store)
        store.set_cost(run_id, "extract", currency="USD", estimated=1.25, price_date="2026-01-01")
        store.set_cost(run_id, "extract", currency="USD", actual=1.0)
        cost = store.list_costs(run_id)[0]
        self.assertEqual((cost["estimated"], cost["actual"]), (1.25, 1.0))
        self.assertEqual(cost["price_date"], "2026-01-01")

    def test_write_is_committed_before_return(self):
        store = self.open()
        run_id = self.new_run(store)
        store.add_request(run_id, "extract", "req-1")
        # A second connection sees the rows while the first is open.
        with state.StateStore() as other:
            self.assertEqual(other.get_run(run_id)["state"], "created")
            self.assertEqual(len(other.list_requests(run_id)), 1)
            with self.assertRaises(state.DuplicateError):
                other.add_request(run_id, "extract", "req-1")

    def test_file_that_is_not_a_database_is_refused(self):
        self.state_dir.mkdir(parents=True)
        path = self.state_dir / "state.db"
        content = b"this is not a database file. " * 40
        path.write_bytes(content)
        with self.assertRaises(DreamError):
            state.StateStore()
        self.assertEqual(path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
