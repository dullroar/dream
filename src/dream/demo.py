"""The synthetic demonstration: the full immediate pipeline on synthetic data.

Run ``python3 -m dream.demo --out DIR``. The module does these steps:

1. It makes a temporary work directory with a Git repository, a home
   directory, a configuration directory and a state directory. All data is
   synthetic and comes from this module.
2. It writes the stores of the three agents (Claude Code, Codex, GitHub
   Copilot) into the temporary home directory, and the ``memory/`` folder
   and two commits into the repository.
3. It authorizes the temporary clone for the provider name ``openai``, with
   the session transcripts. The authorization is in the temporary
   configuration directory.
4. It runs ``orchestrator.start`` and ``sync_runner.run_now`` with a
   ``FakeProvider``. The function of the fake provider is ``DemoRules``: a
   small deterministic rule set. It makes the expected actions from the
   evidence in the requests.
5. It writes the report, the action manifest and the patch with
   ``review.review_run``. It copies them to ``DIR``.
6. It runs ``git apply --check`` with the patch in the temporary repository.

The demonstration proves the pipeline and the contracts. It does not prove
the quality of a real model.

The planted cases are in ``CASES``. Each case gives one action with a fixed
target and evidence from fixed sources.

Rules of this module:

- No network call. The provider is the fake provider. Nothing is sent.
- The module never reads or writes the real home directory, the real
  configuration or the real state. It sets ``DREAM_CONFIG_DIR`` and
  ``DREAM_STATE_DIR`` to the temporary directory, and restores them after
  the run.
- Git runs with a list of arguments, without a shell, and without the Git
  configuration of the user.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Sequence

from dream import engine, orchestrator, phases, policy, pricing, repo_identity, review, sync_runner
from dream.config import Budget, Config, Limits, Models
from dream.errors import DreamError
from dream.providers.base import ModelRequest
from dream.providers.fake import FakeProvider
from dream.state import StateStore

PROVIDER = "openai"
"""The provider name of the demonstration. The policy accepts only the names of real providers."""

SMALL_MODEL = "demo-small"
LARGE_MODEL = "demo-large"
# The prices are synthetic and no money is spent. The ceiling only lets the cost check pass.
MAX_COST_USD = 10.0
MAX_OUTPUT_TOKENS = 2000

SOURCE_CLAUDE = "claude_code"
SOURCE_CODEX = "codex"
SOURCE_COPILOT = "copilot"
SOURCE_MEMORY = "repository_memory"
SOURCE_GIT = "git_history"
AGENT_SOURCES = (SOURCE_CLAUDE, SOURCE_CODEX, SOURCE_COPILOT)

TRUST_AGENT_MEMORY = "agent_memory"
TRUST_TRANSCRIPT = "transcript"

# ----- the planted cases

CASE_SHARED_LESSON = "shared-lesson"
CASE_DELETED_FILE = "deleted-file"
CASE_CONTRADICTION = "contradiction"
CASE_TRANSCRIPT_LESSON = "transcript-lesson"
CASE_PROCEDURE = "repeated-procedure"
CASE_NESTED = "nested-memory"


@dataclass(frozen=True)
class Case:
    """One planted case: its name, the target of its action and the sources of its evidence."""

    name: str
    description: str
    kind: str
    target: str
    sources: frozenset[str]


CASES: tuple[Case, ...] = (
    Case(
        CASE_SHARED_LESSON,
        "The same lesson is in the Claude Code memory, the Codex memory and a Copilot session.",
        "add",
        "memory/format-check.md",
        frozenset(AGENT_SOURCES),
    ),
    Case(
        CASE_DELETED_FILE,
        "A file in memory/ names a script that a Git commit deleted.",
        "modify",
        "memory/build.md",
        frozenset({SOURCE_MEMORY, SOURCE_GIT}),
    ),
    Case(
        CASE_CONTRADICTION,
        "The Claude Code memory and a file in memory/ give different ports for the test server.",
        "modify",
        "memory/testing.md",
        frozenset({SOURCE_CLAUDE, SOURCE_MEMORY}),
    ),
    Case(
        CASE_TRANSCRIPT_LESSON,
        "A lesson is only in a Codex session transcript.",
        "add",
        "memory/release-tags.md",
        frozenset({SOURCE_CODEX}),
    ),
    Case(
        CASE_PROCEDURE,
        "A Claude Code session transcript repeats the same procedure three times.",
        "add",
        "memory/procedures/regenerate-fixtures.md",
        frozenset({SOURCE_CLAUDE}),
    ),
    Case(
        CASE_NESTED,
        "The nested file memory/area/topic.md has no gist front matter.",
        "modify",
        "memory/area/topic.md",
        frozenset({SOURCE_MEMORY}),
    ),
)

CASE_BY_NAME = {case.name: case for case in CASES}
MIN_REPEATS = 3

# ----- the synthetic data

COMMIT_OPTIONS = (
    "-c",
    "user.name=Synthetic Author",
    "-c",
    "user.email=author@example.invalid",
    "-c",
    "commit.gpgsign=false",
)

DELETED_SCRIPT = "tools/old_lint.sh"
FIXTURE_SCRIPT = "scripts/make_fixtures.py"

REPOSITORY_FILES: dict[str, str] = {
    "README.md": "# Demo project\n\nA synthetic project for the dream demonstration.\n",
    FIXTURE_SCRIPT: '"""Make the test fixtures of the synthetic project."""\nprint("fixtures made")\n',
    DELETED_SCRIPT: "#!/bin/sh\necho lint\n",
    "memory/build.md": (
        "---\n"
        'gist: "Read me when: you build the project or run the linter."\n'
        "---\n"
        "\n"
        "Build the project with `python3 -m build`.\n"
        f"Run the linter with `bash {DELETED_SCRIPT}` before a release.\n"
    ),
    "memory/testing.md": (
        "---\n"
        'gist: "Read me when: you start the local test server."\n'
        "---\n"
        "\n"
        "The local test server uses port 9090.\n"
    ),
    "memory/area/topic.md": "# Parser area\n\nThe parser reads one file at a time.\n",
}

CLAUDE_PROJECT = "demo-project"
CLAUDE_SESSION = "11111111-1111-4111-8111-111111111111"
CODEX_SESSION = "22222222-2222-4222-8222-222222222222"
COPILOT_SESSION = "33333333-3333-4333-8333-333333333333"

CLAUDE_MEMORY_FILES: dict[str, str] = {
    "feedback_format.md": (
        "---\n"
        "name: feedback-format\n"
        "description: Run the format check before each commit\n"
        "type: feedback\n"
        "---\n"
        "\n"
        "Run the format check before each commit. The owner asked for this after a review failed.\n"
    ),
    "project_test_server.md": (
        "---\n"
        "name: project-test-server\n"
        "description: Port of the local test server\n"
        "type: project\n"
        "---\n"
        "\n"
        "The local test server uses port 8080.\n"
    ),
}

PROCEDURE_TEXT = (
    f"To regenerate the fixtures, run `python3 {FIXTURE_SCRIPT}`. Then run `git add tests/fixtures`."
)
LESSON_TEXT = "Run the format check before each commit."
RELEASE_LESSON = "Tag each release with the date, for example v2026.01.15."

# ----- the rules of the fake provider

_BLOCK = re.compile(r"<<<EVIDENCE (E-[0-9a-f]{16})>>>\n([^\n]*)\n(.*?)<<<END EVIDENCE \1>>>", re.DOTALL)
_EVIDENCE_ID = re.compile(r"E-[0-9a-f]{16}")
_RANGE = re.compile(r":\d+-\d+$")
_TAG = re.compile(r"^\[demo:([a-z-]+)\]")
_PORT = re.compile(r"test server uses port (\d+)", re.IGNORECASE)
_REMEMBER = re.compile(r"Remember:\s*(.+)")
_ROLE = re.compile(r"^(user|assistant):\s*")
_LESSON = re.compile(r"format check", re.IGNORECASE)
_HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)

TAG_LESSON = "lesson"
TAG_DELETED = "deleted-path"
TAG_PORT = "port-claim"
TAG_REMEMBER = "remember"
TAG_PROCEDURE = "procedure"
TAG_NO_GIST = "no-gist"

_CASES_OF_TAG = {
    TAG_LESSON: CASE_SHARED_LESSON,
    TAG_DELETED: CASE_DELETED_FILE,
    TAG_PORT: CASE_CONTRADICTION,
    TAG_REMEMBER: CASE_TRANSCRIPT_LESSON,
    TAG_PROCEDURE: CASE_PROCEDURE,
    TAG_NO_GIST: CASE_NESTED,
}


@dataclass(frozen=True)
class Block:
    """One piece of evidence in a request."""

    evidence_id: str
    source: str
    trust: str
    locator: str
    content: str
    also: tuple[str, ...] = ()


def parse_blocks(text: str) -> list[Block]:
    """Return the evidence blocks of the user text of a request."""
    blocks = []
    for match in _BLOCK.finditer(text):
        fields = match.group(2).split(" | ")
        if len(fields) < 3:
            continue
        also: tuple[str, ...] = ()
        for item in fields[3:]:
            if item.startswith("also "):
                also = tuple(_EVIDENCE_ID.findall(item))
        locator = _RANGE.sub("", fields[2])
        blocks.append(Block(match.group(1), fields[0], fields[1], locator, match.group(3), also))
    return blocks


def _parse_candidates(text: str) -> list[dict[str, Any]]:
    """Return the candidate observations of a consolidate request."""
    candidates = []
    inside = False
    for line in text.split("\n"):
        if line.startswith("## "):
            inside = line == "## Candidate observations"
            continue
        if inside and line.startswith("{"):
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                candidates.append(value)
    return candidates


def _observation(tag: str, statement: str, ids: Sequence[str], operation: str = "remember") -> dict[str, Any]:
    return {
        "operation": operation,
        "statement": f"[demo:{tag}] {statement}",
        "evidence_ids": list(ids),
        "confidence": 0.9,
        "uncertainty": "",
    }


def _action(
    operation: str,
    kind: str,
    target: str,
    content: str,
    rationale: str,
    ids: Sequence[str],
    conflicts: Sequence[str] = (),
    risk: str = "low",
) -> dict[str, Any]:
    return {
        "operation": operation,
        "kind": kind,
        "target": target,
        "new_target": "",
        "content": content,
        "rationale": rationale,
        "evidence_ids": list(dict.fromkeys(ids)),
        "risk": risk,
        "confidence": 0.9 if not conflicts else 0.6,
        "depends_on": [],
        "conflicts_needing_human": list(conflicts),
    }


def _ids_of(block: Block) -> list[str]:
    return [block.evidence_id, *block.also]


@dataclass
class DemoRules:
    """The deterministic rule set that the fake provider calls for each request.

    The extract phase reads each evidence block with local rules. It keeps
    the facts that it sees (memory files, deleted paths, claims). The
    consolidate phase makes one action for each planted case. It makes the
    action in the first request that has a candidate of the case. The
    evidence of an action can come from more than one extract request: the
    validation accepts each evidence identifier of the run.

    The rules are fixed text patterns. They are not a model.
    """

    memory_files: dict[str, tuple[str, str]] = field(default_factory=dict)
    deleted: dict[str, str] = field(default_factory=dict)
    lessons: dict[str, list[str]] = field(default_factory=dict)
    ports: list[tuple[str, str, str, str]] = field(default_factory=list)
    remembered: list[tuple[str, str]] = field(default_factory=list)
    procedures: dict[str, list[str]] = field(default_factory=dict)
    agent_memory_texts: list[str] = field(default_factory=list)
    no_gist: dict[str, str] = field(default_factory=dict)
    emitted: set[str] = field(default_factory=set)
    requests: dict[str, int] = field(default_factory=dict)

    def __call__(self, request: ModelRequest) -> str:
        phase = request.request_id.split("-", 1)[0]
        self.requests[phase] = self.requests.get(phase, 0) + 1
        if phase == phases.EXTRACT:
            return json.dumps({"observations": self.extract(parse_blocks(request.user))})
        if phase == phases.CONSOLIDATE:
            return json.dumps({"actions": self.consolidate(_parse_candidates(request.user))})
        return json.dumps({"findings": []})

    # ----- extract

    def extract(self, blocks: Sequence[Block]) -> list[dict[str, Any]]:
        observations: list[dict[str, Any]] = []
        repeats: dict[str, list[str]] = {}
        for block in blocks:
            ids = _ids_of(block)
            if block.trust == TRUST_AGENT_MEMORY:
                self.agent_memory_texts.append(block.content)
            if block.source in AGENT_SOURCES and _LESSON.search(block.content):
                self.lessons.setdefault(block.source, []).extend(ids)
                observations.append(_observation(TAG_LESSON, LESSON_TEXT, ids, "promote"))
            if block.source == SOURCE_GIT:
                observations += self._git(block)
            if block.source == SOURCE_MEMORY:
                self.memory_files[block.locator] = (block.evidence_id, block.content)
                if not block.content.startswith("---\n") or "\ngist:" not in block.content:
                    self.no_gist[block.locator] = block.evidence_id
                    observations.append(
                        _observation(TAG_NO_GIST, f"The file {block.locator} has no gist.", ids, "optimize")
                    )
            port = _PORT.search(block.content)
            if port and (block.trust == TRUST_AGENT_MEMORY or block.source == SOURCE_MEMORY):
                self.ports.append((block.evidence_id, block.source, block.locator, port.group(1)))
                observations.append(
                    _observation(TAG_PORT, f"The test server uses port {port.group(1)}.", ids, "reconcile")
                )
            if block.trust == TRUST_TRANSCRIPT:
                remember = _REMEMBER.search(block.content)
                if remember:
                    self.remembered.append((block.evidence_id, remember.group(1).strip()))
                    observations.append(_observation(TAG_REMEMBER, remember.group(1).strip(), ids))
                text = _ROLE.sub("", block.content.strip())
                if text.startswith("To "):
                    repeats.setdefault(f"{block.source}\n{text}", []).extend(ids)
        for key, ids in repeats.items():
            if len(ids) >= MIN_REPEATS:
                self.procedures[key] = ids
                observations.append(
                    _observation(TAG_PROCEDURE, f"A procedure is repeated {len(ids)} times.", ids, "encapsulate")
                )
        return observations

    def _git(self, block: Block) -> list[dict[str, Any]]:
        try:
            commit = json.loads(block.content)
        except ValueError:
            return []
        if not isinstance(commit, dict):
            return []
        result = []
        for path in commit.get("deleted") or ():
            if isinstance(path, str):
                self.deleted[path] = block.evidence_id
                result.append(_observation(TAG_DELETED, f"A commit deleted {path}.", [block.evidence_id], "forget"))
        return result

    # ----- consolidate

    def consolidate(self, candidates: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        cases: list[str] = []
        for candidate in candidates:
            match = _TAG.match(str(candidate.get("statement", "")))
            case = _CASES_OF_TAG.get(match.group(1)) if match else None
            if case and case not in cases:
                cases.append(case)
        actions = []
        for case in (item.name for item in CASES):
            if case not in cases or case in self.emitted:
                continue
            action = self._build(case)
            if action is not None:
                self.emitted.add(case)
                actions.append(action)
        return actions

    def _build(self, case: str) -> dict[str, Any] | None:
        target = CASE_BY_NAME[case].target
        if case == CASE_SHARED_LESSON:
            if not all(self.lessons.get(source) for source in AGENT_SOURCES):
                return None
            ids = [item for source in AGENT_SOURCES for item in self.lessons[source]]
            content = f'---\ngist: "Read me when: you prepare a commit."\n---\n\n{LESSON_TEXT}\n'
            return _action(
                "promote", "add", target, content,
                "The memories of all three agents give the same lesson. One shared file is enough.", ids,
            )
        if case == CASE_DELETED_FILE:
            for path, git_id in sorted(self.deleted.items()):
                for locator, (memory_id, text) in sorted(self.memory_files.items()):
                    if path not in text or locator != target:
                        continue
                    kept = "".join(line for line in text.splitlines(True) if path not in line)
                    return _action(
                        "forget", "modify", target, kept,
                        f"A commit deleted {path}. The memory file still names it.", [memory_id, git_id],
                    )
            return None
        if case == CASE_CONTRADICTION:
            agent = [item for item in self.ports if item[1] in AGENT_SOURCES]
            shared = [item for item in self.ports if item[1] == SOURCE_MEMORY and item[2] == target]
            for agent_id, source, _, agent_port in agent:
                for memory_id, _, _, memory_port in shared:
                    if agent_port == memory_port:
                        continue
                    _, text = self.memory_files[target]
                    conflict = (
                        f"The {source} memory says that the test server uses port {agent_port}. "
                        f"{target} says port {memory_port}. A human must decide which port is correct."
                    )
                    content = text.rstrip("\n") + (
                        f"\n\nOpen question: an agent memory says port {agent_port}. Confirm the correct port.\n"
                    )
                    return _action(
                        "reconcile", "modify", target, content,
                        "Two sources give different ports for the test server.", [agent_id, memory_id],
                        conflicts=[conflict], risk="medium",
                    )
            return None
        if case == CASE_TRANSCRIPT_LESSON:
            memories = [text.lower() for _, text in self.memory_files.values()] + [
                text.lower() for text in self.agent_memory_texts
            ]
            for evidence_id, lesson in self.remembered:
                key = lesson.rstrip(".").lower()
                if any(key in text for text in memories):
                    continue
                content = f'---\ngist: "Read me when: you make a release."\n---\n\n{lesson}\n'
                return _action(
                    "remember", "add", target, content,
                    "The user asked the agent to remember this. No memory has it yet.", [evidence_id],
                )
            return None
        if case == CASE_PROCEDURE:
            for key, ids in sorted(self.procedures.items()):
                text = key.split("\n", 1)[1]
                content = (
                    '---\ngist: "Read me when: you regenerate the test fixtures."\n---\n\n'
                    "# Regenerate the fixtures\n\n"
                    f"{text}\n"
                )
                return _action(
                    "encapsulate", "add", target, content,
                    f"A session gives the same procedure {len(ids)} times. A memory file saves the repetition.", ids,
                )
            return None
        if case == CASE_NESTED:
            evidence_id = self.no_gist.get(target)
            if evidence_id is None:
                return None
            _, text = self.memory_files[target]
            heading = _HEADING.search(text)
            topic = heading.group(1).strip() if heading else target
            content = f'---\ngist: "Read me when: you work on the topic {topic}."\n---\n\n{text}'
            return _action(
                "optimize", "modify", target, content,
                "Each memory file needs a gist line. This file has none.", [evidence_id],
            )
        return None


# ----- the synthetic sources


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _jsonl(lines: Sequence[dict[str, Any]]) -> str:
    return "".join(json.dumps(line, ensure_ascii=True, separators=(",", ":")) + "\n" for line in lines)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise DreamError(f"git {args[0]} failed in the demonstration repository: {result.stderr.strip()}")
    return result.stdout


def make_repository(repo: Path) -> None:
    """Make the synthetic repository: one commit with all files, one commit that deletes the old script."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    for name, text in REPOSITORY_FILES.items():
        _write(repo / name, text)
    _git(repo, "add", "-A")
    _git(repo, *COMMIT_OPTIONS, "commit", "-q", "-m", "Add the project, the memory and the old lint script")
    _git(repo, "rm", "-q", DELETED_SCRIPT)
    _git(repo, *COMMIT_OPTIONS, "commit", "-q", "-m", "Remove the old lint script")


