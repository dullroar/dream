"""Tests for the repository lock and the collect lock.

Run me when: I change src/dream/locks.py.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dream
from dream import locks
from dream.errors import EXIT_LOCKED, DreamError, LockedError

SRC_DIR = str(Path(dream.__file__).resolve().parent.parent)

# The child tries one lock. It prints the result and stops.
TRY_SCRIPT = """
import sys
from dream import locks
from dream.errors import LockedError
kind, clone_id = sys.argv[1], sys.argv[2]
manager = locks.collect_lock() if kind == "collect" else locks.repo_lock(clone_id)
try:
    with manager:
        print("acquired")
except LockedError as exc:
    print("locked", exc.exit_code)
"""

# The child takes one lock, reports it, and holds it until its standard input closes.
HOLD_SCRIPT = """
import sys
from dream import locks
kind, clone_id = sys.argv[1], sys.argv[2]
manager = locks.collect_lock() if kind == "collect" else locks.repo_lock(clone_id)
with manager:
    print("held", flush=True)
    sys.stdin.read()
"""


class LockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_dir = Path(tmp.name) / "state"
        patch = mock.patch.dict(os.environ, {"DREAM_STATE_DIR": str(self.state_dir)})
        patch.start()
        self.addCleanup(patch.stop)

    def child_env(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = SRC_DIR
        env["DREAM_STATE_DIR"] = str(self.state_dir)
        return env

    def try_in_child(self, kind, clone_id="-"):
        result = subprocess.run(
            [sys.executable, "-c", TRY_SCRIPT, kind, clone_id],
            env=self.child_env(), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def start_holder(self, kind, clone_id="-"):
        child = subprocess.Popen(
            [sys.executable, "-c", HOLD_SCRIPT, kind, clone_id],
            env=self.child_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(self.stop_holder, child)
        line = child.stdout.readline().strip()
        if line != "held":
            child.kill()
            self.fail("The child did not take the lock: " + child.stderr.read())
        return child

    def stop_holder(self, child):
        if child.poll() is None:
            child.kill()
        child.wait(timeout=60)
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None and not stream.closed:
                stream.close()

    # ----- required tests

    def test_second_holder_fails(self):
        with locks.repo_lock("clone-a") as path:
            self.assertEqual(path.parent, self.state_dir / "locks")
            self.assertEqual(self.try_in_child("repo", "clone-a"), f"locked {EXIT_LOCKED}")
        with locks.collect_lock():
            self.assertEqual(self.try_in_child("collect"), f"locked {EXIT_LOCKED}")
        # The other direction: a child holds the lock, and this process fails at once.
        self.start_holder("repo", "clone-a")
        with self.assertRaises(LockedError) as caught:
            with locks.repo_lock("clone-a"):
                self.fail("The second holder got the lock.")
        self.assertEqual(caught.exception.exit_code, EXIT_LOCKED)

    def test_released_after_exit(self):
        # A normal exit of the context manager releases the lock.
        with locks.repo_lock("clone-a"):
            pass
        self.assertEqual(self.try_in_child("repo", "clone-a"), "acquired")
        # A process that stops without a release does not leave a stale lock.
        child = self.start_holder("repo", "clone-a")
        self.assertEqual(self.try_in_child("repo", "clone-a"), f"locked {EXIT_LOCKED}")
        child.kill()
        child.wait(timeout=60)
        lock_file = locks.repo_lock_path("clone-a")
        self.assertTrue(lock_file.exists())  # The file stays. Its existence is not the lock.
        with locks.repo_lock("clone-a"):
            pass
        self.assertEqual(self.try_in_child("repo", "clone-a"), "acquired")

    def test_different_repositories_do_not_block(self):
        with locks.repo_lock("clone-a"):
            self.assertEqual(self.try_in_child("repo", "clone-b"), "acquired")
            self.assertEqual(self.try_in_child("collect"), "acquired")
            with locks.repo_lock("clone-b"), locks.collect_lock():
                self.assertEqual(self.try_in_child("repo", "clone-b"), f"locked {EXIT_LOCKED}")
        self.assertNotEqual(locks.repo_lock_path("clone-a"), locks.repo_lock_path("clone-b"))

    # ----- more tests

    def test_second_holder_in_same_process_fails(self):
        with locks.repo_lock("clone-a"):
            with self.assertRaises(LockedError):
                with locks.repo_lock("clone-a"):
                    self.fail("The second holder got the lock.")
        with locks.collect_lock():
            with self.assertRaises(LockedError):
                with locks.collect_lock():
                    self.fail("The second holder got the lock.")

    def test_released_after_exception(self):
        with self.assertRaises(ValueError):
            with locks.repo_lock("clone-a"):
                raise ValueError("stop")
        with locks.repo_lock("clone-a"):
            pass
        self.assertEqual(self.try_in_child("repo", "clone-a"), "acquired")

    def test_unsafe_clone_id_is_refused(self):
        for bad in ("", "../x", "a/b", "a\\b", ".hidden", "a" * 200, None):
            with self.subTest(bad=bad):
                with self.assertRaises(DreamError):
                    with locks.repo_lock(bad):
                        self.fail("An unsafe identifier got a lock.")
        self.assertFalse((self.state_dir / "x.lock").exists())

    @unittest.skipUnless(os.name == "posix", "file modes are a POSIX function")
    def test_lock_directory_is_private(self):
        with locks.repo_lock("clone-a") as path:
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(path.stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
