"""Tests for the command grammar and the dispatch to the command modules.

Run me when: I change src/dream/cli.py or the options of a module in src/dream/commands/.
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import __version__, cli
from dream.config import Config
from dream.errors import EXIT_NOT_IMPLEMENTED, EXIT_OK, EXIT_STALE, EXIT_USAGE, DreamError, UsageError

ALL_COMMANDS = ("submit", "status", "collect", "review", "apply", "cancel", "doctor", "purge", "authorize", "now", "kickoff")


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        env = mock.patch.dict(
            os.environ,
            {"DREAM_CONFIG_DIR": str(self.temp / "config"), "DREAM_STATE_DIR": str(self.temp / "state")},
        )
        env.start()
        self.addCleanup(env.stop)

    def call(self, argv, entry=cli.main):
        """Run an entry point. Return the exit code, the stdout text and the stderr text."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entry(argv)
        return code, out.getvalue(), err.getvalue()

    def record_run(self, command, result=EXIT_OK):
        """Replace `run` of one command module. Return the mock."""
        patcher = mock.patch.object(cli.command_module(command), "run", return_value=result)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def record_stub(self, *commands):
        """Make `run` of each command raise "not implemented", as a stub does."""
        for command in commands:
            self.record_run(command).side_effect = DreamError("not implemented", EXIT_NOT_IMPLEMENTED)

    def test_all_subcommands_parse(self):
        self.assertEqual(tuple(cli.COMMANDS), ALL_COMMANDS)
        for name in ALL_COMMANDS:
            with self.subTest(command=name):
                args = cli.parse_args([name])
                self.assertEqual(args.command, name)
                module = cli.command_module(name)
                self.assertTrue(callable(module.configure))
                self.assertTrue(callable(module.run))
                # Do not call the real `run` here: a command step implements it, and it reads the home directory.

    def test_submit_alias(self):
        self.assertEqual(cli.parse_args([]).command, "submit")
        self.assertEqual(cli.parse_args(["--dry-run"]).command, "submit")
        self.assertEqual(vars(cli.parse_args(["--dry-run", "--run", "r1"])), vars(cli.parse_args(["submit", "--dry-run", "--run", "r1"])))
        run = self.record_run("submit")
        self.assertEqual(self.call([])[0], EXIT_OK)
        self.assertEqual(self.call(["submit"])[0], EXIT_OK)
        self.assertEqual(run.call_count, 2)
        first, second = (call.args[0] for call in run.call_args_list)
        self.assertEqual(vars(first), vars(second))
        self.assertIsInstance(run.call_args.args[1], Config)

    def test_dream_now_entry(self):
        run = self.record_run("now", result=EXIT_OK)
        submit = self.record_run("submit")
        code, _, _ = self.call(["--dry-run", "--repo", str(self.temp)], entry=cli.main_now)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(run.call_count, 1)
        submit.assert_not_called()
        now_args = run.call_args.args[0]
        self.assertEqual(now_args.command, "now")
        self.assertTrue(now_args.dry_run)
        self.assertEqual(now_args.repo, self.temp)
        # `dream now` gives the same arguments, with the exception of the program name.
        self.assertEqual(self.call(["now", "--dry-run", "--repo", str(self.temp)])[0], EXIT_OK)
        dream_args = run.call_args.args[0]
        self.assertEqual({**vars(dream_args), "prog": "dream-now"}, vars(now_args))
        # `dream-now` takes no command.
        code, _, err = self.call(["status"], entry=cli.main_now)
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("dream-now", err)
        self.assertEqual(run.call_count, 2)

    def test_dream_now_stub_is_not_implemented(self):
        self.record_stub("now")
        code, out, err = self.call([], entry=cli.main_now)
        self.assertEqual(code, EXIT_NOT_IMPLEMENTED)
        self.assertEqual(out, "")
        self.assertIn("not implemented", err)

    def test_common_options(self):
        repo = str(self.temp / "repo")
        options = ["--repo", repo, "--run", "run-7", "--json", "--dry-run", "--max-cost-usd", "1.5", "--full-audit"]
        for name in ALL_COMMANDS:
            with self.subTest(command=name):
                args = cli.parse_args([name] + options)
                self.assertEqual(args.repo, Path(repo))
                self.assertEqual(args.run, "run-7")
                self.assertIs(args.json, True)
                self.assertIs(args.dry_run, True)
                self.assertEqual(args.max_cost_usd, 1.5)
                self.assertIs(args.full_audit, True)
        defaults = cli.parse_args(["status"])
        self.assertEqual(defaults.repo, Path.cwd())
        self.assertIsNone(defaults.run)
        self.assertIs(defaults.json, False)
        self.assertIs(defaults.dry_run, False)
        self.assertIsNone(defaults.max_cost_usd)
        self.assertIs(defaults.full_audit, False)

    def test_command_options(self):
        for name in ("status", "collect"):
            self.assertIs(cli.parse_args([name, "--all"]).all, True)
            self.assertIs(cli.parse_args([name]).all, False)
        with self.assertRaises(UsageError):
            cli.parse_args(["review", "--all"])

        self.assertEqual(cli.parse_args(["apply", "--actions", "a1,a2,a1"]).actions, ["a1", "a2"])
        self.assertIs(cli.parse_args(["apply", "--all-approved"]).all_approved, True)
        plain = cli.parse_args(["apply"])
        self.assertIsNone(plain.actions)
        self.assertIs(plain.all_approved, False)
        for bad in (["--actions", "a1,,a2"], ["--actions", ""], ["--actions", "a1", "--all-approved"]):
            with self.subTest(bad=bad), self.assertRaises(UsageError):
                cli.parse_args(["apply"] + bad)

        args = cli.parse_args(
            ["authorize", "--provider", "openai", "--provider", "anthropic", "--classification", "work", "--allow-transcripts"]
        )
        self.assertEqual(args.provider, ["openai", "anthropic"])
        self.assertEqual(args.classification, "work")
        self.assertIs(args.allow_transcripts, True)
        self.assertIs(args.revoke, False)
        self.assertIs(cli.parse_args(["authorize", "--revoke"]).revoke, True)
        for bad in (["--provider", "other"], ["--classification", "secret"]):
            with self.subTest(bad=bad), self.assertRaises(UsageError):
                cli.parse_args(["authorize"] + bad)

    def test_grammar_has_no_positional_path(self):
        run = self.record_run("submit")
        status = self.record_run("status")
        for argv in (["some/path"], ["submit", "some/path"], ["--dry-run", "status"], ["status", "extra"]):
            with self.subTest(argv=argv):
                code, out, err = self.call(argv)
                self.assertEqual(code, EXIT_USAGE)
                self.assertEqual(out, "")
                self.assertIn("unrecognized arguments", err)
        run.assert_not_called()
        status.assert_not_called()

    def test_bad_option_values(self):
        for argv in (
            ["--max-cost-usd", "-1"],
            ["--max-cost-usd", "nan"],
            ["--max-cost-usd", "inf"],
            ["--max-cost-usd", "much"],
            ["--run", ""],
            ["--repo"],
            ["--dry"],
            ["--no-such-option"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.call(argv)
                self.assertEqual(code, EXIT_USAGE)
                self.assertIn("usage:", err)

    def test_error_gives_exit_code(self):
        self.record_stub("status")
        code, out, err = self.call(["status"])
        self.assertEqual(code, EXIT_NOT_IMPLEMENTED)
        self.assertEqual(out, "")
        self.assertEqual(err, "dream: not implemented\n")

        with mock.patch.object(cli.command_module("review"), "run", side_effect=DreamError("the run is stale", EXIT_STALE)):
            code, out, err = self.call(["review"])
        self.assertEqual(code, EXIT_STALE)
        self.assertEqual(out, "")
        self.assertIn("the run is stale", err)

        code, out, err = self.call(["status", "--no-such-option"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertEqual(out, "")
        self.assertIn("--no-such-option", err)

    def test_run_result_is_the_exit_code(self):
        self.record_run("doctor", result=EXIT_STALE)
        self.assertEqual(self.call(["doctor"])[0], EXIT_STALE)

    def test_bad_configuration_gives_usage_error(self):
        config_dir = self.temp / "config"
        config_dir.mkdir()
        (config_dir / "config.toml").write_text("[no_such_section]\n", encoding="utf-8")
        run = self.record_run("status")
        code, _, err = self.call(["status"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("no_such_section", err)
        run.assert_not_called()

    def test_json_error_output(self):
        self.record_stub("status", "submit", "now")
        for argv in (["status", "--json"], ["--json"]):
            with self.subTest(argv=argv):
                code, out, err = self.call(argv)
                self.assertEqual(code, EXIT_NOT_IMPLEMENTED)
                self.assertEqual(err, "")
                self.assertEqual(json.loads(out), {"error": "not implemented", "exit_code": EXIT_NOT_IMPLEMENTED})
                self.assertEqual(len(out.splitlines()), 1)

        code, out, err = self.call(["--json"], entry=cli.main_now)
        self.assertEqual(code, EXIT_NOT_IMPLEMENTED)
        self.assertEqual(json.loads(out)["exit_code"], EXIT_NOT_IMPLEMENTED)

        # An error in the arguments also gives one JSON object.
        code, out, err = self.call(["status", "--json", "--no-such-option"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(sorted(data), ["error", "exit_code"])
        self.assertEqual(data["exit_code"], EXIT_USAGE)
        self.assertIn("--no-such-option", data["error"])

    def test_version_and_help(self):
        for entry, prog in ((cli.main, "dream"), (cli.main_now, "dream-now")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
                entry(["--version"])
            self.assertEqual(caught.exception.code, 0)
            self.assertEqual(out.getvalue().strip(), f"{prog} {__version__}")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            cli.main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        for name in ALL_COMMANDS:
            self.assertIn(name, out.getvalue())

    def test_docstring_states_the_grammar(self):
        for name in ALL_COMMANDS:
            self.assertIn(name, cli.__doc__)
        for option in ("--repo PATH", "--run RUN_ID", "--json", "--dry-run", "--max-cost-usd", "--full-audit", "--all-approved"):
            self.assertIn(option, cli.__doc__)


if __name__ == "__main__":
    unittest.main()
