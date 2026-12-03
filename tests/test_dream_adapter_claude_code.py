"""Tests for the Claude Code adapter.

Run me when: I change src/dream/adapters/claude_code.py.
"""
import dataclasses
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import adapters, repo_identity
from dream.adapters import claude_code
from dream.adapters.base import SourceContext
from dream.config import Config

FIXTURES = Path(__file__).parent / "fixtures" / "claude_code"
DEMO_PLACEHOLDER = "/work/demo"
OTHER_PLACEHOLDER = "/work/other"
MAIN_SESSION = "11111111-1111-4111-8111-111111111111"
COMMIT_OPTIONS = (
    "-c",
    "user.name=Synthetic Author",
    "-c",
    "user.email=author@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


class ClaudeCodeAdapterTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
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
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.projects = self.home / ".claude" / "projects"
        self.repo = self.make_repo("demo")
        self.other = self.make_repo("demo-2")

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

    def make_repo(self, *parts):
        path = self.tmp.joinpath(*parts)
        path.mkdir(parents=True)
        self.git(path, "init", "-q")
        return path

    def fixture_text(self, name, demo=None, other=None):
        """Return a fixture with the temporary paths in the place of the placeholders."""
        text = (FIXTURES / "sessions" / name).read_text(encoding="utf-8")
        demo_text = json.dumps(str(self.repo if demo is None else demo))[1:-1]
        other_text = json.dumps(str(self.other if other is None else other))[1:-1]
        return text.replace(DEMO_PLACEHOLDER, demo_text).replace(OTHER_PLACEHOLDER, other_text)

    def install_session(self, project, name, session_id=MAIN_SESSION, demo=None, other=None):
        directory = self.projects / project
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{session_id}.jsonl"
        path.write_text(self.fixture_text(name, demo, other), encoding="utf-8", newline="\n")
        return path

    def install_memory(self, project, extra=None):
        directory = self.projects / project / "memory"
        directory.mkdir(parents=True, exist_ok=True)
        for source in sorted((FIXTURES / "memory").iterdir()):
            text = source.read_text(encoding="utf-8")
            (directory / source.name).write_text(text, encoding="utf-8", newline="\n")
        for name, text in (extra or {}).items():
            (directory / name).write_text(text, encoding="utf-8", newline="\n")
        return directory

    def collect(self, watermark=None, config=None, repo=None):
        context = SourceContext(
            repo=repo_identity.resolve(self.repo if repo is None else repo),
            config=Config() if config is None else config,
            home=self.home,
            watermark=watermark,
        )
        return claude_code.ADAPTER.collect(context)

    @staticmethod
    def sessions(records):
        return [record for record in records if record.trust == "transcript"]

    @staticmethod
    def memories(records):
        return [record for record in records if record.trust == "agent_memory"]

    def test_exact_repository_match(self):
        self.install_memory("project-a")
        self.install_session("project-a", "main.jsonl")
        records, coverage, watermark = self.collect()

        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual(coverage.source, "claude_code")
        self.assertEqual(coverage.format_version, claude_code.FORMAT_VERSION)
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (3, 3, 0))

        memories = self.memories(records)
        self.assertEqual(
            [record.locator for record in memories],
            ["agent-memory/MEMORY.md", "agent-memory/feedback_tests.md"],
        )
        self.assertIn("make test", memories[1].content)

        sessions = self.sessions(records)
        self.assertEqual([record.locator for record in sessions], [MAIN_SESSION, MAIN_SESSION])
        self.assertEqual([record.start for record in sessions], [1, 2])
        self.assertEqual(sessions[0].content, "user: Why does the build fail?")
        self.assertEqual(sessions[0].timestamp, "2026-01-05T10:00:00.000Z")
        self.assertIn("The build needs the file config/build.toml.", sessions[1].content)
        self.assertIn("[tool: Read]", sessions[1].content)
        # The adapter keeps no tool input and no tool output.
        text = "\n".join(record.content for record in records)
        self.assertNotIn("file_path", text)
        self.assertNotIn("must not keep", text)

        identity = repo_identity.resolve(self.repo)
        for record in records:
            self.assertEqual(record.source, "claude_code")
            self.assertEqual(record.clone_id, identity.clone_id)
        self.assertIn(MAIN_SESSION, claude_code.parse_watermark(watermark))

    def test_worktree_and_subdirectory_match(self):
        self.git(self.repo, *COMMIT_OPTIONS, "commit", "-q", "--allow-empty", "-m", "first")
        tree = self.tmp / "tree"
        self.git(self.repo, "worktree", "add", "-q", "-b", "side", str(tree))
        below = self.repo / "src" / "pkg"
        below.mkdir(parents=True)
        self.install_session("project-tree", "main.jsonl", "aaaaaaaa-0000-4000-8000-000000000001", demo=tree)
        self.install_session("project-below", "main.jsonl", "aaaaaaaa-0000-4000-8000-000000000002", demo=below)
        # A repository below the work tree is a different repository.
        nested = self.make_repo("demo", "nested")
        self.install_session("project-nested", "main.jsonl", "aaaaaaaa-0000-4000-8000-000000000003", demo=nested)

        records, coverage, _ = self.collect()
        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual(
            sorted({record.locator for record in records}),
            ["aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000002"],
        )

        # The same sessions belong to the clone when the dream runs in the other work tree.
        records, _, _ = self.collect(repo=tree)
        self.assertEqual(len({record.locator for record in records}), 2)

    def test_similar_name_excluded(self):
        same_name = self.make_repo("elsewhere", "demo")
        self.install_memory("project-a")
        self.install_session("project-a", "main.jsonl")
        # A repository with a similar name, with its own memory.
        self.install_session("project-b", "other.jsonl", "44444444-4444-4444-8444-444444444444")
        self.install_memory("project-b", {"note.md": "A memory of the similar repository.\n"})
        # A repository with the same name in a different directory.
        self.install_session("project-c", "other.jsonl", "44444444-4444-4444-8444-444444444445", other=same_name)
        self.install_memory("project-c", {"note.md": "A memory of the repository with the same name.\n"})
        # A project directory that has the name of the repository and no session.
        self.install_memory("demo", {"note.md": "A memory in a directory with the repository name.\n"})

        records, coverage, watermark = self.collect()
        self.assertEqual(coverage.status, "complete", coverage.reason)
        self.assertEqual({record.locator for record in self.sessions(records)}, {MAIN_SESSION})
        self.assertEqual(len(self.memories(records)), 2)
        text = "\n".join(record.content for record in records)
        self.assertNotIn("other project", text)
        self.assertNotIn("A memory", text)
        self.assertEqual(list(claude_code.parse_watermark(watermark)), [MAIN_SESSION])
        self.assertNotIn("44444444", watermark)

    def test_colliding_directory_name_excludes_memory(self):
        # Two locations use one project directory. The sessions map by path. The memory is ambiguous.
        self.install_memory("project-a")
        self.install_session("project-a", "main.jsonl")
        self.install_session("project-a", "other.jsonl", "44444444-4444-4444-8444-444444444444")
        records, coverage, _ = self.collect()
        self.assertEqual(self.memories(records), [])
        self.assertEqual({record.locator for record in records}, {MAIN_SESSION})
        self.assertEqual(coverage.excluded, 2)
        self.assertIn("memory directory", coverage.reason)

    @unittest.skipUnless(os.sep == "/", "the directory name rule is verified for POSIX paths only")
    def test_memory_matched_by_name_is_reported_as_not_exact(self):
        self.install_memory(claude_code.project_directory_name(self.repo))
        records, coverage, _ = self.collect()
        self.assertEqual(len(self.memories(records)), 2)
        self.assertIn("not exact", coverage.reason)

    def test_ambiguous_session_excluded(self):
        self.install_session("project-a", "main.jsonl")
        self.install_session("project-a", "ambiguous.jsonl", "55555555-5555-4555-8555-555555555555")
        self.install_session("project-a", "no_path.jsonl", "66666666-6666-4666-8666-666666666666")
        records, coverage, watermark = self.collect()

        self.assertEqual({record.locator for record in records}, {MAIN_SESSION})
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (3, 1, 2))
        self.assertEqual(coverage.status, "complete", coverage.reason)
        text = "\n".join(record.content for record in records)
        self.assertNotIn("Compare the two projects", text)
        self.assertNotIn("no directory", text)
        self.assertEqual(list(claude_code.parse_watermark(watermark)), [MAIN_SESSION])

    def test_malformed_record_gives_partial(self):
        session_id = "77777777-7777-4777-8777-777777777777"
        self.install_session("project-a", "malformed.jsonl", session_id)
        records, coverage, watermark = self.collect()

        self.assertEqual(coverage.status, "partial")
        self.assertIn("malformed", coverage.reason)
        self.assertEqual(
            [record.content for record in records],
            ["user: Which command runs the linter?", "assistant: The command make lint runs the linter."],
        )
        self.assertEqual([record.start for record in records], [1, 3])
        self.assertIn(session_id, claude_code.parse_watermark(watermark))

    def test_missing_store_is_unavailable(self):
        records, coverage, watermark = self.collect(watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertEqual(coverage.reason, claude_code.REASON_NO_STORE)
        self.assertEqual(watermark, "earlier")

    def test_unknown_format_is_failed_not_guessed(self):
        self.install_memory("project-a")
        self.install_session("project-a", "main.jsonl")
        self.install_session("project-a", "unknown_format.jsonl", "88888888-8888-4888-8888-888888888888")
        records, coverage, watermark = self.collect(watermark="earlier")

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertIn("unknown session format", coverage.reason)
        self.assertEqual(coverage.format_version, claude_code.FORMAT_UNKNOWN)
        self.assertEqual(watermark, "earlier")

    def test_unknown_block_shape_is_failed(self):
        path = self.install_session("project-a", "main.jsonl")
        line = {
            "type": "assistant",
            "cwd": str(self.repo),
            "message": {"role": "assistant", "content": [{"type": "text", "value": "moved field"}]},
        }
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line) + "\n")
        records, coverage, _ = self.collect()
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")

    def test_watermark_skips_processed_sessions(self):
        self.install_memory("project-a")
        path = self.install_session("project-a", "main.jsonl")
        first_records, _, first = self.collect()
        self.assertEqual(len(self.sessions(first_records)), 2)
        size, mtime, digest = claude_code.parse_watermark(first)[MAIN_SESSION]
        self.assertEqual(size, path.stat().st_size)
        self.assertEqual(mtime, path.stat().st_mtime_ns)
        self.assertEqual(len(digest), 64)

        records, coverage, second = self.collect(watermark=first)
        self.assertEqual(self.sessions(records), [])
        self.assertEqual(len(self.memories(records)), 2)
        self.assertEqual(second, first)
        self.assertEqual(coverage.status, "complete", coverage.reason)

        # A new session is returned. The session that did not change is not.
        new_id = "99999999-9999-4999-8999-999999999999"
        self.install_session("project-a", "malformed.jsonl", new_id)
        records, _, third = self.collect(watermark=second)
        self.assertEqual({record.locator for record in self.sessions(records)}, {new_id})
        self.assertNotEqual(third, second)

        # A session that changed is returned again.
        line = {
            "type": "user",
            "cwd": str(self.repo),
            "timestamp": "2026-01-05T11:00:00.000Z",
            "message": {"role": "user", "content": "One more question."},
        }
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line) + "\n")
        records, _, fourth = self.collect(watermark=third)
        sessions = self.sessions(records)
        self.assertEqual({record.locator for record in sessions}, {MAIN_SESSION})
        self.assertIn("user: One more question.", [record.content for record in sessions])
        self.assertNotEqual(fourth, third)

    def test_disabled_by_configuration(self):
        self.install_session("project-a", "main.jsonl")
        config = Config()
        config = dataclasses.replace(config, sources=dataclasses.replace(config.sources, claude_code=False))
        records, coverage, watermark = self.collect(watermark="earlier", config=config)
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "disabled")
        self.assertEqual(watermark, "earlier")

    def test_session_history_off_keeps_memory_only(self):
        self.install_memory("project-a")
        self.install_session("project-a", "main.jsonl")
        config = Config()
        config = dataclasses.replace(
            config, repository=dataclasses.replace(config.repository, include_session_history=False)
        )
        records, coverage, watermark = self.collect(watermark="earlier", config=config)
        self.assertEqual(self.sessions(records), [])
        self.assertEqual(len(self.memories(records)), 2)
        self.assertEqual(coverage.found, 2)
        self.assertIn("session history", coverage.reason)
        self.assertEqual(watermark, "earlier")

    def test_secret_is_redacted(self):
        secret = "sk-ant-" + "A1b2C3d4" * 4
        path = self.install_session("project-a", "main.jsonl")
        line = {
            "type": "user",
            "cwd": str(self.repo),
            "message": {"role": "user", "content": f"The key is {secret} for the test."},
        }
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line) + "\n")
        self.install_memory("project-a", {"key.md": f"Use {secret} here.\n"})
        records, _, _ = self.collect()
        text = "\n".join(record.content for record in records)
        self.assertNotIn(secret, text)
        self.assertEqual(text.count("[REDACTED:api-key]"), 2)

    def test_adapter_does_not_change_the_store(self):
        self.install_memory("project-a")
        self.install_session("project-a", "malformed.jsonl")

        def state():
            return {
                str(path): (path.stat().st_size, path.stat().st_mtime_ns)
                for path in sorted(self.home.rglob("*"))
            }

        before = state()
        self.collect()
        self.assertEqual(state(), before)

    def test_loader_finds_the_adapter(self):
        found, _ = adapters.load_adapters()
        self.assertIs(found["claude_code"], claude_code.ADAPTER)
        self.assertEqual(claude_code.ADAPTER.name, "claude_code")


if __name__ == "__main__":
    unittest.main()
