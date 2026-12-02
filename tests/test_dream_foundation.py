"""Tests for the user directories and the adapter loader.

Run me when: I change src/dream/userdirs.py or src/dream/adapters/__init__.py.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import adapters, userdirs


class UserDirsTests(unittest.TestCase):
    def test_override_variables(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"DREAM_CONFIG_DIR": str(Path(tmp) / "c"), "DREAM_STATE_DIR": str(Path(tmp) / "s")}
            with mock.patch.dict(os.environ, env):
                self.assertEqual(userdirs.config_dir(), Path(tmp) / "c")
                self.assertEqual(userdirs.state_dir(), Path(tmp) / "s")

    def test_ensure_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = userdirs.ensure_private(Path(tmp) / "a" / "b")
            self.assertTrue(path.is_dir())
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)


class AdapterLoaderTests(unittest.TestCase):
    def test_every_module_is_found_or_reported(self):
        found, missing = adapters.load_adapters()
        self.assertEqual(sorted(list(found) + missing), sorted(adapters.ADAPTER_MODULES))


if __name__ == "__main__":
    unittest.main()