def _claude_line(kind: str, number: int, cwd: str, content: Any) -> dict[str, Any]:
    return {
        "type": kind,
        "uuid": f"c{number}",
        "parentUuid": f"c{number - 1}" if number > 1 else None,
        "sessionId": CLAUDE_SESSION,
        "cwd": cwd,
        "gitBranch": "main",
        "isSidechain": False,
        "timestamp": f"2026-01-05T10:00:{number:02d}.000Z",
        "message": {"role": kind, "content": content},
    }


def make_home(home: Path, repo: Path) -> None:
    """Write the stores of the three agents into the temporary home directory."""
    cwd = str(repo)

    # Claude Code: the project memory and one session. The session confirms the project directory.
    project = home / ".claude" / "projects" / CLAUDE_PROJECT
    for name, text in CLAUDE_MEMORY_FILES.items():
        _write(project / "memory" / name, text)
    lines = []
    number = 0
    for area in ("parser", "lexer", "printer"):
        number += 1
        lines.append(_claude_line("user", number, cwd, f"Regenerate the fixtures of the {area}."))
        number += 1
        lines.append(_claude_line("assistant", number, cwd, [{"type": "text", "text": PROCEDURE_TEXT}]))
    _write(project / f"{CLAUDE_SESSION}.jsonl", _jsonl(lines))

    # Codex: the global memory file with one block for this repository, and one session.
    memory = (
        "# Task Group: Commits in the demo repository\n"
        "\n"
        "scope: Commit work in the demo repository.\n"
        f"applies_to: cwd={cwd}; reuse_rule=check the commit rules again before use.\n"
        "\n"
        "## Task 1: Prepare a commit, success\n"
        "\n"
        f"- {LESSON_TEXT}\n"
    )
    _write(home / ".codex" / "memories" / "MEMORY.md", memory)
    session = [
        {
            "timestamp": "2026-01-06T09:00:00.000Z",
            "type": "session_meta",
            "payload": {
                "id": CODEX_SESSION,
                "cwd": cwd,
                "cli_version": "0.169.0",
                "timestamp": "2026-01-06T09:00:00.000Z",
                "git": {"branch": "main"},
            },
        },
        {"timestamp": "2026-01-06T09:00:00.500Z", "type": "turn_context", "payload": {"cwd": cwd}},
        {
            "timestamp": "2026-01-06T09:00:01.000Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": f"Remember: {RELEASE_LESSON}"}],
            },
        },
        {
            "timestamp": "2026-01-06T09:00:05.000Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "Understood. I will use that form for the next release."}],
            },
        },
    ]
    _write(
        home / ".codex" / "sessions" / "2026" / "01" / "06" / f"rollout-2026-01-06T09-00-00-{CODEX_SESSION}.jsonl",
        _jsonl(session),
    )

    # GitHub Copilot: one session. The Copilot memory is on the servers; no adapter can read it.
    state = home / ".copilot" / "session-state" / COPILOT_SESSION
    _write(
        state / "workspace.yaml",
        f"id: {COPILOT_SESSION}\ncwd: {cwd}\ngit_root: {cwd}\nbranch: main\nname: Prepare a commit\n",
    )
    events = [
        {
            "type": "session.start",
            "id": "e1",
            "parentId": None,
            "timestamp": "2026-01-07T08:00:00.000Z",
            "data": {"sessionId": COPILOT_SESSION, "copilotVersion": "1.0.107"},
        },
        {
            "type": "user.message",
            "id": "e2",
            "parentId": "e1",
            "timestamp": "2026-01-07T08:00:01.000Z",
            "data": {"content": f"{LESSON_TEXT} The other agents do this too."},
        },
        {
            "type": "assistant.message",
            "id": "e3",
            "parentId": "e2",
            "timestamp": "2026-01-07T08:00:06.000Z",
            "data": {"content": "Understood. The check passed.", "toolRequests": []},
        },
    ]
    _write(state / "events.jsonl", _jsonl(events))


