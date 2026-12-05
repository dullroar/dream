"""End-to-end tests: no data crosses between repositories.

Run me when: I change the repository identity, the policy, an agent adapter,
the snapshot, the orchestrator or the immediate mode.

Each test makes a temporary home and two Git repositories that have the same
directory name in different parent directories and the same remote URL. The
stores of all three agents (Claude Code, Codex, GitHub Copilot) have sessions
and memories for both repositories. Each text has a marker that names its
repository. No test uses the network or a model: the provider is the fake
provider with the name of a real provider.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dream import cli, policy, pricing, repo_identity
from dream.adapters import claude_code, codex, copilot
from dream.adapters.base import SourceContext
from dream.commands import now as now_command
from dream.config import Budget, Config, Limits, Models, default_config
from dream.errors import EXIT_OK, NotAuthorizedError
from dream.providers.fake import FakeProvider
from dream.state import StateStore

PROVIDER = "openai"
SMALL = "synthetic-small"
LARGE = "synthetic-large"
EVIDENCE = re.compile(r"E-[0-9a-f]{16}")
REMOTE = "https://example.invalid/team/project.git"
NAME = "project"

# The marker of each repository. Each synthetic text has one marker.
ALPHA = "ALPHAMARK"
BRAVO = "BRAVOMARK"
CLONE = "CLONEMARK"
WORKTREE = "WORKTREEMARK"

COMMIT_OPTIONS = (
    "-c",
    "user.name=Synthetic Author",
    "-c",
    "user.email=author@example.invalid",
    "-c",
    "commit.gpgsign=false",
)

PRICE_TABLE = f"""\
version = 1
unit_tokens = 1000000

[{PROVIDER}."{SMALL}"]
currency = "USD"
date = "2026-01-01"
source = "https://example.invalid/prices"

[[{PROVIDER}."{SMALL}".tiers]]
standard_input = 1.0
standard_output = 2.0
batch_input = 0.5
batch_output = 1.0

[{PROVIDER}."{LARGE}"]
currency = "USD"
date = "2026-01-02"
source = "https://example.invalid/prices"

