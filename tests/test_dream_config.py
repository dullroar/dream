"""Tests for the configuration and the narrow-only repository override.

Run me when: I change src/dream/config.py.
"""
import dataclasses
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import config
from dream.errors import EXIT_USAGE, UsageError

USER_TOML = """
[models]
provider = "openai"
extraction = "example-small-model"
consolidation = "example-large-model"

[sources]
codex = false

[budget]
max_cost_usd = 1.5

[limits]
max_input_tokens = 5000
max_retries = 1

[retention]
artifact_days = 10

[escalation]
on_conflict = false
high_risk_actions = ["forget"]
"""


def toml_text(tables):
    """Write TOML text from a dictionary of tables. The secret guard then sees no long literal line."""
    lines = []
    for section, table in tables.items():
        lines.append(f"[{section}]")
        for key, value in table.items():
            if isinstance(value, bool):
                text = "true" if value else "false"
            elif isinstance(value, str):
                text = '"' + value + '"'
            elif isinstance(value, list):
                text = "[" + ", ".join('"' + item + '"' for item in value) + "]"
            else:
                text = repr(value)
            lines.append(f"{key} = {text}")
    return "\n".join(lines) + "\n"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.config_dir = self.tmp / "config"
        self.config_dir.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        patch = mock.patch.dict(os.environ, {"DREAM_CONFIG_DIR": str(self.config_dir)})
        patch.start()
        self.addCleanup(patch.stop)

    def write_user(self, text):
        (self.config_dir / config.CONFIG_FILE_NAME).write_text(text, encoding="utf-8")

    def write_repo(self, text):
        path = self.repo / config.REPO_CONFIG_FILE_NAME
        path.write_text(text, encoding="utf-8")
        return path

    def load_user(self, text=USER_TOML):
        self.write_user(text)
        return config.load_config()

    def assert_usage_error(self, text, key):
        self.write_user(text)
        with self.assertRaises(UsageError) as caught:
            config.load_config()
        self.assertIn(key, str(caught.exception))
        self.assertEqual(caught.exception.exit_code, EXIT_USAGE)

    def test_defaults(self):
        loaded = config.load_config()
        self.assertEqual(loaded, config.default_config())
        self.assertEqual(loaded.models, config.Models(provider="", extraction="", consolidation=""))
        self.assertTrue(all(dataclasses.asdict(loaded.sources).values()))
        self.assertEqual(loaded.repository.memory_directory, "memory")
        self.assertTrue(loaded.repository.incremental)
        self.assertTrue(loaded.safety.filter_secrets)
        self.assertTrue(loaded.safety.require_review)
        self.assertFalse(loaded.safety.auto_commit)
        self.assertFalse(loaded.safety.auto_push)
        self.assertFalse(loaded.safety.cross_repository_context)
        self.assertEqual(loaded.budget.max_cost_usd, 2.0)
        self.assertTrue(loaded.budget.skip_unchanged)
        self.assertFalse(loaded.budget.allow_synchronous_fallback)
        self.assertGreater(loaded.limits.max_input_tokens, 0)
        self.assertGreater(loaded.limits.max_output_tokens, 0)
        self.assertGreater(loaded.limits.max_batch_requests, 0)
        self.assertGreaterEqual(loaded.limits.max_retries, 0)
        self.assertGreater(loaded.retention.artifact_days, 0)
        self.assertTrue(loaded.escalation.on_conflict)
        self.assertTrue(loaded.escalation.on_missing_evidence)
        self.assertGreater(loaded.escalation.max_candidates_per_request, 0)
        self.assertIsInstance(loaded.escalation.high_risk_actions, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            loaded.budget.max_cost_usd = 99.0

    def test_document_permissions_belong_to_the_user_and_are_exact(self):
        user = self.load_user('[apply]\nallowed_paths = ["AGENTS.md", "docs/guide.md"]\n')
        self.assertEqual(user.apply.allowed_paths, ("AGENTS.md", "docs/guide.md"))
        repo = self.write_repo('[apply]\nallowed_paths = ["README.md"]\n')
        merged, warnings = config.merge_repo_config(user, repo)
        self.assertEqual(user, merged)
        self.assertIn("apply.allowed_paths", warnings[0])
        for path in ("**", "docs/**", "docs/[ab].md", "docs/../a.md", "docs/build.py",
                     "docs/requirements.md", "plans/topic/goal.md", "src/tool.py", "docs/SKILL.md"):
            with self.subTest(path=path):
                self.assert_usage_error(f'[apply]\nallowed_paths = ["{path}"]\n', "apply.allowed_paths")

    def test_private_document_list_is_scoped_to_one_clone(self):
        user = self.load_user('[apply]\nallowed_paths = ["README.md"]\n')
        clone_id = "a" * 64
        path = config.apply_file(clone_id)
        path.parent.mkdir()
        path.write_text('allowed_paths = ["HANDOFF.md", "docs/guide.md"]\n', encoding="utf-8")
        selected = config.for_clone(user, clone_id)
        self.assertEqual(selected.apply.allowed_paths, ("HANDOFF.md", "docs/guide.md"))
        self.assertEqual(config.for_clone(user, "b" * 64).apply.allowed_paths, ("README.md",))
        path.write_text("allowed_paths = []\n", encoding="utf-8")
        self.assertEqual(config.for_clone(user, clone_id).apply.allowed_paths, ())
        for bad in ('allowed_paths = ["ROUTING.md"]', 'allowed_paths = ["docs/**"]',
                    'allowed_paths = []\n[models]\nprovider = "openai"', ""):
            path.write_text(bad, encoding="utf-8")
            with self.assertRaises(UsageError):
                config.for_clone(user, clone_id)
        with self.assertRaises(UsageError):
            config.for_clone(user, "../config")

    def test_user_file_values(self):
        loaded = self.load_user()
        self.assertEqual(loaded.models.provider, "openai")
        self.assertEqual(loaded.models.extraction, "example-small-model")
        self.assertFalse(loaded.sources.codex)
        self.assertTrue(loaded.sources.git)
        self.assertEqual(loaded.budget.max_cost_usd, 1.5)
        self.assertEqual(loaded.limits.max_input_tokens, 5000)
        self.assertEqual(loaded.limits.max_output_tokens, config.default_config().limits.max_output_tokens)
        self.assertEqual(loaded.retention.artifact_days, 10)
        self.assertEqual(loaded.escalation.high_risk_actions, ("forget",))

    def test_integer_budget_is_a_float(self):
        loaded = self.load_user("[budget]\nmax_cost_usd = 3\n")
        self.assertEqual(loaded.budget.max_cost_usd, 3.0)
        self.assertIsInstance(loaded.budget.max_cost_usd, float)

    def test_unknown_key_rejected(self):
        self.assert_usage_error("[budget]\nmax_cost = 1.0\n", "budget.max_cost")
        self.assert_usage_error("[unknown_section]\nvalue = 1\n", "unknown_section")
        self.assert_usage_error("top_level = 1\n", "top_level")
        path = self.write_repo("[sources]\nother_agent = false\n")
        with self.assertRaises(UsageError) as caught:
            config.merge_repo_config(config.default_config(), path)
        self.assertIn("sources.other_agent", str(caught.exception))

    def test_wrong_type_rejected(self):
        self.assert_usage_error('[sources]\ngit = "yes"\n', "sources.git")
        self.assert_usage_error("[sources]\ngit = 1\n", "sources.git")
        self.assert_usage_error("[limits]\nmax_retries = true\n", "limits.max_retries")
        self.assert_usage_error("[limits]\nmax_retries = 1.5\n", "limits.max_retries")
        self.assert_usage_error('[budget]\nmax_cost_usd = "2"\n', "budget.max_cost_usd")
        self.assert_usage_error("[models]\nextraction = 5\n", "models.extraction")
        self.assert_usage_error('[escalation]\nhigh_risk_actions = "forget"\n', "escalation.high_risk_actions")
        self.assert_usage_error("[escalation]\nhigh_risk_actions = [1]\n", "escalation.high_risk_actions")
        self.assert_usage_error("sources = 1\n", "sources")

    def test_bad_value_rejected(self):
        self.assert_usage_error("[budget]\nmax_cost_usd = -1.0\n", "budget.max_cost_usd")
        self.assert_usage_error("[budget]\nmax_cost_usd = inf\n", "budget.max_cost_usd")
        self.assert_usage_error("[budget]\nmax_cost_usd = nan\n", "budget.max_cost_usd")
        self.assert_usage_error("[limits]\nmax_input_tokens = 0\n", "limits.max_input_tokens")
        self.assert_usage_error("[limits]\nmax_retries = -1\n", "limits.max_retries")
        self.assert_usage_error('[models]\nprovider = "other"\n', "models.provider")
        self.assert_usage_error('[repository]\nmemory_directory = "../outside"\n', "repository.memory_directory")
        self.assert_usage_error('[repository]\nmemory_directory = "/abs"\n', "repository.memory_directory")
        self.assert_usage_error('[repository]\nmemory_directory = "C:/abs"\n', "repository.memory_directory")
        self.assert_usage_error('[repository]\nmemory_directory = ""\n', "repository.memory_directory")

    def test_zero_retries_is_valid(self):
        loaded = self.load_user("[limits]\nmax_retries = 0\n")
        self.assertEqual(loaded.limits.max_retries, 0)

    def test_invalid_toml_rejected(self):
        self.assert_usage_error("[budget\n", config.CONFIG_FILE_NAME)

    def test_synchronous_fallback_rejected_in_all_files(self):
        text = "[budget]\nallow_synchronous_fallback = true\n"
        self.assert_usage_error(text, "budget.allow_synchronous_fallback")
        path = self.write_repo(text)
        with self.assertRaises(UsageError) as caught:
            config.merge_repo_config(config.default_config(), path)
        self.assertIn("budget.allow_synchronous_fallback", str(caught.exception))
        loaded = self.load_user("[budget]\nallow_synchronous_fallback = false\n")
        self.assertFalse(loaded.budget.allow_synchronous_fallback)

    def test_model_must_be_configured(self):
        with self.assertRaises(UsageError) as caught:
            config.require_models(config.load_config())
        self.assertIn("models.provider", str(caught.exception))
        partial = self.load_user('[models]\nprovider = "anthropic"\nextraction = "example-small-model"\n')
        with self.assertRaises(UsageError) as caught:
            config.require_models(partial)
        self.assertIn("models.consolidation", str(caught.exception))
        blank = self.load_user('[models]\nprovider = "openai"\nextraction = " "\nconsolidation = "example"\n')
        with self.assertRaises(UsageError) as caught:
            config.require_models(blank)
        self.assertIn("models.extraction", str(caught.exception))
        self.assertIsNone(config.require_models(self.load_user()))

    def test_repo_config_missing(self):
        user = self.load_user()
        merged, warnings = config.merge_repo_config(user, self.repo / config.REPO_CONFIG_FILE_NAME)
        self.assertEqual(merged, user)
        self.assertEqual(warnings, [])

    def test_repo_config_can_narrow(self):
        user = self.load_user()
        path = self.write_repo(
            toml_text(
                {
                    "sources": {"claude_code": False},
                    "repository": {"include_session_history": False},
                    "budget": {"max_cost_usd": 0.5},
                    "limits": {"max_input_tokens": 4000, "max_retries": 0},
                    "retention": {"artifact_days": 3},
                    "escalation": {
                        "on_conflict": True,
                        "max_candidates_per_request": 5,
                        "high_risk_actions": ["forget", "demote"],
                    },
                }
            )
        )
        merged, warnings = config.merge_repo_config(user, path)
        self.assertEqual(warnings, [])
        self.assertFalse(merged.sources.claude_code)
        self.assertFalse(merged.sources.codex)
        self.assertTrue(merged.sources.git)
        self.assertFalse(merged.repository.include_session_history)
        self.assertEqual(merged.budget.max_cost_usd, 0.5)
        self.assertEqual(merged.limits.max_input_tokens, 4000)
        self.assertEqual(merged.limits.max_retries, 0)
        self.assertEqual(merged.retention.artifact_days, 3)
        self.assertTrue(merged.escalation.on_conflict)
        self.assertEqual(merged.escalation.max_candidates_per_request, 5)
        self.assertEqual(merged.escalation.high_risk_actions, ("forget", "demote"))
        self.assertEqual(merged.models, user.models)

    def test_repo_config_cannot_widen(self):
        self.write_user(
            USER_TOML + "[safety]\nfilter_secrets = true\n[repository]\ninclude_session_history = false\n"
        )
        user = config.load_config()
        path = self.write_repo(
            toml_text(
                {
                    "models": {"provider": "anthropic", "extraction": "other-model", "consolidation": "other-model"},
                    "sources": {"codex": True, "claude_code": False},
                    "repository": {
                        "memory_directory": "docs",
                        "include_session_history": True,
                        "incremental": False,
                    },
                    "safety": {
                        "filter_secrets": False,
                        "require_review": False,
                        "auto_commit": True,
                        "auto_push": True,
                        "cross_repository_context": True,
                    },
                    "budget": {
                        "max_cost_usd": 100.0,
                        "skip_unchanged": False,
                        "allow_synchronous_fallback": False,
                    },
                    "limits": {
                        "max_input_tokens": 999999,
                        "max_output_tokens": 999999,
                        "max_batch_requests": 999999,
                        "max_retries": 9,
                    },
                    "retention": {"artifact_days": 365},
                    "escalation": {
                        "on_conflict": True,
                        "on_missing_evidence": False,
                        "max_candidates_per_request": 500,
                        "high_risk_actions": [],
                    },
                }
            )
        )
        merged, warnings = config.merge_repo_config(user, path)
        # The two values that narrow are accepted. All other values stay.
        expected = dataclasses.replace(
            user,
            sources=dataclasses.replace(user.sources, claude_code=False),
            escalation=dataclasses.replace(user.escalation, on_conflict=True),
        )
        self.assertEqual(merged, expected)
        self.assertEqual(merged.models.provider, "openai")
        self.assertFalse(merged.sources.codex)
        self.assertEqual(merged.budget.max_cost_usd, 1.5)
        refused = [
            "models.provider",
            "models.extraction",
            "models.consolidation",
            "sources.codex",
            "repository.memory_directory",
            "repository.include_session_history",
            "repository.incremental",
            "safety.filter_secrets",
            "safety.require_review",
            "safety.auto_commit",
            "safety.auto_push",
            "safety.cross_repository_context",
            "budget.max_cost_usd",
            "budget.skip_unchanged",
            "budget.allow_synchronous_fallback",
            "limits.max_input_tokens",
            "limits.max_output_tokens",
            "limits.max_batch_requests",
            "limits.max_retries",
            "retention.artifact_days",
            "escalation.on_missing_evidence",
            "escalation.max_candidates_per_request",
            "escalation.high_risk_actions",
        ]
        self.assertEqual(len(warnings), len(refused))
        for key in refused:
            self.assertEqual(len([w for w in warnings if f"'{key}'" in w]), 1, key)
        for key in ("sources.claude_code", "escalation.on_conflict"):
            self.assertFalse([w for w in warnings if f"'{key}'" in w], key)

    def test_repo_config_cannot_authorize(self):
        path = self.write_repo('[authorization]\nproviders = ["openai"]\n')
        with self.assertRaises(UsageError) as caught:
            config.merge_repo_config(config.default_config(), path)
        self.assertIn("authorization", str(caught.exception))

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symbolic links")
    def test_repo_config_symlink_not_read(self):
        target = self.tmp / "elsewhere.toml"
        target.write_text("[sources]\ngit = false\n", encoding="utf-8")
        link = self.repo / config.REPO_CONFIG_FILE_NAME
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a symbolic link")
        user = config.default_config()
        merged, warnings = config.merge_repo_config(user, link)
        self.assertEqual(merged, user)
        self.assertEqual(len(warnings), 1)


if __name__ == "__main__":
    unittest.main()