def price_table_text() -> str:
    """Return a synthetic price table for the two demonstration models."""
    parts = ["version = 1\nunit_tokens = 1000000\n"]
    for model, scale in ((SMALL_MODEL, 1.0), (LARGE_MODEL, 10.0)):
        parts.append(
            f'\n[{PROVIDER}."{model}"]\ncurrency = "USD"\ndate = "2026-01-01"\n'
            'source = "https://example.invalid/prices"\n'
            f'\n[[{PROVIDER}."{model}".tiers]]\n'
            f"standard_input = {scale}\nstandard_output = {2 * scale}\n"
            f"batch_input = {scale / 2}\nbatch_output = {scale}\n"
        )
    return "".join(parts)


def demo_config() -> Config:
    return Config(
        models=Models(provider=PROVIDER, extraction=SMALL_MODEL, consolidation=LARGE_MODEL),
        budget=Budget(max_cost_usd=MAX_COST_USD),
        limits=Limits(max_output_tokens=MAX_OUTPUT_TOKENS),
    )


# ----- the environment

_GIT_LOCATION_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)


@contextlib.contextmanager
def isolated_environment(work: Path) -> Iterator[None]:
    """Set the variables that keep the demonstration inside ``work``. Restore them after."""
    wanted: dict[str, str | None] = {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CEILING_DIRECTORIES": str(work),
        "DREAM_CONFIG_DIR": str(work / "config"),
        "DREAM_STATE_DIR": str(work / "state"),
    }
    wanted.update({name: None for name in _GIT_LOCATION_VARIABLES})
    saved = {name: os.environ.get(name) for name in wanted}
    try:
        for name, value in wanted.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


