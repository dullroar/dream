"""Tests for the source adapter of the GitHub Copilot sessions.

All content is synthetic. Each test copies the fixture into a temporary home
and writes the temporary repository path into it. No test reads the real home.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from dream.adapters import copilot, load_adapters
from dream.adapters.base import SourceAdapter, SourceContext
from dream.config import default_config
from dream.repo_identity import RepoIdentity

ADAPTER = copilot.ADAPTER
FIXTURE = Path(__file__).parent / "fixtures" / "copilot" / "store"

DEMO_SESSION = "33333333-3333-4333-8333-333333333333"
SIMILAR_SESSION = "44444444-4444-4444-8444-444444444444"
DEMO_PLACEHOLDER = "/work/demo"
SIMILAR_PLACEHOLDER = "/work/similar"
SERVER_MEMORY = "server-side memory not accessible"


def _can_symlink() -> bool:
    """Return true when this platform and this user can make a symlink."""
    if not hasattr(os, "symlink"):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.symlink(os.path.join(tmp, "target"), os.path.join(tmp, "link"), target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
    return True


needs_symlink = unittest.skipUnless(_can_symlink(), "os.symlink is not permitted on this platform")
needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


def event(kind: str, data, second: int = 1) -> dict:
    return {
        "type": kind,
        "id": f"x{second}",
        "parentId": None,
        "timestamp": f"2026-02-01T08:00:{second:02d}.000Z",
        "data": data,
    }


def user(text: str, second: int = 1) -> dict:
    return event("user.message", {"content": text}, second)


def assistant(text: str, second: int = 2) -> dict:
    return event("assistant.message", {"content": text, "toolRequests": []}, second)


def tree_state(root: Path) -> dict[str, str]:
    """Return a map from each file below the root to the hash of its content."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class CopilotAdapterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        self.root = self.make_repo(self.base / "repo")
        # A different repository with the same name.
        self.similar = self.make_repo(self.base / "elsewhere" / "repo")
        self.home = self.base / "home"
        self.home.mkdir()
        self.store = self.home / ".copilot"
        self.sessions = self.store / "session-state"
        self.counter = 0

    # Helpers

    @staticmethod
    def make_repo(path: Path) -> Path:
        """Make a directory that looks like a work tree. It has an empty ``.git`` directory."""
        (path / ".git").mkdir(parents=True)
        return path

    def install_fixture(self) -> None:
        """Copy the fixture into the temporary home and write the temporary paths into it."""
        shutil.copytree(FIXTURE, self.store)
        for path in self.store.rglob("workspace.yaml"):
            text = path.read_bytes().decode("utf-8")
            text = text.replace(DEMO_PLACEHOLDER, str(self.root)).replace(SIMILAR_PLACEHOLDER, str(self.similar))
            path.write_bytes(text.encode("utf-8"))

    def events_path(self, session_id: str) -> Path:
        return self.sessions / session_id / "events.jsonl"

    def write_session(self, git_root=None, lines=(), cwd=None, workspace=None, session_id=None) -> str:
        """Write one synthetic session directory. Return the session identifier.

        ``workspace`` is the full text of ``workspace.yaml``. Without it, the
        file has ``id`` and the paths that are not ``None``.
        """
        self.counter += 1
        if session_id is None:
            session_id = f"55555555-5555-4555-8555-{self.counter:012d}"
        if workspace is None:
            parts = [f"id: {session_id}"]
            if cwd is not None:
                parts.append(f"cwd: {cwd}")
            if git_root is not None:
                parts.append(f"git_root: {git_root}")
            parts += ["branch: main", "name: A synthetic session"]
            workspace = "\n".join(parts) + "\n"
        folder = self.sessions / session_id
        folder.mkdir(parents=True)
        (folder / "workspace.yaml").write_bytes(workspace.encode("utf-8"))
        if lines is not None:
            texts = [line if isinstance(line, str) else json.dumps(line) for line in lines]
            (folder / "events.jsonl").write_bytes("".join(text + "\n" for text in texts).encode("utf-8"))
        return session_id

    def context(self, watermark=None, config=None, root=None, home=None):
        root = root or self.root
        repo = RepoIdentity(
            root=root,
            git_dir=root / ".git",
            common_dir=root / ".git",
            head="0" * 40,
            branch="main",
            clone_id="c" * 16,
            worktree_id="w" * 16,
        )
        return SourceContext(
            repo=repo, config=config or default_config(), home=home or self.home, watermark=watermark
        )

    def collect(self, **arguments):
        return ADAPTER.collect(self.context(**arguments))

    @staticmethod
    def sessions_of(records) -> list[str]:
        return sorted({record.locator for record in records})

    # The required tests

    def test_exact_repository_match(self):
        self.install_fixture()

        records, coverage, watermark = self.collect()

        self.assertEqual(
            [(record.locator, record.start, record.end, record.content) for record in records],
            [
                (DEMO_SESSION, 2, 2, "user: Why does the build fail?"),
                (DEMO_SESSION, 3, 3, "assistant: The build needs the file config/build.toml."),
                (DEMO_SESSION, 4, 4, "tool: view"),
            ],
        )
        self.assertEqual(records[0].timestamp, "2026-01-05T10:00:01.000Z")
        for record in records:
            self.assertEqual(record.source, "copilot")
            self.assertEqual(record.trust, "transcript")
            self.assertEqual(record.clone_id, "c" * 16)
            self.assertNotIn("other project", record.content)
        self.assertEqual(coverage.source, "copilot")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (2, 1, 1))
        self.assertIn(copilot.SESSION_FORMAT, coverage.format_version)
        self.assertIn("1.0.107", coverage.format_version)
        self.assertEqual(list(copilot.parse_watermark(watermark)), [DEMO_SESSION])

    def test_similar_name_excluded(self):
        self.install_fixture()
        # The same directory name in a different location is in the fixture.
        # A name that starts with the name of the repository:
        longer = self.make_repo(self.base / "repo-2")
        self.write_session(longer, [user("A question about the longer name.")], cwd=longer)
        # A directory beside the repository that is not a repository:
        beside = self.base / "repo.old"
        beside.mkdir()
        self.write_session(None, [user("A question about the old copy.")], cwd=beside)
        # The parent of the repository:
        self.write_session(self.base, [user("A question about the parent.")], cwd=self.base)
        # The session name and the branch name are the name of the repository. The path is not.
        named = (
            "id: 55555555-5555-4555-8555-999999999999\n"
            f"cwd: {longer}\ngit_root: {longer}\nbranch: {self.root.name}\nname: {self.root.name}\n"
        )
        self.write_session(
            lines=[user("A question about the name.")], workspace=named, session_id="55555555-5555-4555-8555-999999999999"
        )

        records, coverage, watermark = self.collect()

        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        for record in records:
            self.assertNotIn("A question about", record.content)
            self.assertNotIn("other project", record.content)
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (6, 1, 5))
        self.assertEqual(coverage.reason, SERVER_MEMORY)
        self.assertEqual(list(copilot.parse_watermark(watermark)), [DEMO_SESSION])

        # The other repository gets its own data only.
        records, _coverage, _watermark = self.collect(root=self.similar)
        self.assertEqual(self.sessions_of(records), [SIMILAR_SESSION])
        for record in records:
            self.assertNotIn("build", record.content.lower())

    def test_ambiguous_session_excluded(self):
        self.install_fixture()
        # A session with no path.
        self.write_session(None, [user("Secret plan one.")])
        # A session with a path that is not absolute.
        self.write_session(".", [user("Secret plan two.")], cwd=".")
        self.write_session(None, [user("Secret plan three.")], cwd=self.root.name)
        # A session that names two repositories.
        self.write_session(self.root, [user("Secret plan four.")], cwd=self.similar)
        self.write_session(self.similar, [user("Secret plan five.")], cwd=self.root)
        # A session in a repository that is nested in the work tree.
        nested = self.make_repo(self.root / "vendor" / "library")
        self.write_session(nested, [user("Secret plan six.")], cwd=nested)
        self.write_session(self.root, [user("Secret plan seven.")], cwd=nested)
        self.write_session(None, [user("Secret plan eight.")], cwd=nested)
        # A path value that is not a scalar.
        listed = f"id: 55555555-5555-4555-8555-888888888888\ngit_root:\n  - {self.root}\n  - {self.similar}\n"
        self.write_session(
            lines=[user("Secret plan nine.")], workspace=listed, session_id="55555555-5555-4555-8555-888888888888"
        )

        records, coverage, watermark = self.collect()

        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        for record in records:
            self.assertNotIn("Secret plan", record.content)
        # 11 sessions. Only the fixture session of the repository is read.
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (11, 1, 10))
        self.assertEqual(coverage.reason, SERVER_MEMORY)
        self.assertEqual(list(copilot.parse_watermark(watermark)), [DEMO_SESSION])

    def test_malformed_record_gives_partial(self):
        self.install_fixture()
        path = self.events_path(DEMO_SESSION)
        extra = [
            '{"type": "user.message", "id": "e6", "da',
            json.dumps(["not", "an", "object"]),
            json.dumps(event("user.message", "not a map")),
            json.dumps(user("A good record after the bad records.")),
        ]
        path.write_bytes(path.read_bytes() + ("\n".join(extra) + "\n").encode("utf-8"))

        records, coverage, watermark = self.collect()

        self.assertEqual(
            [record.content for record in records],
            [
                "user: Why does the build fail?",
                "assistant: The build needs the file config/build.toml.",
                "tool: view",
                "user: A good record after the bad records.",
            ],
        )
        self.assertEqual(coverage.status, "partial")
        self.assertIn("3 bad records", coverage.reason)
        self.assertEqual(coverage.read, 1)
        self.assertIn(DEMO_SESSION, copilot.parse_watermark(watermark))

    def test_missing_store_is_unavailable(self):
        records, coverage, watermark = self.collect(watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertEqual(coverage.reason, copilot.REASON_NO_STORE)
        self.assertEqual(watermark, "earlier")

        # A home directory that does not exist.
        records, coverage, _watermark = self.collect(home=self.base / "no-home")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")

        # A Copilot directory with no session store. The adapter does not read the database.
        self.store.mkdir()
        (self.store / "session-store.db").write_bytes(b"not a database")
        records, coverage, watermark = self.collect(watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertIn(copilot.REASON_NO_SESSIONS, coverage.reason)
        self.assertIn(SERVER_MEMORY, coverage.reason)
        self.assertEqual(watermark, "earlier")

    def test_unknown_format_is_failed_not_guessed(self):
        # A session directory with a workspace file in a different format. It has the path of the
        # repository, but the adapter must not use it.
        folder = self.sessions / "66666666-6666-4666-8666-666666666666"
        folder.mkdir(parents=True)
        (folder / "workspace.json").write_bytes(
            json.dumps({"id": folder.name, "git_root": str(self.root)}).encode("utf-8")
        )
        (folder / "events.jsonl").write_bytes((json.dumps(user("Text in a new format.")) + "\n").encode("utf-8"))
        # A workspace file that is not a flat map.
        nested = f"session:\n  id: 77777777-7777-4777-8777-777777777777\n  git_root: {self.root}\n"
        self.write_session(
            lines=[user("Text in a second new format.")],
            workspace=nested,
            session_id="77777777-7777-4777-8777-777777777777",
        )
        # A workspace file that is not a map.
        self.write_session(
            lines=[user("Text in a third new format.")],
            workspace=f"{self.root}\n",
            session_id="88888888-8888-4888-8888-888888888888",
        )

        records, coverage, watermark = self.collect(watermark="earlier")

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertIn("3 sessions have a format", coverage.reason)
        self.assertEqual(coverage.format_version, "")
        self.assertEqual(watermark, "earlier")

        # With one session in the known format, the adapter reads that session and reports the others.
        known = self.write_session(self.root, [user("Text in the known format.")], cwd=self.root)
        # An events file whose first record has a different shape.
        self.write_session(self.root, [{"kind": "user", "text": "Text in a fourth new format."}], cwd=self.root)
        records, coverage, watermark = self.collect()
        self.assertEqual(self.sessions_of(records), [known])
        self.assertEqual([record.content for record in records], ["user: Text in the known format."])
        self.assertEqual(coverage.status, "partial")
        self.assertIn("4 sessions with a format that is not known", coverage.reason)
        self.assertEqual(list(copilot.parse_watermark(watermark)), [known])

    def test_watermark_skips_processed_sessions(self):
        self.install_fixture()
        records, _coverage, first = self.collect()
        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        path = self.events_path(DEMO_SESSION)
        data = path.read_bytes()
        status = path.stat()
        self.assertEqual(
            copilot.parse_watermark(first),
            {DEMO_SESSION: (len(data), status.st_mtime_ns, hashlib.sha256(data).hexdigest())},
        )

        # No change: the session is not returned again. The watermark stays the same.
        records, coverage, second = self.collect(watermark=first)
        self.assertEqual(records, [])
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (2, 1, 1))
        self.assertEqual(second, first)

        # A new modification time with the same content: not new.
        os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns + 5_000_000_000))
        records, _coverage, third = self.collect(watermark=second)
        self.assertEqual(records, [])
        self.assertEqual(copilot.parse_watermark(third)[DEMO_SESSION][2], hashlib.sha256(data).hexdigest())

        # A new session is returned. The old session is not.
        added = self.write_session(self.root, [user("A question in a new session.")], cwd=self.root)
        records, _coverage, fourth = self.collect(watermark=third)
        self.assertEqual(self.sessions_of(records), [added])
        self.assertEqual(sorted(copilot.parse_watermark(fourth)), sorted([DEMO_SESSION, added]))

        # A session that grew is returned again.
        line = json.dumps(user("One more question.")) + "\n"
        path.write_bytes(data + line.encode("utf-8"))
        records, _coverage, fifth = self.collect(watermark=fourth)
        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        self.assertIn("user: One more question.", [record.content for record in records])
        self.assertNotEqual(fifth, fourth)

        # A session that was deleted leaves the watermark.
        shutil.rmtree(path.parent)
        _records, _coverage, sixth = self.collect(watermark=fifth)
        self.assertEqual(list(copilot.parse_watermark(sixth)), [added])

    def test_server_memory_reported_not_accessible(self):
        self.install_fixture()
        # Local files with names that look like a memory store. The research record gives no local
        # memory store, so the adapter must not read them.
        (self.store / "memory.md").write_bytes(f"cwd: {self.root}\n\n- An invented local memory.\n".encode("utf-8"))
        (self.store / "memories").mkdir()
        (self.store / "memories" / "MEMORY.md").write_bytes(b"- A second invented local memory.\n")

        records, coverage, _watermark = self.collect()

        # All local sessions were read with no problem, but the status is not ``complete``.
        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        self.assertEqual(coverage.status, "partial")
        self.assertEqual(coverage.reason, SERVER_MEMORY)
        self.assertEqual(copilot.REASON_SERVER_MEMORY, SERVER_MEMORY)
        self.assertEqual([record for record in records if record.trust != "transcript"], [])
        for record in records:
            self.assertNotIn("invented local memory", record.content)

        # The reason is there with other problems too, and with an empty session store.
        self.write_session(self.root, ["{not json", json.dumps(user("A question."))], cwd=self.root)
        _records, coverage, _watermark = self.collect()
        self.assertEqual(coverage.status, "partial")
        self.assertIn("1 sessions with a bad file", coverage.reason)
        self.assertTrue(coverage.reason.endswith(SERVER_MEMORY))

        shutil.rmtree(self.sessions)
        self.sessions.mkdir()
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.reason, coverage.found), ("partial", SERVER_MEMORY, 0))

    # More tests

    def test_adapter_is_loaded_by_module_name(self):
        found, _missing = load_adapters()
        self.assertIs(found["copilot"], ADAPTER)
        self.assertIsInstance(ADAPTER, SourceAdapter)
        self.assertEqual(ADAPTER.name, "copilot")

    def test_disabled_source(self):
        self.install_fixture()
        config = default_config()
        config = dataclasses.replace(config, sources=dataclasses.replace(config.sources, copilot=False))
        records, coverage, watermark = self.collect(config=config, watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.reason), ("disabled", copilot.REASON_DISABLED))
        self.assertEqual(watermark, "earlier")

    def test_session_history_off_reads_nothing(self):
        self.install_fixture()
        config = default_config()
        config = dataclasses.replace(
            config, repository=dataclasses.replace(config.repository, include_session_history=False)
        )
        records, coverage, watermark = self.collect(config=config, watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "disabled")
        self.assertIn(copilot.REASON_HISTORY_OFF, coverage.reason)
        self.assertIn(SERVER_MEMORY, coverage.reason)
        self.assertEqual(watermark, "earlier")

    def test_cwd_is_used_when_git_root_is_absent(self):
        below = self.root / "src" / "package"
        below.mkdir(parents=True)
        at_root = self.write_session(None, [user("A question from the root.")], cwd=self.root)
        in_folder = self.write_session(None, [user("A question from a subdirectory.")], cwd=below)
        both = self.write_session(self.root, [user("A question with the two paths.")], cwd=below)
        null_root = self.write_session("null", [user("A question with a null root.")], cwd=self.root)
        quoted = f"id: \"55555555-5555-4555-8555-777777777777\"\ngit_root: {json.dumps(str(self.root))}\n"
        self.write_session(
            lines=[user("A question with quoted values.")], workspace=quoted, session_id="55555555-5555-4555-8555-777777777777"
        )
        # A subdirectory is not a Git root.
        self.write_session(below, [user("A wrong root.")], cwd=below)

        records, coverage, _watermark = self.collect()

        self.assertEqual(
            self.sessions_of(records),
            sorted([at_root, in_folder, both, null_root, "55555555-5555-4555-8555-777777777777"]),
        )
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (6, 5, 1))

    def test_session_with_no_events_file(self):
        self.write_session(self.root, None, cwd=self.root)
        self.write_session(self.root, [], cwd=self.root)
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual((coverage.status, coverage.reason), ("partial", SERVER_MEMORY))
        self.assertEqual((coverage.found, coverage.read), (2, 2))
        self.assertEqual(coverage.format_version, copilot.SESSION_FORMAT)

    def test_identifier_must_agree_with_the_directory_name(self):
        self.write_session(
            lines=[user("A question.")],
            workspace=f"id: 99999999-9999-4999-8999-999999999999\ngit_root: {self.root}\n",
            session_id="55555555-5555-4555-8555-666666666666",
        )
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertIn("1 sessions with a bad file", coverage.reason)

    def test_content_is_redacted_and_cut(self):
        secret = "".join(["S3cr", "etVa", "lue", "99x"])
        assignment = "".join(["pass", "word"]) + ' = "' + secret + '"'
        long_text = "word " * 2000
        self.write_session(
            self.root,
            [
                user("The configuration has " + assignment),
                assistant(long_text),
                event("tool.execution_start", {"toolName": "bash", "toolCallId": "c1"}, 3),
                event("tool.execution_complete", {"toolCallId": "c1", "result": "A large output. " * 50}, 4),
                event("assistant.message", {"content": "", "toolRequests": [{"name": "invented_request"}]}, 5),
                event("tool.execution_start", {"toolName": "n" * 500}, 6),
                event("system.message", {"content": "Text of a type that the adapter does not keep."}, 7),
            ],
            cwd=self.root,
        )

        records, coverage, _watermark = self.collect()

        self.assertEqual(len(records), 3)
        for record in records:
            self.assertNotIn(secret, record.content)
            self.assertNotIn("A large output.", record.content)
            self.assertNotIn("invented_request", record.content)
            self.assertNotIn("does not keep", record.content)
        self.assertIn("[REDACTED:", records[0].content)
        self.assertTrue(records[1].content.endswith(copilot.CUT_MARK))
        self.assertLessEqual(len(records[1].content), copilot.MAX_MESSAGE_CHARS + len(copilot.CUT_MARK))
        self.assertEqual(records[2].content, "tool: bash")
        # The tool name that is too long is a bad record.
        self.assertIn("1 bad records", coverage.reason)

    def test_parse_workspace(self):
        parse = copilot.parse_workspace
        self.assertEqual(
            parse("---\n# A comment\nid: abc\ncwd: 'it''s here'\ngit_root: \"a\\\\b\"\nbranch: main # trunk\nname:\n"),
            {"id": "abc", "cwd": "it's here", "git_root": "a\\b", "branch": "main", "name": ""},
        )
        self.assertEqual(parse("id: abc\r\ncwd: C:\\work\\demo\r\n"), {"id": "abc", "cwd": "C:\\work\\demo"})
        self.assertEqual(parse("id: abc\nextra:\n  nested: 1\nlist:\n- a\ntext: |\n  line\n"),
                         {"id": "abc", "extra": None, "list": None, "text": None})
        self.assertEqual(parse("id: abc\ncwd: [a, b]\ngit_root: 'open\n"), {"id": "abc", "cwd": None, "git_root": None})
        for text in ("id: abc\nid: def\n", "just text\n", "  id: abc\n", "- id: abc\n", "id: abc\n---\nid: def\n"):
            self.assertIsNone(parse(text), text)

    def test_adapter_does_not_change_the_store(self):
        self.install_fixture()
        self.write_session(None, [user("A session with no path.")])
        before = tree_state(self.home)
        _records, _coverage, watermark = self.collect()
        self.collect(watermark=watermark)
        self.assertEqual(tree_state(self.home), before)

    def test_bad_watermark_text_means_all_sessions_are_new(self):
        self.install_fixture()
        for text in ("not json", "[]", '{"version": 2, "sessions": {}}', '{"version": 1, "sessions": {"a": [1]}}'):
            self.assertEqual(copilot.parse_watermark(text), {})
            records, _coverage, watermark = self.collect(watermark=text)
            self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
            self.assertEqual(list(copilot.parse_watermark(watermark)), [DEMO_SESSION])

    @needs_symlink
    def test_store_outside_home_is_not_read(self):
        self.install_fixture()
        outside = self.base / "outside-store"
        shutil.move(str(self.store), str(outside))
        os.symlink(outside, self.store, target_is_directory=True)
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertEqual(coverage.reason, copilot.REASON_STORE_OUTSIDE)

    @needs_git
    def test_worktree_of_the_same_clone_matches(self):
        env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}

        def git(cwd: Path, *arguments: str) -> None:
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *arguments],
                cwd=str(cwd),
                env=env,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        main = self.base / "clone"
        main.mkdir()
        git(main, "init", "-q")
        git(main, "commit", "-q", "--allow-empty", "-m", "start")
        linked = self.base / "linked"
        git(main, "worktree", "add", "-q", "-b", "side", str(linked))
        second = self.base / "second-clone"
        second.mkdir()
        git(second, "init", "-q")

        in_main = self.write_session(main, [user("A question in the main work tree.")], cwd=main)
        in_linked = self.write_session(linked, [user("A question in the linked worktree.")], cwd=linked)
        self.write_session(second, [user("A question in a second clone.")], cwd=second)

        for root in (main, linked):
            records, coverage, _watermark = self.collect(root=root)
            self.assertEqual(self.sessions_of(records), sorted([in_main, in_linked]))
            self.assertEqual((coverage.status, coverage.excluded), ("partial", 1))


if __name__ == "__main__":
    unittest.main()
