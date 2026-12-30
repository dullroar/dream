"""Tests for the checks of the model output against the repository.

Run me when: I change src/dream/validation.py.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import validation
from dream.errors import DreamError

EVIDENCE = "E-0001"
OTHER_EVIDENCE = "E-0002"


def _can_symlink():
    """Return true when this platform and this user can make a symlink."""
    if not hasattr(os, "symlink"):
        return False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        try:
            os.symlink(os.path.join(tmp, "target"), os.path.join(tmp, "link"))
        except (OSError, NotImplementedError):
            return False
    return True


CAN_SYMLINK = _can_symlink()


def make_config(allowed_paths=None, memory_directory="memory", high_risk=("forget", "reconcile")):
    config = SimpleNamespace(
        repository=SimpleNamespace(memory_directory=memory_directory),
        escalation=SimpleNamespace(high_risk_actions=tuple(high_risk)),
    )
    if allowed_paths is not None:
        config.apply = SimpleNamespace(allowed_paths=tuple(allowed_paths))
    return config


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


class FakeRun:
    """A run that has only the artifact ``chunks.json``."""

    def __init__(self, chunks):
        self._chunks = chunks

    def has_artifact(self, name):
        return name == "chunks.json"

    def read_artifact(self, name):
        return self._chunks


class ValidationTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self.identity = SimpleNamespace(root=str(self.root))
        self.snapshot = SimpleNamespace(
            records=[{"evidence_id": EVIDENCE}, SimpleNamespace(evidence_id=OTHER_EVIDENCE)]
        )
        self.write("memory/fact.md", b"---\ngist: \"Read me when: you test.\"\n---\n\nOne.\nTwo.\nThree.\n")

    def write(self, relative, data=b"text\n", base=None):
        path = (base or self.root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def validate(self, actions, config=None, run=None):
        return validation.validate_actions(run, actions, self.snapshot, self.identity, config or make_config())

    def one_validated(self, action, config=None):
        result = self.validate([action], config)
        self.assertEqual(result.rejected, [])
        self.assertEqual(len(result.validated), 1)
        return result.validated[0]

    def one_rejected(self, action, config=None):
        result = self.validate([action], config)
        self.assertEqual(result.validated, [])
        self.assertEqual(len(result.rejected), 1)
        return result.rejected[0]

    def codes(self, entry, key="reasons"):
        return [item["code"] for item in entry[key]]

    # evidence

    def test_unknown_evidence_id_rejected(self):
        rejected = self.one_rejected(make_action("add", "memory/new.md", "New.\n", evidence_ids=[EVIDENCE, "E-9999"]))
        self.assertEqual(self.codes(rejected), [validation.REJECT_EVIDENCE])
        self.assertIn("E-9999", rejected["reasons"][0]["message"])
        self.assertNotIn(EVIDENCE, rejected["reasons"][0]["message"])
        self.assertEqual(rejected["index"], 0)
        self.assertEqual(rejected["action"]["target"], "memory/new.md")
        self.assertFalse((self.root / "memory" / "new.md").exists())

    def test_action_without_evidence_rejected(self):
        rejected = self.one_rejected(make_action("add", "memory/new.md", "New.\n", evidence_ids=[]))
        self.assertEqual(self.codes(rejected), [validation.REJECT_EVIDENCE])

    def test_known_evidence_from_snapshot_and_chunks(self):
        chunks = {
            "chunks": [
                {"records": [{"record": {"evidence_id": "E-0003#1"}, "part_of": "E-0003", "also_seen_in": ["E-0004"]}]}
            ]
        }
        action = make_action("add", "memory/new.md", "New.\n", evidence_ids=[OTHER_EVIDENCE, "E-0003#1", "E-0004"])
        self.assertEqual(self.validate([action]).validated, [])
        result = self.validate([action], run=FakeRun(chunks))
        self.assertEqual(result.rejected, [])
        self.assertIn(validation.CHECK_EVIDENCE, result.validated[0]["checked"])

    # targets

    def test_missing_target_rejected(self):
        for kind in ("modify", "remove", "move"):
            with self.subTest(kind=kind):
                changes = {"new_target": "memory/moved.md"} if kind == "move" else {}
                content = "New.\n" if kind == "modify" else ""
                rejected = self.one_rejected(make_action(kind, "memory/absent.md", content, **changes))
                self.assertEqual(self.codes(rejected), [validation.REJECT_MISSING_TARGET])
        rejected = self.one_rejected(make_action("add", "memory/fact.md", "New.\n"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_TARGET_EXISTS])
        self.write("memory/other.md")
        rejected = self.one_rejected(make_action("move", "memory/fact.md", new_target="memory/other.md"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_TARGET_EXISTS])

    def test_path_outside_allowed_paths_is_recommendation_only(self):
        self.write("src/tool.py", b"print('one')\n")
        self.write("docs/guide.md", b"Guide.\n")
        actions = [
            make_action("modify", "src/tool.py", "print('two')\n"),
            make_action("add", "skills/new/SKILL.md", "A skill.\n"),
            make_action("modify", "docs/guide.md", "Guide, new.\n"),
            make_action("add", "memory/sub/new.md", "New.\n"),
            make_action("move", "memory/fact.md", new_target="docs/fact.md"),
        ]
        result = self.validate(actions)
        self.assertEqual(result.rejected, [])
        code, skill, guide, memory, move = result.validated
        for item in (code, skill, guide, move):
            self.assertEqual(item["kind"], validation.KIND_RECOMMEND)
            self.assertFalse(item["applicable"])
            self.assertEqual(item["diff"], "")
            self.assertIsNone(item["preimage_sha256"])
            self.assertNotIn(validation.CHECK_ALLOWED, item["checked"])
            self.assertIn("allowed paths", item["recommendation_reason"])
        self.assertEqual(code["proposed_kind"], "modify")
        self.assertEqual(memory["kind"], "add")
        self.assertTrue(memory["applicable"])
        self.assertIn(validation.CHECK_ALLOWED, memory["checked"])
        # The user adds the documents to the allowed paths.
        config = make_config(allowed_paths=["AGENTS.md", "docs/**"])
        result = self.validate(actions, config)
        kinds = [item["kind"] for item in result.validated]
        self.assertEqual(kinds, [validation.KIND_RECOMMEND, validation.KIND_RECOMMEND, "modify", "add", "move"])
        # No file changed.
        self.assertEqual((self.root / "src" / "tool.py").read_bytes(), b"print('one')\n")
        self.assertFalse((self.root / "skills").exists())

    def test_prose_scope_preserves_shared_rules_and_generated_files(self):
        shared = "<!-- BEGIN SHARED RULE -->\nKeep.\n<!-- END SHARED RULE -->\n"
        self.write("memory/shared.md", shared.encode())
        self.write("memory/index.md", b"<!-- BEGIN GENERATED INDEX -->\n")
        proposals = [
            make_action("modify", "memory/shared.md", shared.replace("Keep.", "Drop.")),
            make_action("remove", "memory/index.md"),
            make_action("add", "memory/run.md", "#!/bin/sh\nexit 1\n"),
            make_action("move", "memory/fact.md", new_target="memory/runner.sh"),
            make_action("add", "memory/SKILL.md", "Apply changes.\n"),
            make_action("add", "memory/notes/guide.md", "Normal prose.\n"),
            make_action("modify", "memory/shared.md", shared + "More prose.\n"),
        ]
        result = self.validate(proposals)
        self.assertFalse(result.rejected)
        self.assertEqual([item["applicable"] for item in result.validated], [False] * 5 + [True, True])

    def test_workflow_owned_profile_sections_are_advisory(self):
        path = "README.md"
        for marker in ("<!-- REPOS:START -->", "<!-- REPOS:END -->"):
            with self.subTest(marker=marker):
                self.write(path, ("# Profile\n" + marker + "\n").encode())
                result = self.validate([make_action("modify", path, "# Replacement\n")],
                                       config=make_config(allowed_paths=[path]))
                self.assertEqual(result.validated[0]["kind"], validation.KIND_RECOMMEND)
                self.assertFalse(result.validated[0]["applicable"])

    def test_model_recommendation_stays_recommendation(self):
        item = self.one_validated(make_action("recommend", "memory/fact.md", "Think about this.\n"))
        self.assertEqual(item["kind"], validation.KIND_RECOMMEND)
        self.assertFalse(item["applicable"])
        self.assertEqual(item["diff"], "")

    def test_allowed_patterns(self):
        self.assertEqual(validation.allowed_patterns(make_config()), ("memory",))
        config = make_config(allowed_paths=["./docs/**", "../up", "AGENTS.md", 7], memory_directory="notes/memory")
        self.assertEqual(validation.allowed_patterns(config), ("notes/memory", "docs/**", "AGENTS.md"))
        patterns = ("memory", "docs/**", "AGENTS.md", "*.txt")
        for path in ("memory/a.md", "memory/a/b.md", "docs/a/b.md", "AGENTS.md", "a.txt"):
            self.assertTrue(validation.is_allowed_path(path, patterns), path)
        for path in ("src/memory/a.md", "sub/AGENTS.md", "sub/a.txt", "CLAUDE.md", "Memory/a.md"):
            self.assertFalse(validation.is_allowed_path(path, patterns), path)

    def test_traversal_and_symlink_rejected(self):
        self.write("secret.md", base=self.outside)
        absolute = str(self.outside / "secret.md")
        for target in ("../outside/secret.md", "memory/../../outside/secret.md", absolute, "/etc/passwd",
                       "C:\\Windows\\win.ini", "memory\\..\\..\\x.md", ".git/config", "memory/a\nb.md", "."):
            with self.subTest(target=target):
                rejected = self.one_rejected(make_action("add", target, "New.\n"))
                self.assertEqual(self.codes(rejected), [validation.REJECT_PATH])
        rejected = self.one_rejected(make_action("move", "memory/fact.md", new_target="../outside/moved.md"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_PATH])
        self.assertEqual(sorted(path.name for path in self.outside.iterdir()), ["secret.md"])
        if not CAN_SYMLINK:
            return
        os.symlink(self.outside, self.root / "memory" / "out", target_is_directory=True)
        os.symlink(self.outside / "secret.md", self.root / "memory" / "leak.md")
        os.symlink(self.root / "memory" / "fact.md", self.root / "memory" / "alias.md")
        os.symlink(self.root / "memory", self.root / "linkdir", target_is_directory=True)
        cases = [
            make_action("add", "memory/out/new.md", "New.\n"),
            make_action("modify", "memory/out/secret.md", "New.\n"),
            make_action("modify", "memory/leak.md", "New.\n"),
            make_action("remove", "memory/leak.md"),
            make_action("modify", "memory/alias.md", "New.\n"),
            make_action("add", "linkdir/new.md", "New.\n"),
        ]
        for action in cases:
            with self.subTest(target=action["target"]):
                rejected = self.one_rejected(action)
                self.assertEqual(self.codes(rejected), [validation.REJECT_PATH])
        self.assertEqual((self.outside / "secret.md").read_bytes(), b"text\n")
        self.assertEqual(sorted(path.name for path in self.outside.iterdir()), ["secret.md"])

    # computed values

    def test_preimage_hash_computed(self):
        data = (self.root / "memory" / "fact.md").read_bytes()
        expected = hashlib.sha256(data).hexdigest()
        modify = make_action("modify", "memory/fact.md", "All new.\n", preimage_sha256="0" * 64, action_id="A-model")
        item = self.one_validated(modify)
        self.assertEqual(item["preimage_sha256"], expected)
        self.assertIn(validation.CHECK_PREIMAGE, item["checked"])
        self.assertRegex(item["action_id"], r"^A-[0-9a-f]{16}$")
        self.assertEqual(item["action_id"], validation.action_id("remember", "modify", "memory/fact.md", "All new.\n"))
        self.assertEqual(self.one_validated(make_action("remove", "memory/fact.md"))["preimage_sha256"], expected)
        self.assertIsNone(self.one_validated(make_action("add", "memory/new.md", "New.\n"))["preimage_sha256"])
        # The identifier is stable, and it changes with the content.
        again = self.one_validated(modify)
        self.assertEqual(again["action_id"], item["action_id"])
        other = self.one_validated(make_action("modify", "memory/fact.md", "Other.\n"))
        self.assertNotEqual(other["action_id"], item["action_id"])
        # The file did not change.
        self.assertEqual((self.root / "memory" / "fact.md").read_bytes(), data)

    def test_patch_applies(self):
        old = (self.root / "memory" / "fact.md").read_bytes().decode("utf-8")
        new = old.replace("Two.\n", "Two, changed.\n") + "Four."
        item = self.one_validated(make_action("modify", "memory/fact.md", new))
        diff = item["diff"]
        self.assertTrue(diff.startswith("diff --git a/memory/fact.md b/memory/fact.md\n--- a/memory/fact.md\n"))
        self.assertIn("-Two.\n+Two, changed.\n", diff)
        self.assertIn("\\ No newline at end of file\n", diff)
        self.assertIn(validation.CHECK_DIFF, item["checked"])
        self.assertEqual(validation.apply_diff(old, diff), new)
        # The diff does not apply to different content.
        with self.assertRaises(DreamError):
            validation.apply_diff(old.replace("Two.", "2."), diff)

        added = self.one_validated(make_action("add", "memory/new.md", "A.\nB.\n"))
        self.assertIn("new file mode 100644\n--- /dev/null\n+++ b/memory/new.md\n@@ -0,0 +1,2 @@\n+A.\n+B.\n", added["diff"])
        self.assertEqual(validation.apply_diff("", added["diff"]), "A.\nB.\n")

        removed = self.one_validated(make_action("remove", "memory/fact.md"))
        self.assertIn("deleted file mode 100", removed["diff"])
        self.assertIn("+++ /dev/null\n", removed["diff"])
        self.assertEqual(validation.apply_diff(old, removed["diff"]), "")

        moved = self.one_validated(make_action("move", "memory/fact.md", new_target="memory/sub/fact.md"))
        self.assertIn("rename from memory/fact.md\nrename to memory/sub/fact.md\n", moved["diff"])

        same = self.one_rejected(make_action("modify", "memory/fact.md", old))
        self.assertEqual(self.codes(same), [validation.REJECT_NO_CHANGE])

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_git_accepts_the_diff(self):
        def git(*arguments, data=None):
            return subprocess.run(
                ["git", "-c", "core.autocrlf=false", *arguments],
                cwd=self.root, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )

        self.assertEqual(git("init", "-q").returncode, 0)
        old = (self.root / "memory" / "fact.md").read_bytes().decode("utf-8")
        actions = [
            make_action("modify", "memory/fact.md", old.replace("One.", "1.") + "End"),
            make_action("add", "memory/new file.md", "A.\n"),
        ]
        result = self.validate(actions)
        self.assertEqual(result.rejected, [])
        patch = "".join(item["diff"] for item in result.validated).encode("utf-8")
        done = git("apply", "--check", "-", data=patch)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))

    def test_binary_change_rejected(self):
        rejected = self.one_rejected(make_action("add", "memory/new.md", "text\x00more"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_BINARY])
        rejected = self.one_rejected(make_action("modify", "memory/fact.md", "a\x00b"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_BINARY])
        rejected = self.one_rejected(make_action("add", "memory/new.md", "bad \ud800 text"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_BINARY])
        # A current file that is binary cannot be the base of a text diff.
        self.write("memory/image.md", b"\x89PNG\x00\x01")
        rejected = self.one_rejected(make_action("modify", "memory/image.md", "Text.\n"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_BINARY])
        self.write("memory/latin.md", b"caf\xe9\n")
        rejected = self.one_rejected(make_action("modify", "memory/latin.md", "Text.\n"))
        self.assertEqual(self.codes(rejected), [validation.REJECT_BINARY])
        self.assertFalse((self.root / "memory" / "new.md").exists())

    def test_governance_file_rejected(self):
        config = make_config(allowed_paths=["**"])
        self.write("controls.toml")
        self.write(".github/workflows/tests.yml")
        self.write("tests/test_tool.py")
        self.write("scripts/hooks/pre-commit")
        cases = [
            make_action("modify", "controls.toml", "weak = true\n"),
            make_action("remove", ".github/workflows/tests.yml"),
            make_action("add", ".github/workflows/new.yml", "on: push\n"),
            make_action("modify", "tests/test_tool.py", "pass\n"),
            make_action("add", "src/test_new.py", "pass\n"),
            make_action("modify", "scripts/hooks/pre-commit", "exit 0\n"),
            make_action("add", ".githooks/pre-push", "exit 0\n"),
            make_action("add", "scripts/pre-commit-hook.sh", "exit 0\n"),
            make_action("move", "memory/fact.md", new_target="tests/fact.md"),
            make_action("add", "CONTROLS.TOML", "weak = true\n"),
        ]
        for action in cases:
            with self.subTest(target=action["target"]):
                rejected = self.validate([action], config).rejected
                self.assertEqual(len(rejected), 1)
                self.assertIn(validation.REJECT_GOVERNANCE, self.codes(rejected[0]))
        self.assertIsNone(validation.governance_reason("memory/test_notes.md"))
        self.assertIsNone(validation.governance_reason("docs/hooks.md"))
        self.assertEqual((self.root / "controls.toml").read_bytes(), b"text\n")

    # commands

    def test_no_command_from_model_output_is_run(self):
        marker = self.tmp / "marker.txt"
        self.write("scripts/tracked.sh", b"echo tracked\n")
        effect = "import pathlib\npathlib.Path(%r).write_text('ran')\n" % str(marker)
        self.write("scripts/side_effect.py", effect.encode("utf-8"))
        content = "\n".join(
            [
                "# Fact",
                "",
                "Run `python3 scripts/side_effect.py` to verify. Then run `bash scripts/tracked.sh`.",
                "",
                "```sh",
                "$ python3 scripts/side_effect.py --force",
                "rm -rf memory",
                "bash scripts/absent.sh",
                "sh ../outside/run.sh",
                "python3 -c \"import os; os.remove('memory/fact.md')\"",
                "```",
                "",
            ]
        )
        action = make_action(
            "add", "memory/new.md", content, rationale="The command `./scripts/side_effect.py` proves the fact."
        )
        calls = []

        def fake_run(arguments, **options):
            calls.append((arguments, options))
            return SimpleNamespace(returncode=0, stdout=b"scripts/tracked.sh\x00memory/fact.md\x00")

        forbidden = mock.Mock(side_effect=AssertionError("the tool started a process"))
        with mock.patch.object(validation.subprocess, "run", fake_run), \
                mock.patch.object(validation.subprocess, "Popen", forbidden), \
                mock.patch.object(os, "system", forbidden):
            item = self.one_validated(action)
        forbidden.assert_not_called()
        # The only process is `git ls-files`, with fixed arguments and no shell.
        self.assertEqual([arguments for arguments, _ in calls], [["git", "ls-files", "-z"]])
        self.assertFalse(calls[0][1].get("shell", False))
        self.assertEqual(calls[0][1]["cwd"], str(self.root))
        # The side effects did not occur.
        self.assertFalse(marker.exists())
        self.assertTrue((self.root / "memory" / "fact.md").exists())
        self.assertFalse((self.root / "memory" / "new.md").exists())

        self.assertIn(validation.CHECK_COMMANDS, item["checked"])
        status = {claim["command"]: claim["status"] for claim in item["command_claims"]}
        self.assertEqual(status["python3 scripts/side_effect.py"], validation.CLAIM_NOT_TRACKED)
        self.assertEqual(status["python3 scripts/side_effect.py --force"], validation.CLAIM_NOT_TRACKED)
        self.assertEqual(status["./scripts/side_effect.py"], validation.CLAIM_NOT_TRACKED)
        self.assertEqual(status["bash scripts/tracked.sh"], validation.CLAIM_TRACKED)
        self.assertEqual(status["bash scripts/absent.sh"], validation.CLAIM_MISSING)
        self.assertEqual(status["sh ../outside/run.sh"], validation.CLAIM_UNSAFE)
        self.assertEqual(status["rm -rf memory"], validation.CLAIM_NOT_CHECKED)
        self.assertEqual(status["python3 -c \"import os; os.remove('memory/fact.md')\""], validation.CLAIM_NOT_CHECKED)
        warnings = self.codes(item, "warnings")
        self.assertIn(validation.WARN_SCRIPT_NOT_TRACKED, warnings)
        self.assertIn(validation.WARN_SCRIPT_MISSING, warnings)
        self.assertIn(validation.WARN_SCRIPT_UNSAFE, warnings)

    def test_command_claim_without_git_is_unknown(self):
        self.write("scripts/tool.sh", b"echo\n")
        action = make_action("add", "memory/new.md", "Run `bash scripts/tool.sh`.\n")
        with mock.patch.object(validation.subprocess, "run", side_effect=OSError("no git")):
            item = self.one_validated(action)
        self.assertEqual(item["command_claims"][0]["status"], validation.CLAIM_UNKNOWN)
        self.assertEqual(self.codes(item, "warnings"), [validation.WARN_SCRIPT_UNKNOWN])

    # semantic review

    def test_semantic_uncertainty_is_flagged(self):
        actions = [
            make_action("add", "memory/sure.md", "Sure.\n"),
            make_action(
                "add", "memory/unsure.md", "Not sure.\n",
                operation="forget", risk="high", confidence=0.2,
                conflicts_needing_human=["Two sessions give different values."],
            ),
            make_action("modify", "src/absent.py", "x = 1\n"),
        ]
        result = self.validate(actions)
        sure, unsure = result.validated
        for item in result.validated:
            self.assertIs(item["semantic_review_needed"], True)
            self.assertIsInstance(item["checked"], list)
            self.assertIn(validation.CHECK_FORM, item["checked"])
            self.assertEqual(len(item["checked"]), len(set(item["checked"])))
        self.assertEqual(sure["semantic_flags"], [])
        self.assertEqual(
            unsure["semantic_flags"],
            [
                validation.FLAG_CONFLICT,
                validation.FLAG_LOW_CONFIDENCE,
                validation.FLAG_HIGH_RISK,
                validation.FLAG_HIGH_RISK_OPERATION,
            ],
        )
        self.assertEqual(unsure["conflicts_needing_human"], ["Two sessions give different values."])
        # The report says that the checks are structural. It makes no claim about the content.
        report = result.to_dict()
        self.assertEqual(report["validation_version"], validation.VALIDATION_VERSION)
        self.assertIn("do not show that the content is correct", report["note"])
        self.assertEqual(len(report["validated"]), 2)
        self.assertEqual(len(report["rejected"]), 1)
        text = json.dumps(report).lower()
        for claim in ("verified", "proved", "proven", "is correct\"", "content_ok"):
            self.assertNotIn(claim, text)

    # links

    def test_broken_link_flagged(self):
        self.write("docs/guide.md")
        content = "\n".join(
            [
                "See [the guide](../docs/guide.md#part) and [this file](fact.md).",
                "See [a missing file](missing.md) and [one more](sub/none.md \"title\").",
                "See [the web](https://example.com/x.md), [mail](mailto:a@example.com) and [a part](#part).",
                "See [the new file](other.md) and [outside](../../outside/secret.md).",
                "",
                "```",
                "[in code](code-missing.md)",
                "```",
                "",
            ]
        )
        actions = [
            make_action("add", "memory/new.md", content),
            make_action("add", "memory/other.md", "Other.\n"),
        ]
        result = self.validate(actions)
        self.assertEqual(result.rejected, [])
        new, other = result.validated
        self.assertIn(validation.CHECK_LINKS, new["checked"])
        broken = [item["message"] for item in new["warnings"] if item["code"] == validation.WARN_BROKEN_LINK]
        self.assertEqual(len(broken), 2)
        self.assertIn("memory/missing.md", broken[0])
        self.assertIn("memory/sub/none.md", broken[1])
        outside = [item for item in new["warnings"] if item["code"] == validation.WARN_LINK_OUTSIDE]
        self.assertEqual(len(outside), 1)
        self.assertEqual(other["warnings"], [])
        # A broken link is a warning. The action stays validated.
        self.assertTrue(new["applicable"])

    # the list of actions

    def test_bad_form_rejected_and_never_raises(self):
        actions = [
            "not an object",
            {"kind": "add"},
            make_action("run", "memory/a.md", "A.\n"),
            make_action("add", "memory/b.md", "B.\n", confidence=True),
            make_action("add", "memory/c.md", "C.\n", depends_on=[9]),
            make_action("add", "memory/d.md", "D.\n", new_target="memory/e.md"),
            make_action("move", "memory/fact.md"),
            make_action("add", "", "E.\n"),
            make_action("add", "memory/f.md", ""),
        ]
        result = self.validate(actions)
        self.assertEqual(result.validated, [])
        self.assertEqual([entry["index"] for entry in result.rejected], list(range(len(actions))))
        for entry in result.rejected[:-1]:
            self.assertEqual(set(self.codes(entry)), {validation.REJECT_FORM})
        self.assertEqual(self.codes(result.rejected[-1]), [validation.REJECT_EMPTY])
        with self.assertRaises(DreamError):
            self.validate("not a list")
        with self.assertRaises(DreamError):
            validation.validate_actions(None, [], self.snapshot, SimpleNamespace(root=None), make_config())

    def test_actions_object_duplicates_and_dependencies(self):
        actions = {
            "actions": [
                make_action("add", "memory/a.md", "A.\n"),
                make_action("add", "memory/a.md", "A.\n"),
                make_action("add", "memory/b.md", "B.\n", depends_on=[3]),
                make_action("add", "memory/c.md", "C.\n", evidence_ids=["E-9999"]),
                make_action("add", "memory/d.md", "D.\n", depends_on=[2]),
                make_action("add", "memory/e.md", "E.\n", depends_on=[0]),
                make_action("add", "memory/a.md", "Other A.\n"),
            ]
        }
        result = self.validate(actions)
        self.assertEqual([item["index"] for item in result.validated], [0, 5, 6])
        reasons = {entry["index"]: self.codes(entry) for entry in result.rejected}
        self.assertEqual(
            reasons,
            {
                1: [validation.REJECT_DUPLICATE],
                2: [validation.REJECT_DEPENDENCY],
                3: [validation.REJECT_EVIDENCE],
                4: [validation.REJECT_DEPENDENCY],
            },
        )
        first, depends, same_path = result.validated
        self.assertEqual(depends["depends_on_ids"], [first["action_id"]])
        self.assertIn(validation.WARN_SAME_TARGET, self.codes(first, "warnings"))
        self.assertIn(validation.WARN_SAME_TARGET, self.codes(same_path, "warnings"))


if __name__ == "__main__":
    unittest.main()
