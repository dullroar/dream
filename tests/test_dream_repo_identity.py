"""Tests for the Git repository identity.

Run me when: I change src/dream/repo_identity.py.
"""
import dataclasses
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import repo_identity
from dream.errors import UsageError

COMMIT_OPTIONS = ("-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


def real(path):
    return Path(os.path.realpath(path))


class RepoIdentityTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = real(holder.name)
        # Git must not use the configuration of the user, and must not find a
        # repository above the temporary directory.
        env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self.tmp),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The patch restores these variables when the test stops.
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            os.environ.pop(name, None)

    def git(self, cwd, *args):
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, f"git {args} failed: {result.stderr}")
        return result.stdout.strip()

    def make_repo(self, name, commit=True):
        path = self.tmp / name
        path.mkdir()
        self.git(path, "init", "-q")
        if commit:
            self.commit(path, "first")
        return path

    def commit(self, path, message):
        self.git(path, *COMMIT_OPTIONS, "commit", "-q", "--allow-empty", "-m", message)

    def test_nested_directory(self):
        repo = self.make_repo("repo")
        nested = repo / "a" / "b"
        nested.mkdir(parents=True)
        note = nested / "note.txt"
        note.write_text("text\n", encoding="utf-8")

        top = repo_identity.resolve(repo)
        deep = repo_identity.resolve(nested)
        from_file = repo_identity.resolve(note)

        self.assertEqual(top.root, repo)
        self.assertEqual(top.git_dir, repo / ".git")
        self.assertEqual(top.common_dir, repo / ".git")
        self.assertEqual(top.head, self.git(repo, "rev-parse", "HEAD"))
        self.assertEqual(len(top.head), 40)
        self.assertFalse(top.is_submodule)
        self.assertEqual(deep, top)
        self.assertEqual(from_file, top)
        self.assertEqual(len(top.clone_id), 64)
        self.assertEqual(len(top.worktree_id), 64)
        self.assertNotEqual(top.clone_id, top.worktree_id)

    def test_worktree_and_clone_differ(self):
        repo = self.make_repo("repo")
        self.git(repo, "remote", "add", "origin", "https://example.invalid/team/project.git")
        tree = self.tmp / "tree"
        self.git(repo, "worktree", "add", "-q", "-b", "side", str(tree))
        clone = self.tmp / "clone"
        self.git(self.tmp, "clone", "-q", str(repo), str(clone))
        self.git(clone, "remote", "set-url", "origin", "https://example.invalid/team/project.git")

        main = repo_identity.resolve(repo)
        side = repo_identity.resolve(tree)
        other = repo_identity.resolve(clone)

        # Two worktrees of one clone: the same clone, different worktrees.
        self.assertEqual(side.clone_id, main.clone_id)
        self.assertNotEqual(side.worktree_id, main.worktree_id)
        self.assertEqual(side.common_dir, main.common_dir)
        self.assertNotEqual(side.git_dir, main.git_dir)
        self.assertEqual(side.root, tree)
        self.assertEqual(side.branch, "side")
        self.assertFalse(side.is_submodule)

        # Two clones with the same remote URL and the same HEAD: different clones.
        self.assertEqual(other.remotes, main.remotes)
        self.assertEqual(other.head, main.head)
        self.assertNotEqual(other.clone_id, main.clone_id)
        self.assertNotEqual(other.worktree_id, main.worktree_id)

    def test_no_remote_and_detached_head(self):
        repo = self.make_repo("repo")
        self.git(repo, "checkout", "-q", "-b", "work")

        on_branch = repo_identity.resolve(repo)
        self.assertEqual(dict(on_branch.remotes), {})
        self.assertEqual(on_branch.branch, "work")

        self.git(repo, "checkout", "-q", "--detach")
        detached = repo_identity.resolve(repo)
        self.assertEqual(detached.branch, "")
        self.assertEqual(detached.head, on_branch.head)
        self.assertEqual(dict(detached.remotes), {})
        self.assertEqual(detached.clone_id, on_branch.clone_id)

    def test_submodule_not_crossed(self):
        library = self.make_repo("library")
        parent = self.make_repo("parent")
        self.git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), "lib")
        self.commit(parent, "add the submodule")
        inside = parent / "lib" / "docs"
        inside.mkdir()

        outer = repo_identity.resolve(parent)
        inner = repo_identity.resolve(inside)

        self.assertEqual(inner.root, parent / "lib")
        self.assertTrue(inner.is_submodule)
        self.assertFalse(outer.is_submodule)
        self.assertEqual(outer.root, parent)
        self.assertNotEqual(inner.clone_id, outer.clone_id)
        self.assertNotEqual(inner.worktree_id, outer.worktree_id)
        self.assertEqual(inner.head, self.git(library, "rev-parse", "HEAD"))
        self.assertNotEqual(inner.head, outer.head)

    def test_not_a_repository(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        with self.assertRaises(UsageError) as caught:
            repo_identity.resolve(plain)
        self.assertEqual(caught.exception.exit_code, 2)
        with self.assertRaises(UsageError):
            repo_identity.resolve(self.tmp / "missing")

    def test_no_commit(self):
        repo = self.make_repo("empty", commit=False)
        identity = repo_identity.resolve(repo)
        self.assertEqual(identity.head, "")
        self.assertNotEqual(identity.branch, "")
        self.assertEqual(identity.root, repo)

    def test_remotes_and_password(self):
        repo = self.make_repo("repo")
        secret = "".join(["pa", "ss", "word"])
        self.git(repo, "remote", "add", "origin", f"https://user:{secret}@example.invalid/a.git")
        self.git(repo, "remote", "add", "up.stream", "ssh://git@example.invalid/b.git")
        identity = repo_identity.resolve(repo)
        self.assertEqual(
            dict(identity.remotes),
            {"origin": "https://user@example.invalid/a.git", "up.stream": "ssh://git@example.invalid/b.git"},
        )

    def test_result_is_frozen(self):
        identity = repo_identity.resolve(self.make_repo("repo"))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            identity.head = "x"
        with self.assertRaises(TypeError):
            identity.remotes["origin"] = "x"

    def test_git_location_variables_are_ignored(self):
        repo = self.make_repo("repo")
        other = self.make_repo("other")
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
            identity = repo_identity.resolve(repo)
        self.assertEqual(identity.root, repo)


if __name__ == "__main__":
    unittest.main()