[[{PROVIDER}."{LARGE}".tiers]]
standard_input = 10.0
standard_output = 20.0
batch_input = 5.0
batch_output = 10.0
"""

needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


def make_config() -> Config:
    return Config(
        models=Models(provider=PROVIDER, extraction=SMALL, consolidation=LARGE),
        budget=Budget(max_cost_usd=100.0),
        limits=Limits(max_input_tokens=20000, max_output_tokens=500),
    )


def respond(request):
    """Give a valid output for each phase. The fake provider calls this function."""
    phase = request.request_id.split("-")[0]
    ids = sorted(set(EVIDENCE.findall(request.user)))
    if phase == "extract":
        observations = [
            {
                "operation": "remember",
                "statement": f"Fact of {item}.",
                "evidence_ids": [item],
                "confidence": 0.8,
                "uncertainty": "",
            }
            for item in ids
        ]
        return json.dumps({"observations": observations})
    if phase == "consolidate":
        action = {
            "operation": "remember",
            "kind": "add",
            "target": f"memory/new-{request.request_id[-8:]}.md",
            "new_target": "",
            "content": "---\ngist: new\n---\nA new fact.\n",
            "rationale": "The evidence shows it.",
            "evidence_ids": ids[:1],
            "risk": "low",
            "confidence": 0.8,
            "depends_on": [],
            "conflicts_needing_human": [],
        }
        return json.dumps({"actions": [action]})
    return json.dumps({"findings": []})


@needs_git
class IsolationTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self.tmp),
            "DREAM_CONFIG_DIR": str(self.tmp / "config"),
            "DREAM_STATE_DIR": str(self.tmp / "state"),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The patch restores these variables when the test stops.
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            os.environ.pop(name, None)
        self.home = self.tmp / "home"
        self.home.mkdir()
        # Two repositories with the same directory name and the same remote URL.
        self.alpha = self.make_repo(self.tmp / "first" / NAME, ALPHA)
        self.bravo = self.make_repo(self.tmp / "second" / NAME, BRAVO)
        table_path = self.tmp / "pricing.toml"
        table_path.write_text(PRICE_TABLE, encoding="utf-8")
        self.table = pricing.load_table(table_path)
        self.config = make_config()
        self.counter = 0
        self.codex_memory: list[str] = []
        for root, marker in ((self.alpha, ALPHA), (self.bravo, BRAVO)):
            self.add_agent_data(root, marker)

    # ----- helpers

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

    def make_repo(self, root: Path, marker: str) -> Path:
        root.mkdir(parents=True)
        self.git(root, "init", "-q")
        self.git(root, "remote", "add", "origin", REMOTE)
        self.write(root, "README.md", f"# Synthetic project {marker}-readme\n")
        self.write(root, "memory/fact.md", f"---\ngist: fact\n---\nThe fact {marker}-repo-memory.\n")
        self.git(root, "add", "-A")
        self.git(root, *COMMIT_OPTIONS, "commit", "-q", "-m", f"first commit {marker}-commit")
        return Path(os.path.realpath(root))

    @staticmethod
    def write(root: Path, name: str, text: str) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def session_id(self) -> str:
        self.counter += 1
        return f"66666666-6666-4666-8666-{self.counter:012d}"

    def add_agent_data(self, cwd: Path, marker: str) -> None:
        """Write a session for each agent, a Claude Code memory and a Codex memory block for `cwd`."""
        # Claude Code: a project directory with one session and one memory file.
        project = self.home / ".claude" / "projects" / claude_code.project_directory_name(cwd)
        (project / "memory").mkdir(parents=True, exist_ok=True)
        (project / "memory" / "note.md").write_text(f"The note {marker}-claude-memory.\n", encoding="utf-8")
        lines = [
            {
                "type": "user",
                "cwd": str(cwd),
                "timestamp": "2026-02-01T08:00:01.000Z",
                "message": {"role": "user", "content": f"Question {marker}-claude-session."},
            },
            {
                "type": "assistant",
                "cwd": str(cwd),
                "timestamp": "2026-02-01T08:00:02.000Z",
                "message": {"role": "assistant", "content": [{"type": "text", "text": f"Answer {marker}-claude-reply."}]},
            },
        ]
        text = "".join(json.dumps(line) + "\n" for line in lines)
        (project / f"{self.session_id()}.jsonl").write_bytes(text.encode("utf-8"))

        # Codex: one rollout file and one block in the global memory file.
        session = self.session_id()
        rollout = [
            {
                "timestamp": "2026-02-01T08:00:00.000Z",
                "type": "session_meta",
                "payload": {"id": session, "cwd": str(cwd), "cli_version": "0.169.0", "timestamp": "2026-02-01T08:00:00.000Z"},
            },
            {
                "timestamp": "2026-02-01T08:00:01.000Z",
                "type": "response_item",
                "payload": {"type": "message", "role": "user", "content": [{"type": "text", "text": f"Task {marker}-codex-session."}]},
            },
        ]
        folder = self.home / ".codex" / "sessions" / "2026" / "02" / "01"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"rollout-2026-02-01T08-00-{self.counter:02d}-{session}.jsonl"
        (folder / name).write_bytes("".join(json.dumps(line) + "\n" for line in rollout).encode("utf-8"))
        self.codex_memory.append(
            f"# Task Group: Work in {marker}\n\n"
            f"scope: Work in one directory.\n"
            f"applies_to: cwd={cwd}; reuse_rule=check first.\n\n"
            f"## Task 1: A task, success\n\n"
            f"- The habit {marker}-codex-memory.\n"
        )
        memory = self.home / ".codex" / "memories"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / "MEMORY.md").write_text("\n".join(self.codex_memory), encoding="utf-8")

        # GitHub Copilot: one session directory.
        session = self.session_id()
        folder = self.home / ".copilot" / "session-state" / session
        folder.mkdir(parents=True)
        workspace = f"id: {session}\ncwd: {cwd}\ngit_root: {cwd}\nbranch: main\nname: A synthetic session\n"
        (folder / "workspace.yaml").write_bytes(workspace.encode("utf-8"))
        events = [
            {"type": "user.message", "id": "x1", "parentId": None, "timestamp": "2026-02-01T08:00:01.000Z",
             "data": {"content": f"Request {marker}-copilot-session."}},
            {"type": "assistant.message", "id": "x2", "parentId": "x1", "timestamp": "2026-02-01T08:00:02.000Z",
             "data": {"content": f"Reply {marker}-copilot-reply.", "toolRequests": []}},
        ]
        (folder / "events.jsonl").write_bytes("".join(json.dumps(line) + "\n" for line in events).encode("utf-8"))

    def authorize(self, root: Path) -> repo_identity.RepoIdentity:
        identity = repo_identity.resolve(root)
        policy.authorize(identity, PROVIDER, "personal", (policy.SOURCE_TRANSCRIPTS,))
        return identity

    def now(self, root: Path, provider: FakeProvider):
        """Run the command `dream now` for `root`. Return the exit code and the JSON output."""
        args = cli.parse_args(["now", "--repo", str(root), "--json"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = now_command.execute(args, self.config, provider, home=self.home, table=self.table)
        return code, json.loads(out.getvalue())

    def recording_provider(self):
        sent: list[str] = []

        def answer(request):
            sent.append(request.system + "\n" + request.user)
            return respond(request)

        return FakeProvider(answer, name=PROVIDER), sent

    def agent_records(self, root: Path):
        """Return the records of the three agent adapters for the repository of `root`."""
        identity = repo_identity.resolve(root)
        context = SourceContext(repo=identity, config=default_config(), home=self.home, watermark=None)
        records = []
        for adapter in (claude_code.ADAPTER, codex.ADAPTER, copilot.ADAPTER):
            found, coverage, _ = adapter.collect(context)
            self.assertNotEqual(coverage.status, "failed", f"{adapter.name}: {coverage.reason}")
            records.extend(found)
        for record in records:
            self.assertEqual(record.clone_id, identity.clone_id)
        return identity, "\n".join(record.content for record in records)

    def assert_agent_markers(self, text: str, marker: str) -> None:
        for kind in ("claude-session", "claude-reply", "claude-memory", "codex-session", "codex-memory",
                     "copilot-session", "copilot-reply"):
            self.assertIn(f"{marker}-{kind}", text)

    # ----- required tests

    def test_two_repositories_with_same_name(self):
        first = repo_identity.resolve(self.alpha)
        second = repo_identity.resolve(self.bravo)

        # The names and the remote URLs are equal. The identities are not.
        self.assertEqual(first.root.name, second.root.name)
        self.assertEqual(dict(first.remotes), dict(second.remotes))
        self.assertNotEqual(first.clone_id, second.clone_id)
        self.assertNotEqual(first.worktree_id, second.worktree_id)

        for root, own, other in ((self.alpha, ALPHA, BRAVO), (self.bravo, BRAVO, ALPHA)):
            with self.subTest(repository=own):
                _, text = self.agent_records(root)
                self.assert_agent_markers(text, own)
                self.assertNotIn(other, text)

    def test_two_clones_of_one_remote(self):
        clone = self.tmp / "third" / NAME
        clone.parent.mkdir()
        self.git(self.tmp, "clone", "-q", str(self.alpha), str(clone))
        clone = Path(os.path.realpath(clone))
        self.add_agent_data(clone, CLONE)
        first = repo_identity.resolve(self.alpha)
        copy = repo_identity.resolve(clone)

        # The clone has the same history and the same name. It is a different clone.
        self.assertEqual(first.head, copy.head)
        self.assertEqual(first.root.name, copy.root.name)
        self.assertNotEqual(first.clone_id, copy.clone_id)

        _, text = self.agent_records(clone)
        self.assert_agent_markers(text, CLONE)
        self.assertNotIn(ALPHA, text)
        self.assertNotIn(BRAVO, text)

        _, text = self.agent_records(self.alpha)
        self.assert_agent_markers(text, ALPHA)
        self.assertNotIn(CLONE, text)
        self.assertNotIn(BRAVO, text)

    def test_worktree_shares_sessions_of_its_clone_only(self):
        worktree = self.tmp / "trees" / NAME
        worktree.parent.mkdir()
        self.git(self.alpha, "worktree", "add", "-q", "-b", "side", str(worktree))
        worktree = Path(os.path.realpath(worktree))
        self.add_agent_data(worktree, WORKTREE)
        main = repo_identity.resolve(self.alpha)
        tree = repo_identity.resolve(worktree)

        # A worktree is part of its clone: same clone, different work tree.
        self.assertEqual(main.clone_id, tree.clone_id)
        self.assertNotEqual(main.worktree_id, tree.worktree_id)

        # The sessions of the worktree belong to the clone, from each work tree of it.
        for root in (self.alpha, worktree):
            with self.subTest(root=root.parent.name):
                _, text = self.agent_records(root)
                self.assertIn(f"{WORKTREE}-claude-session", text)
                self.assertIn(f"{WORKTREE}-codex-session", text)
                self.assertIn(f"{WORKTREE}-copilot-session", text)
                self.assertIn(f"{ALPHA}-claude-session", text)
                self.assertIn(f"{ALPHA}-codex-session", text)
                self.assertIn(f"{ALPHA}-copilot-session", text)
                self.assertNotIn(BRAVO, text)

        # The repository with the same name gets no session of the worktree.
        _, text = self.agent_records(self.bravo)
        self.assert_agent_markers(text, BRAVO)
        self.assertNotIn(WORKTREE, text)
        self.assertNotIn(ALPHA, text)

    def test_authorized_repository_does_not_authorize_other(self):
        first = self.authorize(self.alpha)
        second = repo_identity.resolve(self.bravo)
        clone = self.tmp / "third" / NAME
        clone.parent.mkdir()
        self.git(self.tmp, "clone", "-q", str(self.alpha), str(clone))
        copy = repo_identity.resolve(clone)

        self.assertEqual(policy.check(first, PROVIDER, (policy.SOURCE_TRANSCRIPTS,)).clone_id, first.clone_id)
        for other in (second, copy):
            with self.assertRaises(NotAuthorizedError):
                policy.check(other, PROVIDER)

        # The command makes no request for a repository that is not authorized.
        for root in (self.bravo, clone):
            with self.subTest(root=root.parent.name):
                provider, sent = self.recording_provider()
                with self.assertRaises(NotAuthorizedError):
                    self.now(root, provider)
                self.assertEqual(sum(provider.calls.values()), 0)
                self.assertEqual(sent, [])
        store = StateStore()
        self.addCleanup(store.close)
        self.assertEqual(store.list_runs(), [])

    def test_no_record_of_other_repository_in_requests(self):
        self.authorize(self.alpha)
        self.authorize(self.bravo)
        provider, sent = self.recording_provider()

        code, data = self.now(self.alpha, provider)

        self.assertEqual(code, EXIT_OK)
        self.assertGreater(provider.calls["send"], 0)
        self.assertEqual(len(sent), provider.calls["send"])
        text = "\n".join(sent)
        # The requests have the data of the repository and of all three agents.
        self.assert_agent_markers(text, ALPHA)
        self.assertIn(f"{ALPHA}-repo-memory", text)
        # No request has a text of the other repository.
        self.assertNotIn(BRAVO, text)
        self.assertNotIn(str(self.bravo), text)

        # The run of the other repository sends only its own data.
        provider, sent = self.recording_provider()
        code, other = self.now(self.bravo, provider)
        self.assertEqual(code, EXIT_OK)
        self.assertNotEqual(other["run"]["run_id"], data["run"]["run_id"])
        text = "\n".join(sent)
        self.assert_agent_markers(text, BRAVO)
        self.assertNotIn(ALPHA, text)
        self.assertNotIn(str(self.alpha), text)


if __name__ == "__main__":
    unittest.main()