# ----- the run


@dataclass(frozen=True)
class DemoResult:
    """What the demonstration did.

    ``files`` are the paths of the report, the manifest and the patch in the
    output directory. ``manifest`` is the data of ``actions.json``.
    ``evidence`` maps each evidence identifier of the run to its source and
    its trust. ``patch_check`` is the result of ``git apply --check``: an empty
    text when Git accepted the patch.
    """

    run_id: str
    state: str
    repo: Path
    report: Path
    manifest_path: Path
    patch: Path
    manifest: dict[str, Any]
    evidence: dict[str, tuple[str, str]]
    patch_applies: bool
    patch_check: str
    provider_calls: dict[str, int]
    rule_requests: dict[str, int]

    def actions_for(self, case: Case) -> list[dict[str, Any]]:
        """Return the actions of the manifest whose target is the target of the case."""
        return [action for action in self.manifest["actions"] if action["target"] == case.target]

    def lines(self) -> list[str]:
        lines = [
            f"Run: {self.run_id} (state: {self.state})",
            f"Result: {self.manifest['result_text']}",
            f"Actions: {len(self.manifest['actions'])}. Rejected by the validation: "
            f"{len(self.manifest['rejected_by_validation'])}.",
        ]
        for case in CASES:
            found = self.actions_for(case)
            status = ", ".join(f"{item['action_id']} ({item['kind']})" for item in found) or "no action"
            lines.append(f"- {case.name}: {case.target}: {status}")
        lines += [
            f"git apply --check: {'the patch applies' if self.patch_applies else 'FAILED: ' + self.patch_check}",
            f"Report: {self.report}",
            f"Manifest: {self.manifest_path}",
            f"Patch: {self.patch}",
            "The demonstration proves the pipeline and the contracts. It does not prove the quality of a real model.",
        ]
        return lines


