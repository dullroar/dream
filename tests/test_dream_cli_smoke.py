"""Smoke test for the CLI. The tests of the grammar are in test_dream_cli.py.

Run me when: I change src/dream/cli.py.
"""
import contextlib
import io
import unittest

from dream import __version__, cli


class CliSmokeTests(unittest.TestCase):
    def test_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            cli.main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_two_entry_points(self):
        self.assertTrue(callable(cli.main))
        self.assertTrue(callable(cli.main_now))


if __name__ == "__main__":
    unittest.main()
