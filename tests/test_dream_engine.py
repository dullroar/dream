"""Tests for the run engine: state machine, artifacts and manifest.

Run me when: I change src/dream/engine.py.
"""
import hashlib
import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from dream import engine, state
from dream.errors import DreamError


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_dir = Path(tmp.name) / "state"
        patch = mock.patch.dict(os.environ, {"DREAM_STATE_DIR": str(self.state_dir)})
        patch.start()
        self.addCleanup(patch.stop)

    def open_store(self):
        store = state.StateStore()
        self.addCleanup(store.close)
        return store

    def new_run(self, store, **kwargs):
        values = dict(
            clone_id="clone-a",
            mode="now",
            provider="fake",
            head="a" * 40,
            snapshot_hash="b" * 64,
            worktree_id="worktree-a",
            models={"extract": "fake-small", "consolidate": "fake-large"},
            contract_version="1",
            coverage={"sources": {"repository_memory": "complete"}},
            snapshot={"records": 2},
            chunks=[{"id": "c1"}],
        )
        values.update(kwargs)
        return engine.Run.create(store, **values)

    def finish_phase(self, run, phase):
        run.start_phase(phase, {"requests": [f"{phase}-1"]}, [f"{phase}-1"])
        run.set_phase_state(phase, engine.PHASE_SUBMITTED, batch_id=f"batch-{phase}")
        run.store_results(phase, {"results": [f"{phase}-1"]})
        run.mark_parsed(phase)

    # ----- required tests

    def test_state_transitions(self):
        store = self.open_store()
        run = self.new_run(store)
        self.assertEqual(run.state, engine.PREPARED)
        self.assertEqual(
            set(engine.RUN_STATES),
            {"prepared", "submitted", "running", "partially_completed", "failed", "expired",
             "cancelled", "validating", "ready_for_review", "stale", "applied"},
        )
        self.assertEqual(engine.PHASES, ("extract", "consolidate", "critique"))
        # Each target state in the table is a state with its own entry.
        for table in (engine.RUN_TRANSITIONS, engine.PHASE_TRANSITIONS, engine.REQUEST_TRANSITIONS):
            for after in table.values():
                self.assertLessEqual(after, set(table))

        run.transition(engine.SUBMITTED)
        run.transition(engine.RUNNING)
        run.transition(engine.PARTIALLY_COMPLETED)
        run.transition(engine.RUNNING)
        self.assertEqual(store.get_run(run.run_id)["state"], "running")
        for phase in engine.PHASES:
            self.finish_phase(run, phase)
            self.assertEqual(run.phase_state(phase), engine.PHASE_PARSED)
        run.transition(engine.VALIDATING)
        run.transition(engine.READY_FOR_REVIEW)
        self.assertIsNone(store.get_run(run.run_id)["finished_at"])
        run.transition(engine.APPLIED)
        row = store.get_run(run.run_id)
        self.assertEqual(row["state"], "applied")
        self.assertIsNotNone(row["finished_at"])

        # Request states are separate from the phase states.
        self.assertEqual(run.request_state("extract-1"), engine.REQUEST_PENDING)
        run.set_request_state("extract-1", engine.REQUEST_SUBMITTED)
        run.set_request_state("extract-1", engine.REQUEST_SUCCEEDED, input_tokens=5)
        self.assertEqual(store.get_request(run.run_id, "extract-1")["state"], "succeeded")
        self.assertEqual(run.phase_state("extract"), engine.PHASE_PARSED)

        # Each permitted transition of the table works from a run in that state.
        for old, after in engine.RUN_TRANSITIONS.items():
            for new in after:
                if new == engine.VALIDATING:
                    continue  # This transition needs parsed phases. It is tested above.
                other = self.new_run(store)
                store.set_run_state(other.run_id, old)
                other.transition(new)
                self.assertEqual(other.state, new)

    def test_invalid_transition_rejected(self):
        store = self.open_store()
        run = self.new_run(store)
        for new in (engine.APPLIED, engine.READY_FOR_REVIEW, engine.VALIDATING, engine.PREPARED,
                    "no_such_state"):
            with self.assertRaises(DreamError):
                run.transition(new)
            self.assertEqual(run.state, engine.PREPARED)
        # Each transition that is not in the table raises, and the state stays.
        for old, after in engine.RUN_TRANSITIONS.items():
            store.set_run_state(run.run_id, old)
            for new in set(engine.RUN_STATES) - after:
                with self.assertRaises(DreamError, msg=f"{old} -> {new}"):
                    run.transition(new)
                self.assertEqual(run.state, old)
        # A final state has no way out.
        for final in ("failed", "expired", "cancelled", "stale", "applied"):
            self.assertEqual(engine.RUN_TRANSITIONS[final], frozenset())

        # The run cannot go to `validating` before all phases are parsed.
        other = self.new_run(store)
        other.transition(engine.RUNNING)
        self.finish_phase(other, "extract")
        with self.assertRaises(DreamError):
            other.transition(engine.VALIDATING)
        self.assertEqual(other.state, engine.RUNNING)

        # Phase and request transitions use their own tables.
        with self.assertRaises(DreamError):
            other.set_phase_state("extract", engine.PHASE_RUNNING)
        with self.assertRaises(DreamError):
            other.set_phase_state("critique", engine.PHASE_SUBMITTED)  # did not start
        other.set_request_state("extract-1", engine.REQUEST_SUCCEEDED)
        with self.assertRaises(DreamError):
            other.set_request_state("extract-1", engine.REQUEST_PENDING)
        with self.assertRaises(DreamError):
            other.set_request_state("no-such-request", engine.REQUEST_SUBMITTED)

    def test_resume_after_crash(self):
        store = self.open_store()
        run = self.new_run(store, snapshot=None, chunks=None)
        run_id = run.run_id
        self.assertEqual(run.next_step().action, engine.ACTION_PREPARE)
        run.write_artifact(engine.SNAPSHOT, {"records": 2})
        run.write_artifact(engine.CHUNKS, [{"id": "c1"}])
        self.assertEqual(run.next_step()[:2], (engine.ACTION_BUILD_REQUESTS, "extract"))
        run.start_phase("extract", {"requests": ["r1"]}, ["r1"])
        self.assertEqual(run.next_step()[:2], (engine.ACTION_SUBMIT, "extract"))
        run.transition(engine.SUBMITTED)
        run.set_phase_state("extract", engine.PHASE_SUBMITTED, batch_id="batch-1")
        self.assertEqual(run.next_step()[:2], (engine.ACTION_POLL, "extract"))
        # The process writes the results file and stops before the database changes.
        run.write_artifact(engine.results_name("extract"), {"results": ["r1"]})
        store.close()
        del run, store

        # A new process has only the database and the artifacts.
        store = self.open_store()
        run = engine.Run.open(store, run_id)
        self.assertEqual(run.state, engine.SUBMITTED)
        self.assertEqual(run.phase_state("extract"), engine.PHASE_SUBMITTED)
        self.assertEqual(store.get_phase(run_id, "extract")["batch_id"], "batch-1")
        self.assertEqual(engine.next_step(run)[:2], (engine.ACTION_PARSE_RESULTS, "extract"))
        self.assertEqual(run.mark_parsed("extract"), {"results": ["r1"]})
        self.assertEqual(run.phase_state("extract"), engine.PHASE_PARSED)
        self.assertEqual(run.next_step()[:2], (engine.ACTION_BUILD_REQUESTS, "consolidate"))

        # A stop after the requests file and before the phase row: the phase starts again.
        run.write_artifact(engine.requests_name("consolidate"), {"requests": ["old"]})
        self.assertEqual(run.next_step()[:2], (engine.ACTION_BUILD_REQUESTS, "consolidate"))
        run.start_phase("consolidate", {"requests": ["r2"]}, ["r2"])
        self.assertEqual(
            run.read_artifact(engine.requests_name("consolidate")), {"requests": ["r2"]})
        run.transition(engine.RUNNING)
        run.set_phase_state("consolidate", engine.PHASE_RUNNING)
        run.set_phase_state("consolidate", engine.PHASE_FAILED, error="provider error")
        store.close()

        store = self.open_store()
        run = engine.Run.open(store, run_id)
        self.assertEqual(run.next_step()[:2], (engine.ACTION_RETRY_PHASE, "consolidate"))
        run.start_phase("consolidate", {"requests": ["r2"]}, ["r2"])  # the same request id is safe
        self.assertEqual(len(store.list_requests(run_id, "consolidate")), 1)
        run.set_phase_state("consolidate", engine.PHASE_RUNNING)
        run.store_results("consolidate", {"results": ["r2"]})
        self.assertEqual(run.next_step()[:2], (engine.ACTION_PARSE_RESULTS, "consolidate"))
        run.mark_parsed("consolidate")
        self.finish_phase(run, "critique")
        self.assertEqual(run.next_step().action, engine.ACTION_VALIDATE)
        run.transition(engine.VALIDATING)
        store.close()

        store = self.open_store()
        run = engine.Run.open(store, run_id)
        self.assertEqual(run.next_step().action, engine.ACTION_VALIDATE)
        run.transition(engine.READY_FOR_REVIEW)
        self.assertEqual(run.next_step().action, engine.ACTION_REVIEW)
        run.transition(engine.STALE)
        self.assertEqual(run.next_step().action, engine.ACTION_NONE)

        with self.assertRaises(DreamError):
            engine.Run.open(store, engine.new_run_id())
        with self.assertRaises(DreamError):
            engine.Run.open(store, "../outside")

    def test_phase_needs_upstream_results(self):
        store = self.open_store()
        run = self.new_run(store)
        run.transition(engine.RUNNING)
        for phase in ("consolidate", "critique"):
            with self.assertRaises(DreamError):
                run.start_phase(phase, {"requests": []})
            self.assertIsNone(run.phase_state(phase))
            self.assertFalse(run.has_artifact(engine.requests_name(phase)))

        run.start_phase("extract", {"requests": ["r1"]}, ["r1"])
        run.set_phase_state("extract", engine.PHASE_RUNNING)
        with self.assertRaises(DreamError):
            run.start_phase("consolidate", {"requests": []})
        # The results cannot be marked as stored or parsed while no results file exists.
        with self.assertRaises(DreamError):
            run.set_phase_state("extract", engine.PHASE_RESULTS_STORED)
        with self.assertRaises(DreamError):
            run.mark_parsed("extract")
        self.assertEqual(run.phase_state("extract"), engine.PHASE_RUNNING)

        # Stored and not parsed is not sufficient.
        run.store_results("extract", {"results": ["r1"]})
        self.assertEqual(run.phase_state("extract"), engine.PHASE_RESULTS_STORED)
        with self.assertRaises(DreamError):
            run.start_phase("consolidate", {"requests": []})
        self.assertIsNone(run.phase_state("consolidate"))

        # A results file that is not JSON cannot be parsed.
        path = run.artifact_path(engine.results_name("extract"))
        good = path.read_bytes()
        path.write_bytes(b"{not json")
        with self.assertRaises(DreamError):
            run.mark_parsed("extract")
        self.assertEqual(run.phase_state("extract"), engine.PHASE_RESULTS_STORED)
        path.write_bytes(good)

        run.mark_parsed("extract")
        run.start_phase("consolidate", {"requests": ["r2"]}, ["r2"])
        self.assertEqual(run.phase_state("consolidate"), engine.PHASE_PENDING)
        with self.assertRaises(DreamError):
            run.start_phase("critique", {"requests": []})

        # A parsed state without the results file is not sufficient.
        self.finish_phase_from_pending(run, "consolidate")
        run.artifact_path(engine.results_name("consolidate")).unlink()
        with self.assertRaises(DreamError):
            run.start_phase("critique", {"requests": []})

        # No phase starts in a run that is in a final state.
        other = self.new_run(store)
        other.transition(engine.CANCELLED)
        with self.assertRaises(DreamError):
            other.start_phase("extract", {"requests": []})
        with self.assertRaises(DreamError):
            other.start_phase("no_such_phase", {"requests": []})

    def finish_phase_from_pending(self, run, phase):
        run.set_phase_state(phase, engine.PHASE_RUNNING)
        run.store_results(phase, {"results": []})
        run.mark_parsed(phase)

    def test_artifacts_are_private(self):
        store = self.open_store()
        run = self.new_run(store)
        run.transition(engine.RUNNING)
        self.finish_phase(run, "extract")
        self.assertEqual(run.directory, self.state_dir / "runs" / run.run_id)
        names = {path.name for path in run.directory.iterdir()}
        self.assertEqual(
            names,
            {"snapshot.json", "chunks.json", "requests-extract.json", "results-extract.json",
             "manifest.json"},
        )  # No temporary file stays.
        if os.name == "posix":
            self.assertEqual((self.state_dir / "runs").stat().st_mode & 0o777, 0o700)
            self.assertEqual(run.directory.stat().st_mode & 0o777, 0o700)
            for path in run.directory.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600, path.name)

        # A file with a wide mode becomes private again when it is written again.
        path = run.artifact_path(engine.CHUNKS)
        if os.name == "posix":
            os.chmod(path, 0o644)
        run.write_artifact(engine.CHUNKS, [{"id": "c2"}])
        self.assertEqual(run.read_artifact(engine.CHUNKS), [{"id": "c2"}])
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

        # Only the known names are permitted. No name can leave the run directory.
        for name in ("other.json", "../snapshot.json", "requests-other.json", "manifest.json"):
            with self.assertRaises(DreamError):
                run.write_artifact(name, {})
        with self.assertRaises(DreamError):
            run.write_artifact(engine.CHUNKS, {"bad": object()})
        self.assertEqual(run.read_artifact(engine.CHUNKS), [{"id": "c2"}])

        # A write that fails leaves the old file and no temporary file.
        with mock.patch("dream.engine.os.replace", side_effect=OSError("no space")):
            with self.assertRaises(DreamError):
                run.write_artifact(engine.CHUNKS, [{"id": "c3"}])
        self.assertEqual(run.read_artifact(engine.CHUNKS), [{"id": "c2"}])
        self.assertEqual({path.name for path in run.directory.iterdir()}, names)

    def test_manifest_has_hashes(self):
        store = self.open_store()
        secret_like = "-".join(["sk", "test", "0123456789abcdef"])
        run = self.new_run(store, snapshot={"records": [{"text": "raw source text " + secret_like}]})
        run.transition(engine.RUNNING)
        self.finish_phase(run, "extract")
        manifest = json.loads((run.directory / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest, run.manifest())
        self.assertEqual(manifest["run_id"], run.run_id)
        self.assertEqual(manifest["repository"]["clone_id"], "clone-a")
        self.assertEqual(manifest["repository"]["worktree_id"], "worktree-a")
        self.assertEqual(manifest["head"], "a" * 40)
        self.assertEqual(manifest["snapshot_hash"], "b" * 64)
        self.assertEqual(manifest["mode"], "now")
        self.assertEqual(manifest["provider"], "fake")
        self.assertEqual(manifest["models"], {"extract": "fake-small", "consolidate": "fake-large"})
        self.assertEqual(manifest["contract_version"], "1")
        self.assertEqual(manifest["coverage"], {"sources": {"repository_memory": "complete"}})
        self.assertEqual(manifest["phases"], list(engine.PHASES))

        # The manifest has the hash of each artifact file, and not of itself.
        files = {p.name for p in run.directory.iterdir()} - {"manifest.json"}
        self.assertEqual(set(manifest["artifacts"]), files)
        self.assertEqual(len(files), 4)
        for name in files:
            data = (run.directory / name).read_bytes()
            self.assertEqual(manifest["artifacts"][name]["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(manifest["artifacts"][name]["bytes"], len(data))

        # A new write changes the hash in the manifest.
        before = manifest["artifacts"]["chunks.json"]["sha256"]
        returned = run.write_artifact(engine.CHUNKS, [{"id": "c9"}])
        after = run.manifest()["artifacts"]["chunks.json"]["sha256"]
        self.assertNotEqual(before, after)
        self.assertEqual(returned, after)

        # The manifest has no raw content and no credential.
        text = (run.directory / "manifest.json").read_text(encoding="utf-8")
        self.assertNotIn("raw source text", text)
        self.assertNotIn(secret_like, text)
        with self.assertRaises(DreamError):
            self.new_run(store, coverage={"note": "x" * 501})

        # Approvals and the hashes of applied files come later.
        self.assertEqual(manifest["approvals"], [])
        self.assertEqual(manifest["applied_files"], [])
        run.record_approvals([{"action_id": "act-1", "decision": "approve"}])
        run.record_applied("memory/topic.md", "c" * 64, "d" * 64)
        run.record_applied("memory/new.md", None, "e" * 64)
        with self.assertRaises(DreamError):
            run.record_applied("memory/topic.md", "not a hash", "d" * 64)
        manifest = run.manifest()
        self.assertEqual(manifest["approvals"], [{"action_id": "act-1", "decision": "approve"}])
        self.assertEqual(
            manifest["applied_files"],
            [{"path": "memory/topic.md", "before": "c" * 64, "after": "d" * 64},
             {"path": "memory/new.md", "before": None, "after": "e" * 64}],
        )
        self.assertEqual(manifest["artifacts"]["chunks.json"]["sha256"], after)

    # ----- more tests

    def test_run_id_format(self):
        run_id = engine.new_run_id(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
        self.assertRegex(run_id, r"^20260102T030405Z-[0-9a-f]{6}$")
        ids = {engine.new_run_id() for _ in range(50)}
        self.assertEqual(len(ids), 50)
        for item in ids:
            self.assertTrue(re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{6}", item), item)
        store = self.open_store()
        run = self.new_run(store)
        self.assertRegex(run.run_id, r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
        self.assertEqual(store.get_run(run.run_id)["state"], "prepared")
        with self.assertRaises(DreamError):
            self.new_run(store, run_id=run.run_id)

    def test_run_with_fewer_phases(self):
        store = self.open_store()
        run = self.new_run(store, phases=["extract", "consolidate"])
        run.transition(engine.RUNNING)
        self.finish_phase(run, "extract")
        self.finish_phase(run, "consolidate")
        self.assertEqual(run.next_step().action, engine.ACTION_VALIDATE)
        with self.assertRaises(DreamError):
            run.start_phase("critique", {"requests": []})
        run.transition(engine.VALIDATING)
        with self.assertRaises(DreamError):
            self.new_run(store, phases=["consolidate", "extract"])
        with self.assertRaises(DreamError):
            self.new_run(store, phases=[])


if __name__ == "__main__":
    unittest.main()
