"""Tests for `dream apply`: apply approved actions after a new validation.

Run me when: I change src/dream/apply.py or src/dream/commands/apply.py.

All data is synthetic. The repository, the state directory and the
configuration directory are temporary directories. No test uses the network.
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
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import apply as apply_module
from dream import engine, repo_identity, review, validation
from dream.commands import apply as apply_command
from dream.errors import DreamError, StaleError, UsageError
from dream.state import StateStore

E1 = "E-00000000000000a1"
FACT = "# Fact\n\nThe build uses one tool.\n"
INDEX = "# Memory index\n\n- [fact.md](fact.md): one fact.\n"
_GIT_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")


def _env():
    env = dict(os.environ)
    for name in _GIT_VARIABLES:
        env.pop(name, None)
    return env


def git(root, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=str(root),
        env=_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    return done.stdout.decode("utf-8", "replace")


def model_action(kind, target, content="", new_target="", depends_on=()):
    return {
        "operation": "consolidate",
        "kind": kind,
        "target": target,
        "new_target": new_target,
        "content": content,
        "rationale": "A synthetic reason.",
        "evidence_ids": [E1],
        "risk": "low",
        "confidence": 0.9,
        "depends_on": list(depends_on),
        "conflicts_needing_human": [],
    }


class ApplyTests(unittest.TestCase):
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
        self.root = base / "repo"
        (self.root / "memory").mkdir(parents=True)
        (self.root / "docs").mkdir()
        self.write("memory/fact.md", FACT)
        self.write("memory/AGENTS.md", INDEX)
        self.write("README.md", "# Synthetic repository\n")
        self.write("docs/guide.md", "# Guide\n")
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "initial")
        self.store = StateStore()
        self.addCleanup(self.store.close)

    # ----- helpers

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def read(self, relative):
        return (self.root / relative).read_bytes().decode("utf-8")

    def identity(self):
        return repo_identity.resolve(self.root)

    def make_run(self, actions, config=None):
        identity = self.identity()
        result = validation.validate_actions(None, actions, {"records": [{"evidence_id": E1}]}, identity, config)
        self.assertEqual(result.rejected, [])
        run = engine.Run.create(
            self.store,
            clone_id=identity.clone_id,
            mode="immediate",
            provider="fake",
            head=identity.head,
            repo_root=str(identity.root),
        )
        self.store.set_run_state(run.run_id, engine.READY_FOR_REVIEW)
        review.review_run(run, result)
        return run, [item["action_id"] for item in result.validated]

    def approve(self, run, ids):
        review.review_run(run, approve=ids)

    def files(self):
        found = {}
        for path in self.root.rglob("*"):
            if ".git" in path.relative_to(self.root).parts or not path.is_file():
                continue
            found[path.relative_to(self.root).as_posix()] = path.read_bytes()
        return found

    # ----- required tests

    def test_needs_explicit_selection(self):
        run, ids = self.make_run([model_action("modify", "memory/fact.md", FACT + "More.\n")])
        self.approve(run, ids)
        before = self.files()
        with self.assertRaises(UsageError):
            apply_module.apply(run, None, self.identity())
        with self.assertRaises(UsageError):
            apply_module.apply(run, [], self.identity())
        with self.assertRaises(UsageError):
            apply_module.apply(run, ids, self.identity(), all_approved=True)
        self.assertEqual(self.files(), before)
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        # The command needs a selection too.
        args = argparse.Namespace(repo=self.root, run=run.run_id, json=False, dry_run=False, actions=None, all_approved=False)
        with self.assertRaises(UsageError):
            apply_command.run(args, None)
        # With --all-approved the approved action is applied.
        result = apply_module.apply(run, None, self.identity(), all_approved=True)
        self.assertEqual(result.applied, ids)
        self.assertEqual(self.read("memory/fact.md"), FACT + "More.\n")

    def test_unapproved_action_refused(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "More.\n"),
                model_action("add", "memory/new.md", "# New\n"),
                model_action("modify", "docs/guide.md", "# Guide\n\nChanged.\n"),
            ]
        )
        pending, rejected, recommendation = ids
        review.review_run(run, reject=[rejected])
        before = self.files()
        for identifier in (pending, rejected):
            with self.assertRaises(UsageError) as caught:
                apply_module.apply(run, [identifier], self.identity())
            self.assertIn("not approved", str(caught.exception))
        with self.assertRaises(UsageError) as caught:
            apply_module.apply(run, [recommendation], self.identity())
        self.assertIn("recommendation", str(caught.exception))
        with self.assertRaises(UsageError):
            apply_module.apply(run, ["A-ffffffffffffffff"], self.identity())
        # No approved action: --all-approved has nothing to apply.
        with self.assertRaises(UsageError):
            apply_module.apply(run, None, self.identity(), all_approved=True)
        self.assertEqual(self.files(), before)

    def test_changed_head_revalidates(self):
        run, ids = self.make_run([model_action("modify", "memory/fact.md", FACT + "More.\n")])
        self.approve(run, ids)
        old_head = self.identity().head
        self.write("docs/other.md", "# Other\n")
        git(self.root, "add", "docs/other.md")
        git(self.root, "commit", "-q", "-m", "unrelated")
        identity = self.identity()
        self.assertNotEqual(identity.head, old_head)
        result = apply_module.apply(run, ids, identity)
        self.assertTrue(result.head_changed)
        self.assertEqual(result.applied, ids)
        self.assertEqual(self.read("memory/fact.md"), FACT + "More.\n")
        self.assertEqual(run.state, engine.APPLIED)

    def test_changed_target_refused(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "More.\n"),
                model_action("add", "memory/new.md", "# New\n"),
            ]
        )
        self.approve(run, ids)
        self.write("memory/fact.md", FACT + "A change of the user.\n")
        before = self.files()
        with self.assertRaises(StaleError) as caught:
            apply_module.apply(run, None, self.identity(), all_approved=True)
        self.assertIn("new dream", str(caught.exception))
        self.assertIn("memory/fact.md", str(caught.exception))
        self.assertEqual(self.files(), before)
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.assertEqual(run.manifest()["applied_files"], [])
        # A new file at the target of an "add" is a change too.
        self.write("memory/fact.md", FACT)
        self.write("memory/new.md", "# Made by the user\n")
        with self.assertRaises(StaleError):
            apply_module.apply(run, [ids[1]], self.identity())
        self.assertEqual(self.read("memory/new.md"), "# Made by the user\n")

    def test_dirty_other_files_untouched(self):
        run, ids = self.make_run([model_action("modify", "memory/fact.md", FACT + "More.\n")])
        self.approve(run, ids)
        self.write("README.md", "# Synthetic repository\n\nA change that is not committed.\n")
        self.write("memory/draft.md", "A file that Git does not track.\n")
        diff_before = git(self.root, "diff", "--", "README.md")
        before = self.files()
        apply_module.apply(run, ids, self.identity())
        after = self.files()
        self.assertEqual(after.pop("memory/fact.md"), (FACT + "More.\n").encode("utf-8"))
        before.pop("memory/fact.md")
        self.assertEqual(after, before)
        self.assertEqual(git(self.root, "diff", "--", "README.md"), diff_before)

    def test_all_or_nothing(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "More.\n"),
                model_action("add", "memory/sub/new.md", "# New\n"),
                model_action("remove", "memory/AGENTS.md"),
            ]
        )
        self.approve(run, ids)
        before = self.files()
        real_replace = os.replace
        calls = []

        def failing(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real_replace(source, target)

        with mock.patch.object(apply_module, "_replace", failing):
            with self.assertRaises(DreamError) as caught:
                apply_module.apply(run, ids, self.identity())
        self.assertIn("restored", str(caught.exception))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.files(), before)
        self.assertFalse((self.root / "memory" / "sub").exists())
        self.assertEqual([p.name for p in (self.root / "memory").iterdir() if "dream-tmp" in p.name], [])
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.assertEqual(run.manifest()["applied_files"], [])
        # A failure of the remove in the middle restores the modified file too.
        with mock.patch.object(apply_module, "_unlink", side_effect=OSError(13, "Permission denied")):
            with self.assertRaises(DreamError):
                apply_module.apply(run, ids, self.identity())
        self.assertEqual(self.files(), before)
        # Without a failure all actions are applied.
        result = apply_module.apply(run, ids, self.identity())
        self.assertEqual(len(result.applied), 3)
        self.assertFalse((self.root / "memory" / "AGENTS.md").exists())
        self.assertEqual(self.read("memory/sub/new.md"), "# New\n")

    def test_only_allowed_paths(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "More.\n"),
                model_action("modify", "docs/guide.md", "# Guide\n\nChanged.\n"),
            ]
        )
        allowed, outside = ids
        self.approve(run, [allowed])
        before = self.files()
        # The action outside the allowed paths is a recommendation. The tool never writes it.
        with self.assertRaises(UsageError):
            apply_module.apply(run, [outside], self.identity())
        # A changed validation file cannot move a write out of the allowed paths.
        path = run.directory / review.VALIDATION_FILE
        data = json.loads(path.read_text(encoding="utf-8"))
        for target in ("docs/guide.md", "../outside.md", ".git/config", "tests/test_x.py"):
            data["validation"]["validated"][0]["target"] = target
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(DreamError):
                apply_module.apply(run, [allowed], self.identity())
        self.assertEqual(self.files(), before)
        self.assertFalse((self.root.parent / "outside.md").exists())
        # A configuration with other allowed paths refuses the memory target.
        data["validation"]["validated"][0]["target"] = "memory/fact.md"
        path.write_text(json.dumps(data), encoding="utf-8")
        config = SimpleNamespace(repository=SimpleNamespace(memory_directory="notes"), apply=None)
        with self.assertRaises(DreamError):
            apply_module.apply(run, [allowed], self.identity(), config=config)
        self.assertEqual(self.files(), before)

    def test_no_commit_and_no_push(self):
        run, ids = self.make_run([model_action("modify", "memory/fact.md", FACT + "More.\n")])
        self.approve(run, ids)
        count = git(self.root, "rev-list", "--count", "--all")
        staged = git(self.root, "ls-files", "--stage")
        refs = git(self.root, "for-each-ref")
        index = (self.root / ".git" / "index").read_bytes()
        real_run = subprocess.run
        commands = []

        def spy(argv, *args, **kwargs):
            commands.append(list(argv))
            return real_run(argv, *args, **kwargs)

        identity = self.identity()
        with mock.patch("subprocess.run", spy):
            apply_module.apply(run, ids, identity)
        self.assertTrue(all(argv[:1] == ["git"] for argv in commands), commands)
        git_commands = [argv[1:] for argv in commands]
        for argv in git_commands:
            self.assertNotIn("add", argv)
            self.assertNotIn("commit", argv)
            self.assertNotIn("push", argv)
        self.assertEqual(git_commands, [["ls-files", "-z"]])
        self.assertEqual(git(self.root, "rev-list", "--count", "--all"), count)
        self.assertEqual(git(self.root, "ls-files", "--stage"), staged)
        self.assertEqual(git(self.root, "for-each-ref"), refs)
        self.assertEqual((self.root / ".git" / "index").read_bytes(), index)
        self.assertIn("memory/fact.md", git(self.root, "status", "--porcelain"))

    def test_rollback_instructions(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "More.\n"),
                model_action("add", "memory/new.md", "# New\n"),
            ]
        )
        self.approve(run, ids)
        result = apply_module.apply(run, ids, self.identity())
        text = "\n".join(result.rollback)
        self.assertTrue(str(result.backup_dir).startswith(str(run.directory / apply_module.BACKUP_DIR)))
        self.assertIn(str(result.backup_dir), text)
        self.assertIn("git checkout -- memory/fact.md", text)
        self.assertIn("Delete the new files: memory/new.md", text)
        self.assertEqual((result.backup_dir / "memory" / "fact.md").read_bytes(), FACT.encode("utf-8"))
        self.assertFalse((result.backup_dir / "memory" / "new.md").exists())
        # The command prints the instructions.
        run2, ids2 = self.make_run([model_action("modify", "memory/AGENTS.md", INDEX + "- more\n")])
        self.approve(run2, ids2)
        args = argparse.Namespace(
            repo=self.root, run=run2.run_id, json=False, dry_run=False, actions=ids2, all_approved=False
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(apply_command.run(args, None), 0)
        self.assertIn("git checkout -- memory/AGENTS.md", out.getvalue())
        self.assertIn("Backup of the old files:", out.getvalue())
        # The manifest records the hashes and the approval.
        manifest = run.manifest()
        paths = {item["path"]: item for item in manifest["applied_files"]}
        self.assertEqual(paths["memory/fact.md"]["before"], hashlib.sha256(FACT.encode("utf-8")).hexdigest())
        self.assertEqual(
            paths["memory/fact.md"]["after"], hashlib.sha256((FACT + "More.\n").encode("utf-8")).hexdigest()
        )
        self.assertIsNone(paths["memory/new.md"]["before"])
        self.assertEqual(sorted(item["action_id"] for item in manifest["approvals"]), sorted(ids))
        self.assertEqual(run.state, engine.APPLIED)
        with self.assertRaises(DreamError):
            apply_module.apply(run, ids, self.identity())

    def test_dependency_order(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "See [new](new.md).\n", depends_on=[1]),
                model_action("add", "memory/new.md", "# New\n"),
            ]
        )
        dependent, dependency = ids
        self.approve(run, ids)
        before = self.files()
        with self.assertRaises(UsageError) as caught:
            apply_module.apply(run, [dependent], self.identity())
        self.assertIn(dependency, str(caught.exception))
        self.assertEqual(self.files(), before)
        real_replace = os.replace
        order = []

        def record(source, target):
            order.append(Path(target).name)
            return real_replace(source, target)

        with mock.patch.object(apply_module, "_replace", record):
            result = apply_module.apply(run, [dependent, dependency], self.identity())
        self.assertEqual(result.applied, [dependency, dependent])
        self.assertEqual(order, ["new.md", "fact.md"])
        self.assertEqual(result.link_warnings, [])

    def test_dependency_applied_before(self):
        run, ids = self.make_run(
            [
                model_action("modify", "memory/fact.md", FACT + "See [new](new.md).\n", depends_on=[1]),
                model_action("add", "memory/new.md", "# New\n"),
            ]
        )
        dependent, dependency = ids
        self.approve(run, [dependency])
        first = apply_module.apply(run, None, self.identity(), all_approved=True)
        self.assertEqual(first.applied, [dependency])
        # The dependent action is still pending, thus the run waits.
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.approve(run, [dependent])
        second = apply_module.apply(run, [dependent], self.identity())
        self.assertEqual(second.applied, [dependent])
        self.assertEqual(run.state, engine.APPLIED)

    def test_first_parallel_topics_warn_once_per_generated_index(self):
        root_index = "<!-- BEGIN GENERATED CONTEXT INDEX -->\n<!-- END GENERATED CONTEXT INDEX -->\n"
        nested_index = "<!-- BEGIN GENERATED INDEX -->\n<!-- END GENERATED INDEX -->\n"
        self.write("README.md", root_index)
        self.write("memory/new/AGENTS.md", nested_index)
        run, ids = self.make_run([
            model_action("add", "memory/new/one.md", "One.\n"),
            model_action("add", "memory/new/two.md", "Two.\n"),
        ])
        self.approve(run, ids)
        result = apply_module.apply(run, ids, self.identity())
        warnings = [item for item in result.index_warnings if "Generated index" in item["message"]]
        self.assertCountEqual([item["path"] for item in warnings], ["README.md", "memory/new/AGENTS.md"])
        self.assertEqual(self.read("README.md"), root_index)
        self.assertEqual(self.read("memory/new/AGENTS.md"), nested_index)

    def test_index_check_reported(self):
        run, ids = self.make_run(
            [model_action("modify", "memory/fact.md", FACT + "See [gone](gone.md).\n")]
        )
        self.approve(run, ids)
        real_run = subprocess.run
        commands = []

        def spy(argv, *args, **kwargs):
            commands.append(list(argv))
            return real_run(argv, *args, **kwargs)

        identity = self.identity()
        with mock.patch("subprocess.run", spy):
            result = apply_module.apply(run, ids, identity)
        self.assertEqual([item["path"] for item in result.index_warnings], ["memory/AGENTS.md"])
        self.assertIn("can be stale", result.index_warnings[0]["message"])
        self.assertEqual([item["code"] for item in result.link_warnings], [validation.WARN_BROKEN_LINK])
        self.assertEqual(result.link_warnings[0]["path"], "memory/fact.md")
        # No script of the target repository ran: only git started.
        self.assertTrue(all(argv[0] == "git" for argv in commands), commands)
        # The index itself is not changed.
        self.assertEqual(self.read("memory/AGENTS.md"), INDEX)

    def test_dry_run_writes_nothing(self):
        run, ids = self.make_run([model_action("modify", "memory/fact.md", FACT + "More.\n")])
        self.approve(run, ids)
        before = self.files()
        result = apply_module.apply(run, ids, self.identity(), dry_run=True)
        self.assertTrue(result.dry_run)
        self.assertEqual(self.files(), before)
        self.assertEqual(run.state, engine.READY_FOR_REVIEW)
        self.assertFalse((run.directory / apply_module.BACKUP_DIR).exists())

    def test_move_action(self):
        run, ids = self.make_run([model_action("move", "memory/fact.md", new_target="memory/old/fact.md")])
        self.approve(run, ids)
        result = apply_module.apply(run, ids, self.identity())
        self.assertFalse((self.root / "memory" / "fact.md").exists())
        self.assertEqual(self.read("memory/old/fact.md"), FACT)
        self.assertEqual([item["path"] for item in result.files], ["memory/fact.md", "memory/old/fact.md"])

    def test_command_json(self):
        run, ids = self.make_run([model_action("modify", "memory/fact.md", FACT + "More.\n")])
        self.approve(run, ids)
        args = argparse.Namespace(repo=self.root, run=None, json=True, dry_run=False, actions=None, all_approved=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(apply_command.run(args, None), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["applied"], ids)
        self.assertEqual(data["run_state"], engine.APPLIED)


if __name__ == "__main__":
    unittest.main()
