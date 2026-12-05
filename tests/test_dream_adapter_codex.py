"""Tests for the source adapter of the Codex memories and sessions.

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

from dream.adapters import codex, load_adapters
from dream.adapters.base import SourceAdapter, SourceContext
from dream.config import default_config
from dream.repo_identity import RepoIdentity

ADAPTER = codex.ADAPTER
FIXTURE = Path(__file__).parent / "fixtures" / "codex" / "store"

DEMO_SESSION = "22222222-2222-4222-8222-222222222222"
SIMILAR_SESSION = "33333333-3333-4333-8333-333333333333"
DEMO_PLACEHOLDER = "/work/demo"
SIMILAR_PLACEHOLDER = "/work/similar"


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


def json_text(path: Path) -> str:
    """Return the path as the inner text of a JSON string."""
    return json.dumps(str(path))[1:-1]


def message(role: str, text: str, second: int = 1) -> dict:
    return {
        "timestamp": f"2026-02-01T08:00:{second:02d}.000Z",
        "type": "response_item",
        "payload": {"type": "message", "role": role, "content": [{"type": "text", "text": text}]},
    }


def tree_state(root: Path) -> dict[str, str]:
    """Return a map from each file below the root to the hash of its content."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class CodexAdapterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        self.root = self.make_repo(self.base / "repo")
        # A different repository with the same name.
        self.similar = self.make_repo(self.base / "elsewhere" / "repo")
        self.home = self.base / "home"
        self.home.mkdir()
        self.store = self.home / ".codex"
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
        for path in self.store.rglob("*"):
            if not path.is_file():
                continue
            text = path.read_bytes().decode("utf-8")
            if path.suffix == ".jsonl":
                demo, similar = json_text(self.root), json_text(self.similar)
            else:
                demo, similar = str(self.root), str(self.similar)
            text = text.replace(DEMO_PLACEHOLDER, demo).replace(SIMILAR_PLACEHOLDER, similar)
            path.write_bytes(text.encode("utf-8"))

    def session_path(self, session_id: str) -> Path:
        found = list((self.store / "sessions").rglob(f"rollout-*{session_id}.jsonl"))
        self.assertEqual(len(found), 1)
        return found[0]

    def write_session(self, cwd, lines=(), meta=None, session_id=None) -> str:
        """Write one synthetic session file. Return the session identifier."""
        self.counter += 1
        if session_id is None:
            session_id = f"44444444-4444-4444-8444-{self.counter:012d}"
        payload = {"id": session_id, "cli_version": "0.169.0", "timestamp": "2026-02-01T08:00:00.000Z"}
        if cwd is not None:
            payload["cwd"] = str(cwd)
        first = meta if meta is not None else {
            "timestamp": "2026-02-01T08:00:00.000Z",
            "type": "session_meta",
            "payload": payload,
        }
        parts = [json.dumps(first)]
        parts += [line if isinstance(line, str) else json.dumps(line) for line in lines]
        folder = self.store / "sessions" / "2026" / "02" / "01"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"rollout-2026-02-01T08-00-{self.counter:02d}-{session_id}.jsonl"
        (folder / name).write_bytes(("\n".join(parts) + "\n").encode("utf-8"))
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
        return sorted({record.locator for record in records if record.trust == "transcript"})

    # The required tests

    def test_exact_repository_match(self):
        self.install_fixture()

        records, coverage, watermark = self.collect()

        memories = [record for record in records if record.trust == "agent_memory"]
        transcript = [record for record in records if record.trust == "transcript"]
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].locator, ".codex/memories/MEMORY.md")
        self.assertEqual((memories[0].start, memories[0].end), (1, 8))
        self.assertIn("# Task Group: Build of the demo repository", memories[0].content)
        self.assertIn("Run make test before a commit.", memories[0].content)
        self.assertEqual(
            [(record.locator, record.start, record.content) for record in transcript],
            [
                (DEMO_SESSION, 3, "user: Why does the build fail?"),
                (DEMO_SESSION, 5, "assistant: The build needs the file config/build.toml."),
            ],
        )
        self.assertEqual(transcript[0].timestamp, "2026-01-05T10:00:01.000Z")
        for record in records:
            self.assertEqual(record.source, "codex")
            self.assertEqual(record.clone_id, "c" * 16)
            self.assertNotIn("other project", record.content)
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.source, "codex")
        # Two session files and three memory blocks.
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (5, 2, 3))
        self.assertIn("0.169.0", coverage.format_version)
        self.assertIn(codex.SESSION_FORMAT, coverage.format_version)
        self.assertEqual(list(codex.parse_watermark(watermark)), [DEMO_SESSION])

    def test_similar_name_excluded(self):
        self.install_fixture()
        # The same directory name in a different location is in the fixture.
        # A name that starts with the name of the repository:
        longer = self.make_repo(self.base / "repo-2")
        self.write_session(longer, [message("user", "A question about the longer name.")])
        # A directory beside the repository that is not a repository:
        beside = self.base / "repo.old"
        beside.mkdir()
        self.write_session(beside, [message("user", "A question about the old copy.")])
        # The parent of the repository:
        self.write_session(self.base, [message("user", "A question about the parent.")])

        records, coverage, watermark = self.collect()

        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        for record in records:
            self.assertNotIn("A question about", record.content)
            self.assertNotIn("other project", record.content)
        self.assertEqual(coverage.status, "complete")
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (8, 2, 6))
        self.assertEqual(list(codex.parse_watermark(watermark)), [DEMO_SESSION])

        # The other repository gets its own data only.
        records, coverage, _watermark = self.collect(root=self.similar)
        self.assertEqual(self.sessions_of(records), [SIMILAR_SESSION])
        for record in records:
            self.assertNotIn("build", record.content.lower())

    def test_ambiguous_session_excluded(self):
        self.install_fixture()
        # A session with no path.
        self.write_session(None, [message("user", "Secret plan one.")])
        # A session with a path that is not absolute.
        self.write_session(".", [message("user", "Secret plan two.")])
        self.write_session(self.root.name, [message("user", "Secret plan three.")])
        # A session that starts in the repository and then names a different repository.
        moved = {"timestamp": "2026-02-01T08:00:02.000Z", "type": "turn_context", "payload": {"cwd": str(self.similar)}}
        self.write_session(self.root, [message("user", "Secret plan four."), moved, message("user", "Secret plan five.")])
        # A session in a repository that is nested in the work tree.
        nested = self.make_repo(self.root / "vendor" / "library")
        self.write_session(nested, [message("user", "Secret plan six.")])
        # A memory block that names two directories.
        memory = self.store / "memories" / "MEMORY.md"
        block = (
            "\n# Task Group: Two places\n\n"
            f"applies_to: cwd={self.root}; reuse_rule=none.\n"
            f"applies_to: cwd={self.similar}; reuse_rule=none.\n\n"
            "- Secret plan seven.\n"
        )
        memory.write_bytes(memory.read_bytes() + block.encode("utf-8"))

        records, coverage, watermark = self.collect()

        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        for record in records:
            self.assertNotIn("Secret plan", record.content)
        self.assertEqual(coverage.status, "complete")
        # 7 session files and 4 memory blocks. Only the fixture session and the fixture block are read.
        self.assertEqual((coverage.found, coverage.read, coverage.excluded), (11, 2, 9))
        self.assertEqual(list(codex.parse_watermark(watermark)), [DEMO_SESSION])

    def test_malformed_record_gives_partial(self):
        self.install_fixture()
        path = self.session_path(DEMO_SESSION)
        extra = [
            '{"timestamp": "2026-01-05T10:01:00.000Z", "type": "response_item", "payl',
            json.dumps(["not", "an", "object"]),
            json.dumps(message("user", "A good record after the bad records.")),
        ]
        path.write_bytes(path.read_bytes() + ("\n".join(extra) + "\n").encode("utf-8"))

        records, coverage, watermark = self.collect()

        contents = [record.content for record in records if record.trust == "transcript"]
        self.assertEqual(
            contents,
            [
                "user: Why does the build fail?",
                "assistant: The build needs the file config/build.toml.",
                "user: A good record after the bad records.",
            ],
        )
        self.assertEqual(coverage.status, "partial")
        self.assertIn("2 bad records", coverage.reason)
        self.assertEqual(coverage.read, 2)
        self.assertIn(DEMO_SESSION, codex.parse_watermark(watermark))

    def test_missing_store_is_unavailable(self):
        records, coverage, watermark = self.collect(watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertEqual(coverage.reason, codex.REASON_NO_STORE)
        self.assertEqual(watermark, "earlier")

        # A home directory that does not exist.
        records, coverage, _watermark = self.collect(home=self.base / "no-home")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")

        # A Codex directory with no session store and no memory store.
        self.store.mkdir()
        (self.store / "config.toml").write_bytes(b"")
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertIn(codex.REASON_NO_SESSIONS, coverage.reason)
        self.assertIn(codex.REASON_NO_MEMORY, coverage.reason)

        # A memory store with a format that the research record does not give. The adapter does not read it.
        unknown = self.store / "memories_v2"
        unknown.mkdir()
        (unknown / "MEMORY.md").write_bytes(
            f"# Task Group: New store\n\napplies_to: cwd={self.root}; x=y.\n\n- Not read.\n".encode("utf-8")
        )
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "unavailable")
        self.assertIn("memories_v2", coverage.reason)

    def test_unknown_format_is_failed_not_guessed(self):
        # A first record with a different shape. It has the path of the repository, but the adapter must not use it.
        self.write_session(
            None,
            [message("user", "Text in a new format.")],
            meta={"id": "55555555-5555-4555-8555-555555555555", "cwd": str(self.root), "version": 99},
        )
        self.write_session(
            None,
            [message("user", "Text in a second new format.")],
            meta={"timestamp": "2026-02-01T08:00:00.000Z", "type": "session_start", "payload": {"cwd": str(self.root)}},
        )

        records, coverage, watermark = self.collect(watermark="earlier")

        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertIn("format", coverage.reason)
        self.assertEqual(watermark, "earlier")

        # With one session in the known format, the adapter reads that session and reports the others.
        known = self.write_session(self.root, [message("user", "Text in the known format.")])
        records, coverage, _watermark = self.collect()
        self.assertEqual(self.sessions_of(records), [known])
        self.assertEqual([record.content for record in records], ["user: Text in the known format."])
        self.assertEqual(coverage.status, "partial")
        self.assertIn("format", coverage.reason)

        # A memory file with a format that the adapter does not know.
        memory = self.store / "memories" / "MEMORY.md"
        memory.parent.mkdir()
        memory.write_bytes(f"## Notes\n\ncwd: {self.root}\n\n- A memory in a new format.\n".encode("utf-8"))
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertEqual(coverage.reason, codex.REASON_MEMORY_FORMAT)

    def test_watermark_skips_processed_sessions(self):
        self.install_fixture()
        records, _coverage, first = self.collect()
        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        path = self.session_path(DEMO_SESSION)
        data = path.read_bytes()
        status = path.stat()
        self.assertEqual(
            codex.parse_watermark(first),
            {DEMO_SESSION: (len(data), status.st_mtime_ns, hashlib.sha256(data).hexdigest())},
        )

        # No change: the session is not returned again. The watermark stays the same.
        records, coverage, second = self.collect(watermark=first)
        self.assertEqual(self.sessions_of(records), [])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(second, first)

        # A new modification time with the same content: not new.
        os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns + 5_000_000_000))
        records, _coverage, third = self.collect(watermark=second)
        self.assertEqual(self.sessions_of(records), [])
        self.assertEqual(codex.parse_watermark(third)[DEMO_SESSION][2], hashlib.sha256(data).hexdigest())

        # A new session is returned. The old session is not.
        added = self.write_session(self.root, [message("user", "A question in a new session.")])
        records, _coverage, fourth = self.collect(watermark=third)
        self.assertEqual(self.sessions_of(records), [added])
        self.assertEqual(sorted(codex.parse_watermark(fourth)), sorted([DEMO_SESSION, added]))

        # A session that grew is returned again.
        line = json.dumps(message("user", "One more question.")) + "\n"
        path.write_bytes(data + line.encode("utf-8"))
        records, _coverage, fifth = self.collect(watermark=fourth)
        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        self.assertIn("user: One more question.", [record.content for record in records])
        self.assertNotEqual(fifth, fourth)

        # A session file that was deleted leaves the watermark.
        path.unlink()
        _records, _coverage, sixth = self.collect(watermark=fifth)
        self.assertEqual(list(codex.parse_watermark(sixth)), [added])

    # More tests

    def test_adapter_is_loaded_by_module_name(self):
        found, _missing = load_adapters()
        self.assertIs(found["codex"], ADAPTER)
        self.assertIsInstance(ADAPTER, SourceAdapter)
        self.assertEqual(ADAPTER.name, "codex")

    def test_disabled_source(self):
        self.install_fixture()
        config = default_config()
        config = dataclasses.replace(config, sources=dataclasses.replace(config.sources, codex=False))
        records, coverage, watermark = self.collect(config=config, watermark="earlier")
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "disabled")
        self.assertEqual(watermark, "earlier")

    def test_session_history_off_gives_memories_only(self):
        self.install_fixture()
        config = default_config()
        config = dataclasses.replace(
            config, repository=dataclasses.replace(config.repository, include_session_history=False)
        )
        records, coverage, watermark = self.collect(config=config, watermark="earlier")
        self.assertEqual([record.trust for record in records], ["agent_memory"])
        self.assertEqual(coverage.status, "complete")
        self.assertEqual(coverage.reason, codex.REASON_HISTORY_OFF)
        self.assertEqual(watermark, "earlier")

    def test_subdirectory_of_work_tree_matches(self):
        below = self.root / "src" / "package"
        below.mkdir(parents=True)
        session = self.write_session(below, [message("user", "A question from a subdirectory.")])
        records, coverage, _watermark = self.collect()
        self.assertEqual(self.sessions_of(records), [session])
        self.assertEqual(coverage.status, "complete")

    def test_content_is_redacted_and_cut(self):
        secret = "".join(["S3cr", "etVa", "lue", "99x"])
        assignment = "".join(["pass", "word"]) + ' = "' + secret + '"'
        long_text = "word " * 2000
        self.write_session(
            self.root,
            [
                message("user", "The configuration has " + assignment),
                message("assistant", long_text),
                {"timestamp": "2026-02-01T08:00:09.000Z", "type": "response_item",
                 "payload": {"type": "invented_tool_output", "output": "A large output. " * 50}},
                message("developer", "Text of a role that the adapter does not keep."),
            ],
        )
        memory = self.store / "memories" / "MEMORY.md"
        memory.parent.mkdir()
        memory.write_bytes(
            f"# Task Group: Login\n\napplies_to: cwd={self.root}; x=y.\n\n- Use {assignment} for the test.\n".encode(
                "utf-8"
            )
        )

        records, coverage, _watermark = self.collect()

        self.assertEqual(coverage.status, "complete")
        self.assertEqual(len(records), 3)
        for record in records:
            self.assertNotIn(secret, record.content)
            self.assertNotIn("A large output.", record.content)
            self.assertNotIn("does not keep", record.content)
        self.assertIn("[REDACTED:", records[0].content)
        self.assertIn("[REDACTED:", records[1].content)
        self.assertTrue(records[2].content.endswith(codex.CUT_MARK))
        self.assertLessEqual(len(records[2].content), codex.MAX_MESSAGE_CHARS + len(codex.CUT_MARK))

    def test_first_record_that_is_not_json_gives_partial(self):
        self.install_fixture()
        folder = self.store / "sessions" / "2026" / "02" / "01"
        folder.mkdir(parents=True)
        (folder / "rollout-2026-02-01T08-00-00-broken.jsonl").write_bytes(b"{not json\n")
        (folder / "rollout-2026-02-01T08-00-01-empty.jsonl").write_bytes(b"")

        records, coverage, _watermark = self.collect()

        self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
        self.assertEqual(coverage.status, "partial")
        self.assertIn("2 session files with a bad first record", coverage.reason)

    def test_adapter_does_not_change_the_store(self):
        self.install_fixture()
        self.write_session(None, [message("user", "A session with no path.")])
        before = tree_state(self.home)
        _records, _coverage, watermark = self.collect()
        self.collect(watermark=watermark)
        self.assertEqual(tree_state(self.home), before)

    def test_bad_watermark_text_means_all_sessions_are_new(self):
        self.install_fixture()
        for text in ("not json", "[]", '{"version": 2, "sessions": {}}', '{"version": 1, "sessions": {"a": [1]}}'):
            self.assertEqual(codex.parse_watermark(text), {})
            records, _coverage, watermark = self.collect(watermark=text)
            self.assertEqual(self.sessions_of(records), [DEMO_SESSION])
            self.assertEqual(list(codex.parse_watermark(watermark)), [DEMO_SESSION])

    @needs_symlink
    def test_store_outside_home_is_not_read(self):
        self.install_fixture()
        outside = self.base / "outside-store"
        shutil.move(str(self.store), str(outside))
        os.symlink(outside, self.store, target_is_directory=True)
        records, coverage, _watermark = self.collect()
        self.assertEqual(records, [])
        self.assertEqual(coverage.status, "failed")
        self.assertEqual(coverage.reason, codex.REASON_STORE_OUTSIDE)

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

        in_main = self.write_session(main, [message("user", "A question in the main work tree.")])
        in_linked = self.write_session(linked, [message("user", "A question in the linked worktree.")])
        self.write_session(second, [message("user", "A question in a second clone.")])

        for root in (main, linked):
            records, coverage, _watermark = self.collect(root=root)
            self.assertEqual(self.sessions_of(records), sorted([in_main, in_linked]))
            self.assertEqual((coverage.status, coverage.excluded), ("complete", 1))


if __name__ == "__main__":
    unittest.main()