def _evidence_map(run: engine.Run) -> dict[str, tuple[str, str]]:
    """Return a map from each evidence identifier of the chunks to its source and trust."""
    result: dict[str, tuple[str, str]] = {}
    for chunk in phases.load_chunks(run):
        for item in chunk.records:
            value = (item.record.source, item.record.trust)
            for identifier in (item.record.evidence_id, *item.also_seen_in, item.part_of):
                if identifier:
                    result.setdefault(identifier, value)
    return result


def _patch_check(repo: Path, patch: Path) -> tuple[bool, str]:
    if not patch.read_bytes():
        return False, "the patch is empty"
    result = subprocess.run(
        ["git", "apply", "--check", str(patch)],
        cwd=str(repo),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        check=False,
    )
    return result.returncode == 0, result.stderr.strip()


def run_demo(out: str | os.PathLike[str], work: str | os.PathLike[str] | None = None) -> DemoResult:
    """Run the demonstration and write the report, the manifest and the patch to ``out``.

    ``work`` is the directory for the temporary repository, home and state.
    It must be empty or not exist. Without it the function uses a temporary
    directory and deletes it after the run.
    """
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if work is None:
        with tempfile.TemporaryDirectory(prefix="dream-demo-", ignore_cleanup_errors=True) as holder:
            return _run(out_dir, Path(os.path.realpath(holder)))
    work_dir = Path(work)
    work_dir.mkdir(parents=True, exist_ok=True)
    if any(work_dir.iterdir()):
        raise DreamError(f"The work directory of the demonstration is not empty: {work_dir}")
    return _run(out_dir, Path(os.path.realpath(work_dir)))


