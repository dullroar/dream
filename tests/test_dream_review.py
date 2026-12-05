"""Tests for the report, the action manifest and the patch.

Run me when: I change src/dream/review.py or src/dream/commands/review.py.

Each secret-like string is built at run time from parts, so that no tracked
file contains a complete one.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import cli, engine, redact, review, state, validation
from dream.commands import review as review_command
from dream.config import Config
from dream.errors import EXIT_OK, DreamError, UsageError

EVIDENCE = "E-00000000000000a1"
OTHER_EVIDENCE = "E-00000000000000b2"
BODY = "a1B2c3D4e5F6g7H8" * 3
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
GIT_LOCATION_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")

FACT = "---\ngist: \"Read me when: you test.\"\n---\n\nOne.\nTwo.\nThree.\n"
FACT_NEW = FACT.replace("Two.\n", "Two and a half.\n")
NEW_FILE = "---\ngist: \"Read me when: you add.\"\n---\n\nA new fact.\n"
OLD_LINES = 6


def removed_secret():
    """A secret-like value that is in a file that an action removes."""
    return "sk-" + "ant-" + BODY


def added_secret():
    """A secret-like value that the model output has in new text and in a rationale."""
    return "sk-" + "ant-" + BODY[::-1]


def old_text():
    return "---\ngist: \"Read me when: never.\"\n---\n\napi_key = " + removed_secret() + "\nOld fact.\n"


def make_config():
    return SimpleNamespace(
        repository=SimpleNamespace(memory_directory="memory"),
        escalation=SimpleNamespace(high_risk_actions=("forget",)),
    )


def make_action(kind, target, content="", **changes):
    action = {
        "operation": "remember",
        "kind": kind,
        "target": target,
        "new_target": "",
        "content": content,
        "rationale": "The sessions show this fact.",
        "evidence_ids": [EVIDENCE],
        "risk": "low",
        "confidence": 0.9,
        "depends_on": [],
        "conflicts_needing_human": [],
    }
    action.update(changes)
    return action


def make_info(**changes):
    info = {
        "run_id": "20260102T030405Z-abcdef",
        "state": "ready_for_review",
        "repository": {"clone_id": "clone-1", "worktree_id": "tree-1", "repo_root": "REPO"},
        "head": "1" * 40,
        "snapshot_hash": "2" * 64,
        "mode": "now",
        "provider": "fake",
        "models": {"extraction": "small-model", "consolidation": "large-model"},
        "contract_version": "1",
        "coverage": [
            {"source": "repository_memory", "status": "complete", "reason": "", "found": 4, "read": 4, "excluded": 0},
            {"source": "codex", "status": "unavailable", "reason": "the directory does not exist", "found": 0, "read": 0, "excluded": 0},
        ],
    }
    info.update(changes)
    return info


def headings(report, marks="## "):
    return [line[len(marks):] for line in report.split("\n") if line.startswith(marks)]


def section(report, name):
    """Return the text of one section of the report."""
    start = report.index(f"\n## {name}\n")
    end = report.find("\n## ", start + 1)
    return report[start: end if end != -1 else len(report)]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        env = mock.patch.dict(
            os.environ,
            {"DREAM_STATE_DIR": str(self.tmp / "state"), "DREAM_CONFIG_DIR": str(self.tmp / "config")},
        )
        env.start()
        self.addCleanup(env.stop)
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.write("memory/fact.md", FACT)
        self.write("memory/old.md", old_text())
        self.write("memory/move.md", "Move me.\n")
        self.write("docs/guide.md", "A guide.\n")
        self.identity = SimpleNamespace(root=str(self.root))
        self.snapshot = SimpleNamespace(records=[{"evidence_id": EVIDENCE}, {"evidence_id": OTHER_EVIDENCE}])

    # ----- helpers

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def git(self, *args):
        env = {name: value for name, value in os.environ.items() if name not in GIT_LOCATION_VARIABLES}
        return subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=str(self.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )

    def standard_actions(self):
        return [
            make_action(
                "modify",
                "memory/fact.md",
                FACT_NEW,
                conflicts_needing_human=["The specification says 2. The code says 2.5."],
                confidence=0.4,
            ),
            make_action("add", "memory/new.md", NEW_FILE, evidence_ids=[EVIDENCE, OTHER_EVIDENCE]),
            make_action("remove", "memory/old.md", operation="forget", evidence_ids=[OTHER_EVIDENCE], risk="high"),
            make_action("move", "memory/move.md", new_target="memory/sub/moved.md", depends_on=[1]),
            make_action("modify", "docs/guide.md", "A better guide.\n", rationale="The guide is out of date."),
            make_action("add", "/outside/of/the/repository.md", "text\n"),
        ]

    def validate(self, actions):
        return validation.validate_actions(None, actions, self.snapshot, self.identity, make_config())

    def review(self, actions=None, **options):
        result = self.validate(self.standard_actions() if actions is None else actions)
        options.setdefault("now", NOW)
        return review.write_review(self.out, make_info(), result, **options), result

    def by_target(self, files, target):
        return next(action for action in files.data["actions"] if action["target"] == target)

    # ----- the required tests

    def test_report_sections(self):
        files, _ = self.review(
            exclusions=[
                {"evidence_id": "E-9", "source": "claude_code", "locator": "session-1", "reason": "secret", "kinds": ["api-key"]}
            ],
            costs=[{"phase": "extract", "estimated": 0.5, "actual": 0.25, "currency": "USD", "price_date": "2026-01-01"}],
            requests=[{"phase": "extract", "input_tokens": 1200, "output_tokens": 300}],
            estimate={"phases": [{"phase": "extract", "requests": 1, "input_tokens": 1500, "output_tokens": 900}]},
        )
        report = files.report.read_text(encoding="utf-8")
        self.assertEqual(report, files.report_text)
        self.assertEqual(headings(report), list(review.SECTIONS))
        self.assertEqual(
            list(review.SECTIONS),
            [
                "Repository, HEAD and snapshot",
                "Mode, provider and models",
                "Source coverage and exclusions",
                "Summary of changes",
                "Proposed actions",
                "Conflicts that need a human decision",
                "Recommendations that the tool does not apply",
                "Estimated and actual cost and token counts",
                "Remaining actions for the user",
            ],
        )
        self.assertIn("Result: **changes proposed**", report)

        first = section(report, review.SECTION_REPOSITORY)
        for value in ("REPO", "1" * 40, "2" * 64, "20260102T030405Z-abcdef"):
            self.assertIn(value, first)
        mode = section(report, review.SECTION_MODE)
        for value in ("`now`", "`fake`", "small-model", "large-model"):
            self.assertIn(value, mode)
        coverage = section(report, review.SECTION_COVERAGE)
        self.assertIn("`repository_memory`: complete (found 4, read 4, excluded 0)", coverage)
        self.assertIn("`codex`: unavailable", coverage)
        self.assertIn("the directory does not exist", coverage)
        self.assertIn("`session-1`", coverage)
        self.assertIn("`api-key`", coverage)
        summary = section(report, review.SECTION_SUMMARY)
        self.assertIn("add 1, modify 1, remove 1, move 1", summary)
        self.assertIn("failed the validation: 1.", summary)
        self.assertIn(validation.REJECT_PATH, summary)

        # Each proposed action has all its parts.
        actions = section(report, review.SECTION_ACTIONS)
        applicable = [action for action in files.data["actions"] if action["applicable"]]
        self.assertEqual(len(applicable), 4)
        self.assertEqual(headings(actions, "### "), [action["action_id"] for action in applicable])
        for action in applicable:
            start = actions.index(f"### {action['action_id']}\n")
            end = actions.find("\n### ", start)
            part = actions[start: end if end != -1 else len(actions)]
            for label in ("- Identifier:", "- Operation:", "- Target:", "- Rationale:", "- Evidence:", "- Confidence:", "- Risk:", "- Diff:"):
                self.assertIn(label, part)
            self.assertIn(f"`{action['target']}`", part)
            self.assertIn(f"`{action['operation']}`", part)
            for evidence in action["evidence_ids"]:
                self.assertIn(f"`{evidence}`", part)
            self.assertIn(f"diff --git a/{action['target']}", part)
        self.assertIn("-Two.", actions)
        self.assertIn("+Two and a half.", actions)
        self.assertIn("- Confidence: 0.40", actions)
        self.assertNotIn("docs/guide.md", actions)

        conflicts = section(report, review.SECTION_CONFLICTS)
        self.assertIn("> The specification says 2. The code says 2.5.", conflicts)
        self.assertIn(self.by_target(files, "memory/fact.md")["action_id"], conflicts)
        recommendations = section(report, review.SECTION_RECOMMENDATIONS)
        self.assertIn("`docs/guide.md`", recommendations)
        self.assertIn("The guide is out of date.", recommendations)
        self.assertIn("does not apply", recommendations)
        cost = section(report, review.SECTION_COST)
        self.assertIn("0.5000 USD", cost)
        self.assertIn("0.2500 USD", cost)
        self.assertIn("Actual input tokens: 1200", cost)
        self.assertIn("Actual output tokens: 300", cost)
        self.assertIn("| 1500 | 900 |", cost)
        remaining = section(report, review.SECTION_REMAINING)
        self.assertIn("dream review --run 20260102T030405Z-abcdef --approve", remaining)
        self.assertIn("dream apply --run 20260102T030405Z-abcdef --all-approved", remaining)

    def test_manifest_fields(self):
        files, result = self.review()
        data = json.loads(files.manifest.read_text(encoding="utf-8"))
        self.assertEqual(data, files.data)
        self.assertEqual(data["result"], review.CHANGES_PROPOSED)
        self.assertEqual(data["run"]["head"], "1" * 40)
        self.assertEqual(len(data["actions"]), 5)
        required = (
            "action_id",
            "operation",
            "kind",
            "target",
            "preimage_sha256",
            "rationale",
            "evidence_ids",
            "risk",
            "depends_on",
            "review_state",
        )
        for action, validated in zip(data["actions"], result.validated):
            for name in required:
                self.assertIn(name, action)
            self.assertEqual(action["action_id"], validated["action_id"])
            self.assertRegex(action["action_id"], r"^A-[0-9a-f]{16}$")
            self.assertEqual(action["review_state"], review.STATE_PENDING)
            self.assertNotIn("content", action)
            self.assertNotIn("diff", action)

        modify = data["actions"][0]
        self.assertEqual((modify["operation"], modify["kind"], modify["target"]), ("remember", "modify", "memory/fact.md"))
        self.assertEqual(modify["preimage_sha256"], hashlib.sha256(FACT.encode("utf-8")).hexdigest())
        self.assertEqual(modify["rationale"], "The sessions show this fact.")
        self.assertEqual(modify["risk"], "low")
        self.assertEqual(modify["confidence"], 0.4)
        add = data["actions"][1]
        self.assertIsNone(add["preimage_sha256"])
        self.assertEqual(add["evidence_ids"], [EVIDENCE, OTHER_EVIDENCE])
        remove = data["actions"][2]
        self.assertEqual((remove["operation"], remove["kind"], remove["risk"]), ("forget", "remove", "high"))
        move = data["actions"][3]
        self.assertEqual(move["new_target"], "memory/sub/moved.md")
        self.assertEqual(move["depends_on"], [add["action_id"]])
        recommend = data["actions"][4]
        self.assertEqual(recommend["kind"], "recommend")
        self.assertIs(recommend["applicable"], False)
        self.assertIs(recommend["in_patch"], False)
        self.assertEqual([action["in_patch"] for action in data["actions"][:4]], [True] * 4)
        self.assertEqual(data["summary"]["rejected_by_validation"], 1)
        self.assertEqual(data["rejected_by_validation"][0]["reasons"][0]["code"], validation.REJECT_PATH)

        # The identifiers are stable: a second review of the same input gives the same ones.
        again, _ = self.review()
        self.assertEqual([a["action_id"] for a in again.data["actions"]], [a["action_id"] for a in data["actions"]])

        # A decision of the user stays when the files are written again.
        states = review.decide({}, data["actions"], approve=[modify["action_id"]], reject=[add["action_id"]])
        decided, _ = self.review(states=states)
        self.assertEqual(decided.data["actions"][0]["review_state"], review.STATE_APPROVED)
        self.assertEqual(decided.data["actions"][1]["review_state"], review.STATE_REJECTED)
        kept, _ = self.review()
        self.assertEqual(
            [a["review_state"] for a in kept.data["actions"]],
            ["approved", "rejected", "pending", "pending", "pending"],
        )
        # The rejected action and the action that depends on it are not in the patch.
        self.assertEqual([a["in_patch"] for a in kept.data["actions"]], [True, False, True, False, False])
        self.assertEqual(kept.data["actions"][1]["not_in_patch_reason"], review.SKIP_REJECTED)
        self.assertEqual(kept.data["actions"][3]["not_in_patch_reason"], review.SKIP_DEPENDENCY)
        self.assertNotIn("memory/new.md", kept.patch.read_text(encoding="utf-8"))

    def test_diff_is_unified_and_applies(self):
        self.assertEqual(self.git("init", "-q").returncode, 0)
        self.git("add", "-A")
        self.assertEqual(self.git("commit", "-q", "-m", "first").returncode, 0)
        files, _ = self.review()
        patch = files.patch.read_bytes().decode("utf-8")
        self.assertEqual(patch, files.patch_text)
        self.assertEqual(patch.count("diff --git "), 4)
        self.assertIn("--- a/memory/fact.md\n+++ b/memory/fact.md\n@@ -", patch)
        self.assertIn("--- /dev/null\n+++ b/memory/new.md\n@@ -0,0 +1,", patch)
        self.assertIn("+++ /dev/null\n", patch)
        self.assertIn("rename from memory/move.md\nrename to memory/sub/moved.md\n", patch)
        self.assertNotIn("docs/guide.md", patch)
        self.assertNotIn("\r", patch)

        check = self.git("apply", "--check", str(files.patch))
        self.assertEqual(check.returncode, 0, check.stderr)
        done = self.git("apply", str(files.patch))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.root / "memory/fact.md").read_bytes().decode("utf-8"), FACT_NEW)
        self.assertEqual((self.root / "memory/new.md").read_bytes().decode("utf-8"), NEW_FILE)
        self.assertFalse((self.root / "memory/old.md").exists())
        self.assertFalse((self.root / "memory/move.md").exists())
        self.assertEqual((self.root / "memory/sub/moved.md").read_bytes().decode("utf-8"), "Move me.\n")
        self.assertEqual((self.root / "docs/guide.md").read_bytes().decode("utf-8"), "A guide.\n")
        # The patch does not apply a second time: the repository changed.
        self.assertNotEqual(self.git("apply", "--check", str(files.patch)).returncode, 0)

    def test_patch_leaves_out_second_action_on_same_path(self):
        self.assertEqual(self.git("init", "-q").returncode, 0)
        actions = [
            make_action("modify", "memory/fact.md", FACT_NEW),
            make_action("modify", "memory/fact.md", FACT + "Four.\n"),
            make_action("add", "memory/no-newline.md", "No line end"),
        ]
        files, _ = self.review(actions)
        self.assertEqual([a["in_patch"] for a in files.data["actions"]], [True, False, True])
        self.assertEqual(files.data["actions"][1]["not_in_patch_reason"], review.SKIP_SAME_PATH)
        self.assertIn(review.SKIP_SAME_PATH, files.report_text)
        self.assertIn("\\ No newline at end of file", files.patch_text)
        check = self.git("apply", "--check", str(files.patch))
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_result_kinds_are_distinct(self):
        self.assertEqual(len(set(review.RESULT_TEXTS.values())), 5)
        self.assertEqual(
            set(review.RESULT_TEXTS.values()),
            {"changes proposed", "no changes proposed", "no new input", "sources unavailable", "processing failed"},
        )
        cases = {
            review.CHANGES_PROPOSED: dict(actions=None),
            review.NO_CHANGES_PROPOSED: dict(actions=[]),
            review.NO_NEW_INPUT: dict(actions=[], result="no_new_input"),
            review.SOURCES_UNAVAILABLE: dict(actions=[], result="sources_unavailable"),
            review.PROCESSING_FAILED: dict(actions=[], failure="The provider gave no result for the phase extract."),
        }
        first_lines = {}
        for kind, case in cases.items():
            with self.subTest(result=kind):
                options = {name: value for name, value in case.items() if name != "actions"}
                files, _ = self.review(case["actions"], **options)
                self.assertEqual(files.result, kind)
                self.assertEqual(files.data["result"], kind)
                self.assertEqual(files.data["result_text"], review.RESULT_TEXTS[kind])
                line = files.report_text.split("\n")[2]
                self.assertEqual(line, f"Result: **{review.RESULT_TEXTS[kind]}** (`{kind}`)")
                first_lines[kind] = (line, files.report_text.split("\n")[4])
                # The report names this result and no other result.
                for other, text in review.RESULT_TEXTS.items():
                    if other != kind:
                        self.assertNotIn(f"**{text}**", files.report_text)
                self.assertEqual(headings(files.report_text), list(review.SECTIONS))
                if kind != review.CHANGES_PROPOSED:
                    self.assertEqual(files.patch.read_bytes(), b"")
                    self.assertEqual(files.data["actions"], [])
        self.assertEqual(len(set(first_lines.values())), 5)
        self.assertEqual(len({sentence for _, sentence in first_lines.values()}), 5)

        failed, _ = self.review([], failure="The provider gave no result for the phase extract.")
        self.assertIn("> The provider gave no result for the phase extract.", failed.report_text)
        # The names of the orchestrator for the results are accepted.
        self.assertEqual(self.review([], result="failed")[0].result, review.PROCESSING_FAILED)
        # A result that does not agree with the actions is corrected. An unknown result is an error.
        self.assertEqual(self.review([], result="changes_proposed")[0].result, review.NO_CHANGES_PROPOSED)
        self.assertEqual(self.review(None, result="no_changes_proposed")[0].result, review.CHANGES_PROPOSED)
        with self.assertRaises(DreamError):
            self.review([], result="started")
        # All actions failed the validation: no change is proposed, and the report tells why.
        rejected, _ = self.review([make_action("add", "/outside.md", "text\n")])
        self.assertEqual(rejected.result, review.NO_CHANGES_PROPOSED)
        self.assertIn("failed the validation: 1.", rejected.report_text)

    def test_removal_keeps_evidence_reference(self):
        files, result = self.review()
        remove = self.by_target(files, "memory/old.md")
        self.assertEqual(remove["kind"], "remove")
        self.assertEqual(remove["evidence_ids"], [OTHER_EVIDENCE])
        preimage = hashlib.sha256(old_text().encode("utf-8")).hexdigest()
        self.assertEqual(
            remove["removed_text"],
            {
                "locator": f"memory/old.md#L1-L{OLD_LINES}",
                "path": "memory/old.md",
                "first_line": 1,
                "last_line": OLD_LINES,
                "sha256": preimage,
            },
        )
        self.assertEqual(remove["preimage_sha256"], preimage)

        actions = section(files.report_text, review.SECTION_ACTIONS)
        start = actions.index(f"### {remove['action_id']}\n")
        end = actions.find("\n### ", start)
        part = actions[start: end if end != -1 else len(actions)]
        self.assertIn(f"- Evidence: `{OTHER_EVIDENCE}`", part)
        self.assertIn(f"`memory/old.md#L1-L{OLD_LINES}`", part)
        self.assertIn(preimage, part)
        self.assertIn("deleted file mode", part)
        # The report and the manifest do not copy the removed text.
        manifest = files.manifest.read_text(encoding="utf-8")
        for text in (files.report_text, manifest):
            self.assertNotIn("Old fact.", text)
            self.assertNotIn(removed_secret(), text)
            self.assertNotIn("-api_key", text)
        # The patch has the removed lines: `git apply` needs them.
        self.assertIn("-Old fact.\n", files.patch_text)
        # Other actions keep their text in the report.
        self.assertIn("+A new fact.", files.report_text)
        self.assertIsNone(self.by_target(files, "memory/fact.md")["removed_text"])

    def test_context_reduction_is_called_an_estimate(self):
        files, _ = self.review()
        reduction = files.data["context_reduction_estimate"]
        self.assertIs(reduction["is_estimate"], True)
        self.assertIn("estimate", reduction["note"])
        self.assertGreater(reduction["tokens_removed"], 0)
        self.assertGreater(reduction["tokens_added"], 0)
        self.assertEqual(reduction["tokens"], reduction["tokens_removed"] - reduction["tokens_added"])
        lines = [line for line in files.report_text.split("\n") if "Projected change of the context" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("(estimate)", lines[0])
        self.assertIn("estimate, not a guaranteed saving", lines[0])
        self.assertIn(f"approximately {abs(reduction['tokens'])} token(s)", lines[0])
        # Each line of the report that speaks of a reduction or an increase of context has the word.
        for line in files.report_text.split("\n"):
            if "reduction of" in line or "increase of" in line:
                self.assertIn("estimate", line)

        # Only a removal: the reduction is positive. Only an addition: the report says "increase".
        only_remove, _ = self.review([make_action("remove", "memory/old.md")])
        self.assertGreater(only_remove.data["context_reduction_estimate"]["tokens"], 0)
        self.assertIn("a reduction of approximately", only_remove.report_text)
        only_add, _ = self.review([make_action("add", "memory/new.md", NEW_FILE)])
        self.assertLess(only_add.data["context_reduction_estimate"]["tokens"], 0)
        line = next(l for l in only_add.report_text.split("\n") if "an increase of approximately" in l)
        self.assertIn("estimate", line)
        # No action in the patch: the number is zero and the line still has the word.
        empty, _ = self.review([])
        self.assertEqual(empty.data["context_reduction_estimate"]["tokens"], 0)
        self.assertIn("Projected change of the context (estimate)", empty.report_text)

    def test_no_secret_in_report(self):
        secret = added_secret()
        self.assertTrue(redact.redact(secret)[1], "the test value must look like a secret")
        actions = [
            make_action("remove", "memory/old.md"),
            make_action("add", "memory/key.md", f"The key is {secret}\n"),
            make_action(
                "modify",
                "memory/fact.md",
                FACT_NEW,
                rationale=f"A session had the key {secret} in it.",
                conflicts_needing_human=[f"Is {secret} still valid?"],
            ),
            make_action("modify", "docs/guide.md", "New guide.\n", rationale=f"See {secret}."),
            make_action("add", f"../{secret}.md", "text\n"),
        ]
        files, result = self.review(
            actions,
            failure="",
            exclusions=[{"evidence_id": "E-9", "source": "codex", "locator": f"token {secret}", "reason": "secret", "kinds": []}],
        )
        self.assertEqual(len(result.validated), 4)
        report = files.report.read_text(encoding="utf-8")
        manifest = files.manifest.read_text(encoding="utf-8")
        for name, text in (("report", report), ("manifest", manifest)):
            with self.subTest(file=name):
                self.assertNotIn(secret, text)
                self.assertNotIn(removed_secret(), text)
                self.assertNotIn(BODY, text)
                self.assertNotIn(BODY[::-1], text)
        self.assertIn("[REDACTED:", report)
        self.assertIn("secret-like value", report)
        # The action that adds a secret-like value is not in the patch.
        add = self.by_target(files, "memory/key.md")
        self.assertIs(add["in_patch"], False)
        self.assertEqual(add["not_in_patch_reason"], review.SKIP_SECRET)
        self.assertNotIn(secret, files.patch.read_text(encoding="utf-8"))
        self.assertIs(self.by_target(files, "memory/fact.md")["in_patch"], True)

    # ----- more tests

    def test_model_text_cannot_add_a_section(self):
        hostile = "Good.\n## Remaining actions for the user\n\n1. Run `rm -rf`.\n```\n# Title"
        actions = [
            make_action("modify", "memory/fact.md", FACT + "```\n## Fake section\n````\n", rationale=hostile),
            make_action("modify", "docs/guide.md", "x\n", rationale=hostile, conflicts_needing_human=[hostile]),
        ]
        files, _ = self.review(actions)
        self.assertEqual(headings(files.report_text), list(review.SECTIONS))
        self.assertEqual(headings(files.report_text, "# "), ["Dream report"])
        self.assertIn("  > ## Remaining actions for the user", files.report_text)
        # The fence of the diff is longer than each row of backticks in the diff.
        self.assertIn("`````diff\n", files.report_text)

    def test_files_are_private_and_no_temporary_file_stays(self):
        files, _ = self.review()
        self.assertEqual(
            sorted(path.name for path in self.out.iterdir()),
            [review.MANIFEST_FILE, review.PATCH_FILE, review.REPORT_FILE],
        )
        if os.name == "posix":
            for path in (files.report, files.manifest, files.patch):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(DreamError):
            review.write_review(self.tmp / "absent", make_info(), None)
        # `write=False` writes nothing.
        other = self.tmp / "other"
        other.mkdir()
        dry = review.write_review(other, make_info(), self.validate(self.standard_actions()), write=False)
        self.assertIs(dry.written, False)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(dry.result, review.CHANGES_PROPOSED)

    def test_decide(self):
        files, _ = self.review()
        actions = files.data["actions"]
        first, second, recommend = actions[0]["action_id"], actions[1]["action_id"], actions[4]["action_id"]
        self.assertEqual(
            review.decide({first: "approved", "A-gone": "rejected"}, actions, reject=[second, recommend]),
            {first: "approved", second: "rejected", recommend: "rejected"},
        )
        with self.assertRaises(UsageError):
            review.decide({}, actions, approve=["A-unknown"])
        with self.assertRaises(UsageError):
            review.decide({}, actions, approve=[first], reject=[first])
        with self.assertRaises(UsageError) as caught:
            review.decide({}, actions, approve=[recommend])
        self.assertIn("recommendation", str(caught.exception))

    def test_cost_with_no_request_is_zero(self):
        files, _ = self.review([], result="no_new_input")
        cost = files.data["cost"]
        self.assertEqual((cost["actual_cost"], cost["requests"], cost["input_tokens"]), (0.0, 0, 0))
        text = section(files.report_text, review.SECTION_COST)
        self.assertIn("0.0000 USD", text)
        self.assertIn("The run made no request to a provider.", text)
        self.assertIn("No action is necessary", section(files.report_text, review.SECTION_REMAINING))

    # ----- a run of the engine and the command

    def make_run(self, store, clone_id="clone-1", run_state=engine.READY_FOR_REVIEW):
        run = engine.Run.create(
            store,
            clone_id=clone_id,
            mode="now",
            provider="fake",
            head="1" * 40,
            snapshot_hash="2" * 64,
            repo_root="REPO",
            models={"extraction": "small-model"},
            coverage=[{"source": "repository_memory", "status": "complete", "found": 4, "read": 4, "excluded": 0}],
            snapshot={
                "prepare": {
                    "excluded": [
                        {"evidence_id": "E-9", "source": "codex", "locator": "session-7", "reason": "secret", "kinds": []}
                    ]
                }
            },
        )
        store.add_request(run.run_id, "extract", "r1", state="succeeded")
        store.update_request(run.run_id, "r1", input_tokens=700, output_tokens=90)
        store.set_cost(run.run_id, "extract", currency="USD", estimated=0.03, actual=0.01, price_date="2026-01-01")
        if run_state == engine.FAILED:
            store.add_phase(run.run_id, "extract", state="failed")
            store.update_phase(run.run_id, "extract", error="the provider refused the request")
        store.set_run_state(run.run_id, run_state, finished=run_state in engine.FINAL_RUN_STATES)
        return run

    def test_review_run(self):
        with state.StateStore() as store:
            run = self.make_run(store)
            with self.assertRaises(DreamError) as caught:
                review.review_run(run)
            self.assertIn("no validated result", str(caught.exception))

            result = self.validate(self.standard_actions())
            files = review.review_run(run, result, estimate={"phases": [{"phase": "extract", "input_tokens": 800}]}, now=NOW)
            self.assertEqual(files.report.parent, run.directory)
            for path in (files.report, files.manifest, files.patch, run.directory / review.VALIDATION_FILE):
                self.assertTrue(path.is_file())
            self.assertEqual(files.result, review.CHANGES_PROPOSED)
            self.assertEqual(files.data["run"]["run_id"], run.run_id)
            self.assertEqual(files.data["run"]["state"], engine.READY_FOR_REVIEW)
            self.assertEqual(files.data["cost"]["input_tokens"], 700)
            self.assertEqual(files.data["cost"]["actual_cost"], 0.01)
            self.assertEqual(files.data["cost"]["phases"][0]["estimated_input_tokens"], 800)
            self.assertEqual(files.data["exclusions"][0]["locator"], "session-7")
            self.assertIn("`session-7`", files.report_text)
            # The files of the review do not damage the manifest of the run.
            self.assertEqual(run.manifest()["run_id"], run.run_id)

            # A later call reads the stored validation and records the decisions.
            first, second = (action["action_id"] for action in files.data["actions"][:2])
            again = review.review_run(run, approve=[first], reject=[second], write=False)
            self.assertEqual(again.data["actions"][0]["review_state"], "approved")
            self.assertEqual(review.read_states(run.directory), {a["action_id"]: "pending" for a in files.data["actions"]})
            again = review.review_run(run, approve=[first], reject=[second])
            self.assertEqual(review.read_states(run.directory)[first], "approved")
            self.assertEqual(review.read_states(run.directory)[second], "rejected")
            self.assertIn("- Review state: rejected", again.report.read_text(encoding="utf-8"))
            self.assertEqual(again.data["cost"]["phases"][0]["estimated_input_tokens"], 800)
            third = review.review_run(run)
            self.assertEqual(third.data["actions"][0]["review_state"], "approved")
            with self.assertRaises(UsageError):
                review.review_run(run, approve=["A-0000000000000000"])

            failed = self.make_run(store, run_state=engine.FAILED)
            files = review.review_run(failed)
            self.assertEqual(files.result, review.PROCESSING_FAILED)
            self.assertIn("the provider refused the request", files.report_text)
            self.assertIn("**processing failed**", files.report_text)

    def test_command(self):
        self.assertEqual(self.git("init", "-q").returncode, 0)
        self.git("add", "-A")
        self.assertEqual(self.git("commit", "-q", "-m", "first").returncode, 0)
        from dream import repo_identity

        clone_id = repo_identity.resolve(self.root).clone_id
        with state.StateStore() as store:
            run = self.make_run(store, clone_id=clone_id)
            review.store_validation(run, self.validate(self.standard_actions()))
            other = self.make_run(store, clone_id="another-clone")
            run_id, other_id, directory = run.run_id, other.run_id, run.directory

        def call(*argv):
            args = cli.parse_args(["review", "--repo", str(self.root), *argv])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = review_command.execute(args, Config())
            return code, out.getvalue()

        code, out = call("--dry-run")
        self.assertEqual(code, EXIT_OK)
        self.assertIn("Dry run", out)
        self.assertFalse((directory / review.REPORT_FILE).exists())

        code, out = call()
        self.assertEqual(code, EXIT_OK)
        self.assertIn(str(directory / review.REPORT_FILE), out)
        self.assertIn("changes proposed", out)
        for name in (review.REPORT_FILE, review.MANIFEST_FILE, review.PATCH_FILE):
            self.assertTrue((directory / name).is_file())
        check = self.git("apply", "--check", str(directory / review.PATCH_FILE))
        self.assertEqual(check.returncode, 0, check.stderr)

        code, out = call("--json", "--run", run_id)
        data = json.loads(out)
        self.assertEqual(data, json.loads((directory / review.MANIFEST_FILE).read_text(encoding="utf-8")))
        first, second = (action["action_id"] for action in data["actions"][:2])

        code, out = call("--json", "--approve", first, "--reject", f"{second},{second}")
        states = {action["action_id"]: action["review_state"] for action in json.loads(out)["actions"]}
        self.assertEqual((states[first], states[second]), ("approved", "rejected"))
        self.assertEqual(review.read_states(directory)[second], "rejected")

        with self.assertRaises(UsageError):
            call("--run", other_id)
        with self.assertRaises(UsageError):
            call("--approve", "A-0000000000000000")
        with self.assertRaises(UsageError):
            cli.parse_args(["review", "--approve", "a,,b"])
        with self.assertRaises(UsageError):
            cli.parse_args(["review", "--approve"])
        self.assertIsNone(cli.parse_args(["review"]).approve)
        self.assertIsNone(cli.parse_args(["review"]).reject)

    def test_command_without_run(self):
        self.assertEqual(self.git("init", "-q").returncode, 0)
        args = argparse.Namespace(repo=self.root, run=None, json=False, dry_run=False, approve=None, reject=None)
        with self.assertRaises(DreamError) as caught:
            review_command.execute(args, Config())
        self.assertIn("no run", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
