"""Tests for the synthetic demonstration.

Run me when: I change src/dream/demo.py, or a module of the immediate pipeline
(adapters, prepare, request builder, phases, validation, review).

The demonstration runs the full immediate pipeline with the fake provider. No
test uses the network or a model. All data is synthetic and is made in a
temporary directory.
"""
import contextlib
import io
import json
import os
import socket
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from dream import demo, engine, review

EVIDENCE = "E-"


class DemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.holder = holder
        cls.tmp = Path(os.path.realpath(holder.name))
        cls.saved = {name: os.environ.get(name) for name in ("DREAM_CONFIG_DIR", "DREAM_STATE_DIR", "HOME")}
        cls.attempts = []

        def refuse(*args, **kwargs):
            cls.attempts.append(args[:1])
            raise OSError("the demonstration must make no network call")

        with mock.patch.object(socket.socket, "connect", refuse), mock.patch.object(
            socket, "create_connection", refuse
        ), mock.patch.object(urllib.request, "urlopen", refuse):
            cls.result = demo.run_demo(cls.tmp / "out", cls.tmp / "work")

    @classmethod
    def tearDownClass(cls):
        cls.holder.cleanup()

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            env.pop(name, None)
        return subprocess.run(
            ["git", *args],
            cwd=str(self.result.repo),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )

    def sources_of(self, action):
        return {self.result.evidence[item][0] for item in action["evidence_ids"]}

    def only_action(self, case):
        found = self.result.actions_for(case)
        self.assertEqual(len(found), 1, f"case {case.name}: {found}")
        return found[0]

    # ----- required tests

    def test_demo_reconciles_three_agent_sources_and_nested_memory(self):
        result = self.result
        self.assertEqual(result.state, engine.READY_FOR_REVIEW)
        coverage = {item["source"]: item for item in result.manifest["coverage"]}
        for source in (*demo.AGENT_SOURCES, demo.SOURCE_MEMORY, demo.SOURCE_GIT):
            self.assertIn(source, coverage)
            self.assertGreater(coverage[source]["read"], 0, source)

        # One action has evidence from the three agents.
        shared = self.only_action(demo.CASE_BY_NAME[demo.CASE_SHARED_LESSON])
        self.assertEqual(self.sources_of(shared), set(demo.AGENT_SOURCES))
        self.assertEqual(shared["kind"], "add")
        self.assertTrue(shared["in_patch"])

        # The nested file of memory/ is read and gets its own action.
        nested = self.only_action(demo.CASE_BY_NAME[demo.CASE_NESTED])
        self.assertEqual(nested["target"], "memory/area/topic.md")
        self.assertEqual(nested["kind"], "modify")
        self.assertIsNotNone(nested["preimage_sha256"])
        self.assertEqual(self.sources_of(nested), {demo.SOURCE_MEMORY})
        nested_ids = {
            identifier
            for identifier, (source, _) in result.evidence.items()
            if source == demo.SOURCE_MEMORY
        }
        self.assertTrue(set(nested["evidence_ids"]) <= nested_ids)

    def test_demo_patch_applies(self):
        result = self.result
        self.assertTrue(result.patch_applies, result.patch_check)
        patch = result.patch.read_text(encoding="utf-8")
        for case in demo.CASES:
            self.assertIn(f"b/{case.target}", patch, case.name)
        # Git accepts the patch in the demonstration repository.
        check = self.git("apply", "--check", str(result.patch))
        self.assertEqual(check.returncode, 0, check.stderr)
        # The demonstration did not change the repository.
        self.assertEqual(self.git("status", "--porcelain").stdout.strip(), "")
        # The three files are in the output directory.
        for name in (review.REPORT_FILE, review.MANIFEST_FILE, review.PATCH_FILE):
            self.assertTrue((self.tmp / "out" / name).is_file(), name)
        data = json.loads((self.tmp / "out" / review.MANIFEST_FILE).read_text(encoding="utf-8"))
        self.assertEqual(data["result"], review.CHANGES_PROPOSED)
        self.assertEqual(data["summary"]["in_patch"], len(demo.CASES))

    def test_demo_makes_no_network_call(self):
        result = self.result
        self.assertEqual(self.attempts, [])
        calls = result.provider_calls
        self.assertGreater(calls["send"], 0)
        self.assertEqual(sum(calls.values()), calls["send"])
        self.assertEqual(result.rule_requests.get("extract", 0) + result.rule_requests.get("consolidate", 0)
                         + result.rule_requests.get("critique", 0), calls["send"])
        # The demonstration restored the environment of the process.
        for name, value in self.saved.items():
            self.assertEqual(os.environ.get(name), value, name)
        # The run is in the temporary state directory, not in the state of the user.
        self.assertTrue((self.tmp / "work" / "state").is_dir())
        self.assertTrue((self.tmp / "work" / "config").is_dir())

    def test_demo_finds_each_planted_case(self):
        result = self.result
        data = result.manifest
        self.assertEqual(data["rejected_by_validation"], [])
        self.assertEqual(len(data["actions"]), len(demo.CASES))
        for case in demo.CASES:
            with self.subTest(case=case.name):
                action = self.only_action(case)
                self.assertEqual(action["kind"], case.kind)
                self.assertTrue(action["applicable"])
                self.assertTrue(action["in_patch"])
                self.assertTrue(action["evidence_ids"])
                for identifier in action["evidence_ids"]:
                    self.assertTrue(identifier.startswith(EVIDENCE))
                    self.assertIn(identifier, result.evidence)
                self.assertEqual(self.sources_of(action), set(case.sources))

        trust = {identifier: value[1] for identifier, value in result.evidence.items()}
        lesson = self.only_action(demo.CASE_BY_NAME[demo.CASE_TRANSCRIPT_LESSON])
        self.assertEqual({trust[item] for item in lesson["evidence_ids"]}, {"transcript"})
        procedure = self.only_action(demo.CASE_BY_NAME[demo.CASE_PROCEDURE])
        self.assertGreaterEqual(len(procedure["evidence_ids"]), demo.MIN_REPEATS)
        self.assertEqual({trust[item] for item in procedure["evidence_ids"]}, {"transcript"})
        conflict = self.only_action(demo.CASE_BY_NAME[demo.CASE_CONTRADICTION])
        self.assertTrue(conflict["conflicts_needing_human"])
        self.assertIn("agent_memory", {trust[item] for item in conflict["evidence_ids"]})
        deleted = self.only_action(demo.CASE_BY_NAME[demo.CASE_DELETED_FILE])
        self.assertEqual(deleted["lines_removed"], 1)

        report = result.report.read_text(encoding="utf-8")
        for case in demo.CASES:
            self.assertIn(case.target, report)
        self.assertIn(review.SECTION_CONFLICTS, report)

    # ----- more tests

    def test_main_prints_the_result(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as holder:
            with contextlib.redirect_stdout(out):
                code = demo.main(["--out", str(Path(holder) / "out")])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("the patch applies", text)
        for case in demo.CASES:
            self.assertIn(case.name, text)
        self.assertIn("does not prove the quality of a real model", text)

    def test_work_directory_must_be_empty(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as holder:
            work = Path(holder) / "work"
            work.mkdir()
            (work / "file.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(demo.DreamError):
                demo.run_demo(Path(holder) / "out", work)


if __name__ == "__main__":
    unittest.main()