def _run(out_dir: Path, work: Path) -> DemoResult:
    with isolated_environment(work):
        repo = work / "repo"
        home = work / "home"
        make_repository(repo)
        make_home(home, repo)
        table_path = work / "pricing.toml"
        _write(table_path, price_table_text())
        table = pricing.load_table(table_path)
        config = demo_config()
        identity = repo_identity.resolve(repo)
        policy.authorize(identity, PROVIDER, "personal", (policy.SOURCE_TRANSCRIPTS,))

        rules = DemoRules()
        provider = FakeProvider(rules, name=PROVIDER)
        with StateStore() as store:
            options = orchestrator.Options(home=home, table=table)
            started = orchestrator.start(identity, config, store, provider, orchestrator.MODE_NOW, options)
            if started.result != orchestrator.STARTED or started.run is None:
                raise DreamError(f"The demonstration run did not start: {started.result}. {started.message}")
            run = started.run
            outcome = sync_runner.run_now(run, provider, config, identity=identity, table=table)
            files = review.review_run(
                run, {"validated": list(outcome.validated), "rejected": list(outcome.rejected)}
            )
            evidence = _evidence_map(run)
            state = run.state

        report = out_dir / review.REPORT_FILE
        manifest_path = out_dir / review.MANIFEST_FILE
        patch = out_dir / review.PATCH_FILE
        shutil.copyfile(files.report, report)
        shutil.copyfile(files.manifest, manifest_path)
        shutil.copyfile(files.patch, patch)
        applies, check = _patch_check(repo, patch)
        return DemoResult(
            run_id=outcome.run_id,
            state=state,
            repo=repo,
            report=report,
            manifest_path=manifest_path,
            patch=patch,
            manifest=files.data,
            evidence=evidence,
            patch_applies=applies,
            patch_check=check,
            provider_calls=dict(provider.calls),
            rule_requests=dict(rules.requests),
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m dream.demo",
        description="Run the synthetic demonstration of dream. It makes no network call.",
    )
    parser.add_argument("--out", required=True, help="the directory for report.md, actions.json and proposed.patch")
    parser.add_argument(
        "--work", help="an empty directory for the temporary repository and home; it is kept after the run"
    )
    args = parser.parse_args(argv)
    try:
        result = run_demo(args.out, args.work)
    except DreamError as error:
        print(f"dream.demo: {error}", file=sys.stderr)
        return 1
    for line in result.lines():
        print(line)
    return 0 if result.patch_applies else 1


if __name__ == "__main__":
    sys.exit(main())
