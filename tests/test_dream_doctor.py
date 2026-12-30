"""Tests for the command `dream doctor`.

Run me when: I change src/dream/commands/doctor.py.

No test uses the network or a model. The home directory, the configuration directory and the
state directory are in a temporary directory. The key value is built at run time.
"""
import argparse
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

from dream import adapters, cli, policy, repo_identity
from dream.commands import doctor
from dream.config import Config, Models, load_config
from dream.errors import EXIT_FAILED, EXIT_OK
from dream.providers.http import HttpTransport

PROVIDER = "openai"
KEY_VARIABLE = doctor.KEY_VARIABLES[PROVIDER]
SMALL = "synthetic-small"
LARGE = "synthetic-large"

COMMIT_OPTIONS = (
    "-c",
    "user.name=Synthetic Author",
    "-c",
    "user.email=author@example.invalid",
    "-c",
    "commit.gpgsign=false",
)

CONFIG_TEXT = f"""\
[models]
provider = "{PROVIDER}"
extraction = "{SMALL}"
consolidation = "{LARGE}"
"""


def price_table(*models: str) -> str:
    lines = ["version = 1", "unit_tokens = 1000000"]
    for model in models:
        lines += [
            "",
            f'[{PROVIDER}."{model}"]',
            'currency = "USD"',
            'date = "2026-01-01"',
            'source = "https://example.invalid/prices"',
            "",
            f'[[{PROVIDER}."{model}".tiers]]',
            "standard_input = 1.0",
            "standard_output = 2.0",
            "batch_input = 0.5",
            "batch_output = 1.0",
        ]
    return "\n".join(lines) + "\n"


def secret_value() -> str:
    """A key-like text. The parts are joined at run time, so that no tracked file has the text."""
    return "-".join(["sk", "synthetic", "doctor", "0123456789" * 3])


class DoctorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.home = base / "home"
        self.config_dir = base / "config"
        self.state_dir = base / "state"
        self.repo = base / "repo"
        for directory in (self.home, self.config_dir, self.repo):
            directory.mkdir()

        environment = {
            "DREAM_CONFIG_DIR": str(self.config_dir),
            "DREAM_STATE_DIR": str(self.state_dir),
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            KEY_VARIABLE: secret_value(),
        }
        patcher = mock.patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)
        for variable in doctor.KEY_VARIABLES.values():
            if variable != KEY_VARIABLE:
                os.environ.pop(variable, None)
        home_patcher = mock.patch.object(doctor, "user_home", return_value=self.home)
        home_patcher.start()
        self.addCleanup(home_patcher.stop)

        (self.config_dir / "config.toml").write_text(CONFIG_TEXT, encoding="utf-8")
        (self.config_dir / "pricing.toml").write_text(price_table(SMALL, LARGE), encoding="utf-8")

        self.git("init", "-q")
        (self.repo / "memory").mkdir()
        (self.repo / "memory" / "fact.md").write_text("A synthetic fact.\n", encoding="utf-8")
        self.git("add", "-A")
        self.git(*COMMIT_OPTIONS, "commit", "-q", "-m", "Synthetic commit")

    def git(self, *arguments):
        subprocess.run(["git", *arguments], cwd=str(self.repo), check=True, capture_output=True)

    def call(self, *options):
        """Run `dream doctor` through the CLI. Return (exit code, stdout)."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = cli.main(["doctor", "--repo", str(self.repo), *options])
        return code, output.getvalue()

    def checks(self, config=None):
        return doctor.run_checks(self.repo, config if config is not None else load_config())

    def find(self, checks, section, name=None):
        return [check for check in checks if check.section == section and (name is None or check.name == name)]

    def install_skill(self, directory, name, text):
        folder = self.home.joinpath(*directory.split("/"), name)
        folder.mkdir(parents=True)
        (folder / doctor.SKILL_FILE_NAME).write_text(text, encoding="utf-8")

    # ----- the required tests

    def test_clone_document_permissions_and_invalid_override(self):
        key = repo_identity.resolve(self.repo).clone_id
        path = self.config_dir / "apply" / f"{key}.toml"
        path.parent.mkdir()
        path.write_text('allowed_paths = ["HANDOFF.md"]', encoding="utf-8")
        code, text = self.call("--json")
        self.assertEqual(code, EXIT_OK, text)
        check, = [c for c in json.loads(text) if c["section"] == doctor.SECTION_REPOSITORY
                  and c["name"] == "documents"]
        self.assertIn("HANDOFF.md", check["detail"])
        self.assertIn(str(path), check["detail"])
        path.write_text('allowed_paths = ["server.py"]', encoding="utf-8")
        code, text = self.call("--json")
        self.assertEqual(code, EXIT_FAILED, text)
        self.assertTrue(any(c["name"] == "documents" and c["status"] == doctor.FAIL
                            for c in json.loads(text)))

    def test_reports_each_section(self):
        code, text = self.call()
        self.assertEqual(code, EXIT_OK, text)
        lines = text.splitlines()
        for section in doctor.SECTIONS:
            matching = [line for line in lines if line.split(None, 1)[1].startswith(section + ":")]
            self.assertTrue(matching, f"no line for the section {section}")
        for line in lines[:-1]:
            self.assertIn(line.split()[0], doctor.STATUSES)
        self.assertIn("checks:", lines[-1])

        code, text = self.call("--json")
        self.assertEqual(code, EXIT_OK)
        data = json.loads(text)
        self.assertIsInstance(data, list)
        self.assertEqual({item["section"] for item in data}, set(doctor.SECTIONS))
        for item in data:
            self.assertEqual(sorted(item), ["detail", "name", "section", "status"])
            self.assertIn(item["status"], doctor.STATUSES)
        self.assertEqual(len(data), len(lines) - 1)

        # Each adapter of the fixed list has one line, with its coverage for this repository.
        names = [item["name"] for item in data if item["section"] == doctor.SECTION_ADAPTER]
        self.assertEqual(names, list(adapters.ADAPTER_MODULES))
        memory = [item for item in data if item["name"] == "repository_memory"][0]
        self.assertEqual(memory["status"], doctor.OK)
        self.assertIn("complete", memory["detail"])
        self.assertIn("read 1", memory["detail"])

    def test_key_value_never_printed(self):
        secret = secret_value()
        for options in ((), ("--json",)):
            code, text = self.call(*options)
            self.assertEqual(code, EXIT_OK, text)
            self.assertNotIn(secret, text)
            self.assertIn(KEY_VARIABLE, text)
        key = self.find(self.checks(), doctor.SECTION_KEY, KEY_VARIABLE)
        self.assertEqual([(check.status, check.detail) for check in key], [(doctor.OK, "set")])

        del os.environ[KEY_VARIABLE]
        key = self.find(self.checks(), doctor.SECTION_KEY, KEY_VARIABLE)
        self.assertEqual(len(key), 1)
        self.assertEqual(key[0].status, doctor.FAIL)
        self.assertTrue(key[0].detail.startswith("not set"))

    def test_missing_adapter_reported(self):
        found, _missing = adapters.load_adapters()
        present = {name: adapter for name, adapter in found.items() if name not in ("codex", "imported")}
        with mock.patch.object(adapters, "load_adapters", return_value=(present, ["codex", "imported"])):
            code, text = self.call("--json")
        self.assertEqual(code, EXIT_OK, text)
        data = [item for item in json.loads(text) if item["section"] == doctor.SECTION_ADAPTER]
        self.assertEqual([item["name"] for item in data], list(adapters.ADAPTER_MODULES))
        for item in data:
            if item["name"] in ("codex", "imported"):
                self.assertEqual(item["status"], doctor.WARN)
                self.assertIn("adapter not implemented", item["detail"])
            else:
                self.assertNotIn("adapter not implemented", item["detail"])

    def test_exit_code_when_a_check_fails(self):
        # The base fixture has warnings only (no authorization, no skill): the exit code is 0.
        checks = self.checks()
        self.assertIn(doctor.WARN, {check.status for check in checks})
        self.assertNotIn(doctor.FAIL, {check.status for check in checks})
        self.assertEqual(self.call()[0], EXIT_OK)

        # A model that is not in the price table is a failure: the exit code is 1.
        (self.config_dir / "pricing.toml").write_text(price_table(SMALL), encoding="utf-8")
        code, text = self.call()
        self.assertEqual(code, EXIT_FAILED)
        failed = [line for line in text.splitlines() if line.startswith(doctor.FAIL)]
        self.assertEqual(len(failed), 1)
        self.assertIn(LARGE, failed[0])
        code, text = self.call("--json")
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual([item["name"] for item in json.loads(text) if item["status"] == doctor.FAIL], [LARGE])

    def test_no_network_call(self):
        def refuse(*args, **kwargs):
            raise AssertionError("dream doctor made a network call")

        with (
            mock.patch.object(socket, "socket", side_effect=refuse) as new_socket,
            mock.patch.object(socket, "create_connection", side_effect=refuse) as connection,
            mock.patch.object(socket, "getaddrinfo", side_effect=refuse) as lookup,
            mock.patch.object(urllib.request, "urlopen", side_effect=refuse) as urlopen,
            mock.patch.object(HttpTransport, "request", side_effect=refuse) as transport,
        ):
            code, text = self.call()
            json_code, _json_text = self.call("--json")
        self.assertEqual((code, json_code), (EXIT_OK, EXIT_OK), text)
        for patched in (new_socket, connection, lookup, urlopen, transport):
            self.assertEqual(patched.call_count, 0)

    # ----- more tests

    def test_writes_no_file(self):
        before = sorted(str(path) for path in self.config_dir.parent.rglob("*") if ".git" not in path.parts)
        self.call()
        after = sorted(str(path) for path in self.config_dir.parent.rglob("*") if ".git" not in path.parts)
        self.assertEqual(before, after)
        self.assertFalse(self.state_dir.exists())

    def test_models_not_set(self):
        (self.config_dir / "config.toml").unlink()
        checks = self.checks()
        models = self.find(checks, doctor.SECTION_MODELS)
        self.assertEqual([check.name for check in models], ["provider", "extraction", "consolidation"])
        self.assertEqual({check.status for check in models}, {doctor.FAIL})
        # With no provider, the command shows the key variable of each provider.
        keys = {check.name: check for check in self.find(checks, doctor.SECTION_KEY)}
        self.assertEqual(sorted(keys), sorted(doctor.KEY_VARIABLES.values()))
        self.assertEqual(keys[KEY_VARIABLE].detail, "set")
        self.assertEqual(doctor.exit_code(checks), EXIT_FAILED)

    def test_bad_configuration_file(self):
        (self.config_dir / "config.toml").write_text("[models\n", encoding="utf-8")
        checks = self.checks(Config(models=Models(provider=PROVIDER, extraction=SMALL, consolidation=LARGE)))
        file_check = self.find(checks, doctor.SECTION_CONFIG, "file")
        self.assertEqual([check.status for check in file_check], [doctor.FAIL])

    def test_price_table_date(self):
        prices = {check.name: check for check in self.find(self.checks(), doctor.SECTION_PRICING)}
        self.assertEqual(prices["table"].status, doctor.OK)
        for model in (SMALL, LARGE):
            self.assertEqual(prices[model].status, doctor.OK)
            self.assertIn("2026-01-01", prices[model].detail)

    @unittest.skipUnless(os.name == "posix", "file modes are POSIX only")
    def test_state_directory_permissions(self):
        state = self.find(self.checks(), doctor.SECTION_STATE)
        self.assertEqual([check.status for check in state], [doctor.OK])
        self.assertIn("does not exist", state[0].detail)

        self.state_dir.mkdir(mode=0o700)
        os.chmod(self.state_dir, 0o700)
        state = self.find(self.checks(), doctor.SECTION_STATE, "directory")
        self.assertEqual([check.status for check in state], [doctor.OK])

        os.chmod(self.state_dir, 0o755)
        state = self.find(self.checks(), doctor.SECTION_STATE, "directory")
        self.assertEqual([check.status for check in state], [doctor.WARN])
        self.assertIn("0755", state[0].detail)

    def test_repository_not_found(self):
        outside = self.config_dir.parent / "outside"
        outside.mkdir()
        checks = doctor.run_checks(outside, load_config())
        root = self.find(checks, doctor.SECTION_REPOSITORY, "root")
        self.assertEqual([check.status for check in root], [doctor.FAIL])
        self.assertEqual({check.status for check in self.find(checks, doctor.SECTION_ADAPTER)}, {doctor.WARN})
        self.assertEqual(doctor.exit_code(checks), EXIT_FAILED)

    def test_authorization_state(self):
        state = self.find(self.checks(), doctor.SECTION_REPOSITORY, "authorization")
        self.assertEqual([check.status for check in state], [doctor.WARN])
        self.assertIn("not authorized", state[0].detail)

        identity = repo_identity.resolve(self.repo)
        policy.authorize(identity, "anthropic", "public")
        state = self.find(self.checks(), doctor.SECTION_REPOSITORY, "authorization")
        self.assertEqual([check.status for check in state], [doctor.WARN])
        self.assertIn(f"'{PROVIDER}' is not authorized", state[0].detail)

        policy.authorize(identity, PROVIDER, "public")
        state = self.find(self.checks(), doctor.SECTION_REPOSITORY, "authorization")
        self.assertEqual([check.status for check in state], [doctor.OK])
        self.assertIn("public", state[0].detail)

        policy.policy_path().write_text("version = 99\n", encoding="utf-8")
        state = self.find(self.checks(), doctor.SECTION_REPOSITORY, "authorization")
        self.assertEqual([check.status for check in state], [doctor.FAIL])

    def test_disabled_source(self):
        (self.config_dir / "config.toml").write_text(CONFIG_TEXT + "\n[sources]\ngit = false\n", encoding="utf-8")
        git = self.find(self.checks(), doctor.SECTION_ADAPTER, "git_history")
        self.assertEqual([check.status for check in git], [doctor.OK])
        self.assertIn("disabled", git[0].detail)

    def test_failed_adapter_is_a_failure(self):
        class Broken:
            name = "broken"

            def collect(self, context):
                raise ValueError("synthetic failure")

        found, missing = adapters.load_adapters()
        found = dict(found, documents=Broken())
        with mock.patch.object(adapters, "load_adapters", return_value=(found, missing)):
            checks = self.checks()
        documents = self.find(checks, doctor.SECTION_ADAPTER, "documents")
        self.assertEqual([check.status for check in documents], [doctor.FAIL])
        self.assertIn("synthetic failure", documents[0].detail)
        self.assertEqual(doctor.exit_code(checks), EXIT_FAILED)

    def test_skill_files_and_name_conflict(self):
        skills = self.find(self.checks(), doctor.SECTION_SKILLS)
        self.assertEqual(
            [(check.name, check.status) for check in skills],
            [("~/.claude/skills", doctor.WARN), ("~/.agents/skills", doctor.WARN), ("~/.copilot/skills", doctor.OK)],
        )

        ours = f"---\nname: dream\ndescription: Synthetic.\n---\n<!-- {doctor.SKILL_MARKER} -->\n"
        self.install_skill(".claude/skills", "dream", ours)
        self.install_skill(".claude/skills", "dream-now", "---\nname: dream-now\ndescription: Foreign.\n---\n")
        self.install_skill(".claude/skills", "other", "---\nname: other\ndescription: Foreign.\n---\n")
        self.install_skill(".agents/skills", "my-dream", ours)
        checks = self.checks()
        skills = {check.name: check for check in self.find(checks, doctor.SECTION_SKILLS)}
        self.assertEqual(skills["~/.claude/skills/dream"].status, doctor.OK)
        self.assertEqual(skills["~/.claude/skills/dream-now"].status, doctor.WARN)
        self.assertIn("name conflict", skills["~/.claude/skills/dream-now"].detail)
        self.assertNotIn("~/.claude/skills/other", skills)
        self.assertEqual(skills["~/.agents/skills/my-dream"].status, doctor.OK)
        self.assertEqual(doctor.exit_code(checks), EXIT_OK)

    def test_python_version(self):
        old = self.find(doctor.run_checks(self.repo, load_config(), python_version=(3, 10, 4)), doctor.SECTION_PYTHON)
        self.assertEqual([check.status for check in old], [doctor.FAIL])
        new = self.find(self.checks(), doctor.SECTION_PYTHON)
        self.assertEqual([check.status for check in new], [doctor.OK])

    def test_run_takes_the_namespace_of_the_cli(self):
        args = argparse.Namespace(repo=self.repo, json=True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = doctor.run(args, load_config())
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(len(json.loads(output.getvalue())), len(self.checks()))


if __name__ == "__main__":
    unittest.main()
