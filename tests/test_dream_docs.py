"""Tests for the user documents in `docs/` and the sample configuration.

The tests do not read a file below `plans/`: that folder moves when the plan is archived.
"""
from __future__ import annotations

import dataclasses
import re
import tomllib
import unittest
from pathlib import Path

from dream import config

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SAMPLE = DOCS / "sample-config.toml"

USER_DOCUMENTS = (
    "install.md",
    "configuration.md",
    "sample-config.toml",
    "billing-and-retention.md",
    "review-and-rollback.md",
    "adapter-limits.md",
    "scheduler.md",
)

# For each document, the phrases that it must contain (case is ignored).
REQUIRED_TOPICS: dict[str, tuple[str, ...]] = {
    "install.md": (
        "scripts/install.sh",
        "scripts/uninstall.sh",
        "~/.claude/skills/",
        "~/.agents/skills/",
        "/dream",
        "$dream",
        "windows",
        "wsl",
        "separate homes",
        "separate session stores",
    ),
    "configuration.md": (
        "dream authorize",
        "--allow-transcripts",
        "--revoke",
        "can only narrow",
        ".dream.toml",
        "max_cost_usd",
        "allow_synchronous_fallback",
        "artifact_days",
        "high_risk_actions",
    ),
    "billing-and-retention.md": (
        "billed separately from an agent subscription",
        "batch price",
        "50 percent",
        "cost ceiling",
        "what the tool sends",
        "what the tool stores",
        "what the tool deletes",
        "does not delete data at the provider",
        "approval of your organization",
        "dream purge",
    ),
    "review-and-rollback.md": (
        "dream review",
        "--approve",
        "--reject",
        "dream apply",
        "stale",
        "roll back",
        "backup",
        "git checkout --",
    ),
    "adapter-limits.md": (
        "claude code 2.1.333",
        "codex cli 0.169.0",
        "copilot cli 1.0.107",
        "server-side memory not accessible",
        "never `complete`",
        "memories_v2",
        "cannot read",
    ),
    "scheduler.md": (
        "dream collect --all",
        "cron",
        "schtasks",
        "installer does not enable",
    ),
}

LINK = re.compile(r"\[[^\]]*\]\(\./([^)#]+)\)")


def read_doc(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


class DocsTests(unittest.TestCase):
    def test_sample_config_loads(self) -> None:
        loaded = config.load_config(SAMPLE)
        # The decisions of the owner.
        self.assertEqual(loaded.models.provider, "anthropic")
        self.assertEqual(loaded.models.extraction, "claude-haiku-5-5")
        self.assertEqual(loaded.models.consolidation, "claude-sonnet-5-5")
        self.assertEqual(loaded.budget.max_cost_usd, 2.0)
        self.assertEqual(loaded.retention.artifact_days, 30)
        self.assertFalse(loaded.budget.allow_synchronous_fallback)
        self.assertFalse(loaded.safety.auto_commit)
        self.assertFalse(loaded.safety.auto_push)
        self.assertFalse(loaded.safety.cross_repository_context)
        self.assertTrue(loaded.safety.require_review)
        config.require_models(loaded)

    def test_sample_config_is_complete(self) -> None:
        """The sample names each section and each key of the configuration."""
        with SAMPLE.open("rb") as handle:
            data = tomllib.load(handle)
        defaults = config.default_config()
        for section in dataclasses.fields(defaults):
            self.assertIn(section.name, data, f"section [{section.name}] is missing")
            for key in dataclasses.fields(getattr(defaults, section.name)):
                self.assertIn(key.name, data[section.name], f"key {section.name}.{key.name} is missing")

    def test_each_document_exists_and_is_indexed(self) -> None:
        index = read_doc("README.md")
        linked = set(LINK.findall(index))
        for name in USER_DOCUMENTS:
            with self.subTest(document=name):
                path = DOCS / name
                self.assertTrue(path.is_file(), f"docs/{name} is missing")
                self.assertGreater(len(path.read_text(encoding="utf-8").strip()), 200)
                self.assertIn(name, linked, f"docs/README.md has no link to {name}")

    def test_documents_name_the_required_topics(self) -> None:
        for name, phrases in REQUIRED_TOPICS.items():
            text = read_doc(name).lower()
            for phrase in phrases:
                with self.subTest(document=name, phrase=phrase):
                    self.assertIn(phrase.lower(), text)

    def test_readme_status_is_current(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("not implemented yet", readme)
        self.assertIn("docs/install.md", readme)

    def test_relative_links_resolve(self) -> None:
        for name in USER_DOCUMENTS + ("README.md",):
            if not name.endswith(".md"):
                continue
            for target in LINK.findall(read_doc(name)):
                with self.subTest(document=name, target=target):
                    self.assertTrue((DOCS / target).exists(), f"docs/{name} links to a missing file {target}")


if __name__ == "__main__":
    unittest.main()
