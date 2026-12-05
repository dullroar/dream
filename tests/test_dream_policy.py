"""Tests for the authorization policy.

Run me when: I change src/dream/policy.py.
"""
import datetime
import os
import stat
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dream import config, policy, repo_identity
from dream.errors import EXIT_NOT_AUTHORIZED, NotAuthorizedError, UsageError

COMMIT_OPTIONS = ("-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
REMOTE_URL = "https://example.invalid/team/project.git"
DAY = datetime.date(2026, 1, 2)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        self.config_dir = self.tmp / "config"
        env = {
            "DREAM_CONFIG_DIR": str(self.config_dir),
            "DREAM_STATE_DIR": str(self.tmp / "state"),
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
        self.policy_file = self.config_dir / policy.POLICY_FILE_NAME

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

    def make_repo(self, name, remote=REMOTE_URL):
        path = self.tmp / name
        path.mkdir()
        self.git(path, "init", "-q")
        (path / "file.txt").write_text("text\n", encoding="utf-8")
        self.git(path, "add", "file.txt")
        self.git(path, *COMMIT_OPTIONS, "commit", "-q", "-m", "first")
        if remote:
            self.git(path, "remote", "add", "origin", remote)
        return repo_identity.resolve(path)

    def fake_identity(self, name="a"):
        return SimpleNamespace(clone_id=name * 64, root=self.tmp / ("repo-" + name))

    def assert_denied(self, identity, provider, sources=()):
        with self.assertRaises(NotAuthorizedError) as caught:
            policy.check(identity, provider, sources)
        self.assertEqual(caught.exception.exit_code, EXIT_NOT_AUTHORIZED)
        self.assertIn("dream authorize", str(caught.exception))
        return str(caught.exception)

    # Required tests.

    def test_default_deny(self):
        identity = self.make_repo("one")
        self.assertFalse(self.policy_file.exists())
        for provider in config.PROVIDERS:
            message = self.assert_denied(identity, provider)
            self.assertIn(f"--provider {provider}", message)
            self.assertIn(str(identity.root), message)
        self.assertIsNone(policy.find(identity.clone_id))
        self.assertEqual(policy.load(), {})
        # A check never makes the file.
        self.assertFalse(self.policy_file.exists())

    def test_authorize_then_allowed(self):
        identity = self.make_repo("one")
        entry = policy.authorize(identity, ["openai"], "personal", [policy.SOURCE_TRANSCRIPTS], today=DAY)
        self.assertEqual(entry.clone_id, identity.clone_id)
        self.assertEqual(entry.root, str(identity.root))
        self.assertEqual(entry.providers, ("openai",))
        self.assertEqual(entry.classification, "personal")
        self.assertEqual(entry.sources, (policy.SOURCE_TRANSCRIPTS,))
        self.assertEqual(entry.date, "2026-01-02")
        self.assertEqual(policy.check(identity, "openai"), entry)
        self.assertEqual(policy.check(identity, "openai", [policy.SOURCE_TRANSCRIPTS]), entry)
        # The file is valid TOML with the fields of the entry.
        with self.policy_file.open("rb") as handle:
            data = tomllib.load(handle)
        self.assertEqual(
            data["authorization"],
            [
                {
                    "clone_id": identity.clone_id,
                    "root": str(identity.root),
                    "providers": ["openai"],
                    "classification": "personal",
                    "sources": [policy.SOURCE_TRANSCRIPTS],
                    "date": "2026-01-02",
                }
            ],
        )

    def test_repo_config_cannot_authorize(self):
        identity = self.make_repo("one")
        entry_text = "\n".join(
            [
                "version = 1",
                "[[authorization]]",
                f'clone_id = "{identity.clone_id}"',
                'root = "x"',
                'providers = ["openai", "anthropic"]',
                'classification = "public"',
                'sources = ["transcripts"]',
                'date = "2026-01-02"',
                "",
            ]
        )
        # A repository brings a policy file and a configuration file that try to authorize.
        (identity.root / policy.POLICY_FILE_NAME).write_text(entry_text, encoding="utf-8")
        (identity.root / ".dream" ).mkdir()
        (identity.root / ".dream" / policy.POLICY_FILE_NAME).write_text(entry_text, encoding="utf-8")
        repo_config = identity.root / config.REPO_CONFIG_FILE_NAME
        repo_config.write_text(entry_text, encoding="utf-8")
        self.assert_denied(identity, "openai")
        self.assert_denied(identity, "anthropic")
        self.assertFalse(self.policy_file.exists())
        # The configuration loader refuses the file. It does not make an entry.
        with self.assertRaises(UsageError):
            config.merge_repo_config(config.default_config(), repo_config)
        self.assert_denied(identity, "openai")

        # A repository file also cannot widen an entry that the user made.
        policy.authorize(identity, "openai", "work", today=DAY)
        before = self.policy_file.read_bytes()
        repo_config.write_text('[models]\nprovider = "anthropic"\n', encoding="utf-8")
        merged, warnings = config.merge_repo_config(config.default_config(), repo_config)
        self.assertEqual(merged.models.provider, "")
        self.assertEqual(len(warnings), 1)
        self.assert_denied(identity, "anthropic")
        self.assert_denied(identity, "openai", [policy.SOURCE_TRANSCRIPTS])
        self.assertEqual(self.policy_file.read_bytes(), before)

    def test_clone_with_same_remote_not_authorized(self):
        first = self.make_repo("one")
        second = self.make_repo("two")
        self.assertEqual(dict(first.remotes), dict(second.remotes))
        self.assertNotEqual(first.clone_id, second.clone_id)
        policy.authorize(first, "openai", "work", today=DAY)
        policy.check(first, "openai")
        message = self.assert_denied(second, "openai")
        self.assertIn(str(second.root), message)
        self.assertIsNone(policy.find(second.clone_id))

    def test_provider_must_match(self):
        identity = self.fake_identity()
        policy.authorize(identity, "openai", "personal", today=DAY)
        self.assertEqual(policy.check(identity, "openai").providers, ("openai",))
        message = self.assert_denied(identity, "anthropic")
        self.assertIn("--provider anthropic", message)
        self.assert_denied(identity, "")
        self.assert_denied(identity, "OpenAI")
        self.assert_denied(identity, "not-a-provider")

    def test_revoke(self):
        first, second = self.fake_identity("a"), self.fake_identity("b")
        policy.authorize(first, "openai", "personal", today=DAY)
        policy.authorize(second, "anthropic", "public", today=DAY)
        self.assertTrue(policy.revoke(first.clone_id))
        self.assert_denied(first, "openai")
        self.assertEqual(policy.check(second, "anthropic").classification, "public")
        self.assertEqual(sorted(policy.load()), [second.clone_id])
        # A second revoke finds no entry.
        self.assertFalse(policy.revoke(first.clone_id))
        self.assertTrue(policy.revoke(second.clone_id))
        self.assertEqual(policy.load(), {})

    # More tests.

    def test_source_must_be_permitted(self):
        identity = self.fake_identity()
        policy.authorize(identity, "openai", "personal", today=DAY)
        policy.check(identity, "openai", [])
        message = self.assert_denied(identity, "openai", [policy.SOURCE_TRANSCRIPTS])
        self.assertIn(policy.SOURCE_TRANSCRIPTS, message)
        self.assertIn("--allow-transcripts", message)
        policy.authorize(identity, "openai", "personal", [policy.SOURCE_TRANSCRIPTS], today=DAY)
        policy.check(identity, "openai", [policy.SOURCE_TRANSCRIPTS])
        policy.check(identity, "openai", policy.SOURCE_TRANSCRIPTS)
        self.assert_denied(identity, "openai", [policy.SOURCE_TRANSCRIPTS, "other_source"])

    def test_authorize_replaces_entry_of_same_clone(self):
        identity = self.fake_identity()
        policy.authorize(identity, ["openai", "anthropic"], "personal", [policy.SOURCE_TRANSCRIPTS], today=DAY)
        policy.authorize(identity, ["anthropic", "anthropic"], "work", today=DAY)
        entries = policy.load()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[identity.clone_id].providers, ("anthropic",))
        self.assertEqual(entries[identity.clone_id].sources, ())
        self.assert_denied(identity, "openai")

    def test_authorize_refuses_bad_values(self):
        identity = self.fake_identity()
        bad_calls = [
            (identity, "not-a-provider", "personal", ()),
            (identity, [], "personal", ()),
            (identity, "openai", "secret", ()),
            (identity, "openai", "personal", ["Bad Name"]),
            (SimpleNamespace(clone_id="", root="x"), "openai", "personal", ()),
            (SimpleNamespace(clone_id="a b", root="x"), "openai", "personal", ()),
            (SimpleNamespace(root="x"), "openai", "personal", ()),
        ]
        for call in bad_calls:
            with self.subTest(call=call[1:]), self.assertRaises(UsageError):
                policy.authorize(*call, today=DAY)
        self.assertFalse(self.policy_file.exists())

    def test_identity_without_clone_id_is_denied(self):
        policy.authorize(self.fake_identity(), "openai", "personal", today=DAY)
        self.assert_denied(SimpleNamespace(clone_id="", root=""), "openai")
        self.assert_denied(SimpleNamespace(clone_id=None, root=""), "openai")
        self.assert_denied(object(), "openai")

    def test_invalid_file_denies_and_is_not_replaced(self):
        identity = self.fake_identity()
        policy.authorize(identity, "openai", "personal", today=DAY)
        good = self.policy_file.read_text(encoding="utf-8")
        bad_texts = {
            "not toml": "version = [",
            "no version": good.replace("version = 1", ""),
            "other version": good.replace("version = 1", "version = 2"),
            "unknown key": good + "extra = true\n",
            "unknown provider": good.replace('"openai"', '"other"'),
            "bad classification": good.replace('"personal"', '"secret"'),
            "bad date": good.replace("2026-01-02", "soon"),
            "duplicate": good + good.split("version = 1", 1)[1],
            "missing key": good.replace('classification = "personal"\n', ""),
        }
        for name, text in bad_texts.items():
            with self.subTest(name=name):
                self.assertNotEqual(text, good)
                self.policy_file.write_text(text, encoding="utf-8")
                with self.assertRaises(NotAuthorizedError):
                    policy.check(identity, "openai")
                with self.assertRaises(UsageError):
                    policy.authorize(identity, "anthropic", "personal", today=DAY)
                with self.assertRaises(UsageError):
                    policy.revoke(identity.clone_id)
                self.assertEqual(self.policy_file.read_text(encoding="utf-8"), text)

    def test_write_is_atomic_and_leaves_no_temporary_file(self):
        first, second = self.fake_identity("a"), self.fake_identity("b")
        policy.authorize(first, "openai", "personal", today=DAY)
        before = self.policy_file.read_bytes()
        with mock.patch("dream.policy.os.replace", side_effect=OSError("no")):
            with self.assertRaises(Exception) as caught:
                policy.authorize(second, "openai", "personal", today=DAY)
        self.assertNotIsInstance(caught.exception, OSError)
        self.assertEqual(self.policy_file.read_bytes(), before)
        self.assertEqual([item.name for item in self.config_dir.iterdir()], [policy.POLICY_FILE_NAME])
        with mock.patch("dream.policy.os.replace", wraps=os.replace) as replace:
            policy.authorize(second, "openai", "personal", today=DAY)
        self.assertEqual(replace.call_count, 1)
        source, target = replace.call_args.args
        self.assertEqual(Path(target), self.policy_file)
        self.assertEqual(Path(source).parent, self.config_dir)
        self.assertEqual(sorted(policy.load()), sorted([first.clone_id, second.clone_id]))
        self.assertEqual([item.name for item in self.config_dir.iterdir()], [policy.POLICY_FILE_NAME])

    @unittest.skipUnless(os.name == "posix", "file modes are POSIX only")
    def test_file_mode_is_private(self):
        identity = self.fake_identity()
        policy.authorize(identity, "openai", "personal", today=DAY)
        self.assertEqual(stat.S_IMODE(self.policy_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.config_dir.stat().st_mode), 0o700)
        policy.revoke(identity.clone_id)
        self.assertEqual(stat.S_IMODE(self.policy_file.stat().st_mode), 0o600)

    def test_root_with_special_characters_round_trips(self):
        root = 'C:\\work\\a "b"\tc\u00e9'
        identity = SimpleNamespace(clone_id="c" * 64, root=root)
        policy.authorize(identity, "openai", "public", today=DAY)
        self.assertEqual(policy.load()[identity.clone_id].root, root)

    def test_date_default_is_today(self):
        entry = policy.authorize(self.fake_identity(), "openai", "personal")
        self.assertEqual(entry.date, datetime.date.fromisoformat(entry.date).isoformat())
        self.assertLessEqual(abs((datetime.date.today() - datetime.date.fromisoformat(entry.date)).days), 1)

    def test_cross_repository_context_is_false(self):
        self.assertIs(policy.cross_repository_context(), False)
        self.assertIs(policy.CROSS_REPOSITORY_CONTEXT, False)


if __name__ == "__main__":
    unittest.main()
