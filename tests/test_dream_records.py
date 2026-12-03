"""Tests for the normalized record, the coverage report and the adapter interface.

Run me when: I change src/dream/records.py, src/dream/adapters/base.py or
src/dream/schemas/record.schema.json.
"""
import dataclasses
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from dream import records
from dream.adapters.base import SourceAdapter, SourceContext
from dream.config import default_config
from dream.records import (
    COVERAGE_STATUSES,
    TRUST_LEVELS,
    Coverage,
    Record,
    compare_trust,
    evidence_id,
    record_schema,
    trust_rank,
)
from dream.repo_identity import RepoIdentity
from dream.schema_check import validate


def make_record(**changes):
    values = {
        "source": "repository_memory",
        "trust": "shared_memory",
        "clone_id": "c" * 16,
        "locator": "memory/build.md",
        "content": "Run the gate before a commit.\n",
        "start": 1,
        "end": 1,
        "timestamp": "2026-01-02T03:04:05Z",
    }
    values.update(changes)
    return Record.create(**values)


def make_identity(root: Path) -> RepoIdentity:
    """Make a synthetic identity. The values do not point to a real repository."""
    return RepoIdentity(
        root=root,
        git_dir=root / ".git",
        common_dir=root / ".git",
        head="0" * 40,
        branch="main",
        clone_id="c" * 16,
        worktree_id="w" * 16,
    )


class RecordTests(unittest.TestCase):
    def test_evidence_id_is_stable(self):
        first = make_record()
        second = make_record()
        self.assertEqual(first.evidence_id, second.evidence_id)
        self.assertRegex(first.evidence_id, r"^E-[0-9a-f]{16}$")

        # The identifier is a pure function of the five values. This fixed
        # value proves that it is the same on each run and each machine.
        digest = hashlib.sha256(b"abc").hexdigest()
        text = '["s","memory/a.md",1,2,"' + digest + '"]'
        expected = "E-" + hashlib.sha256(text.encode("ascii")).hexdigest()[:16]
        self.assertEqual(evidence_id("s", "memory/a.md", 1, 2, digest), expected)
        made = Record.create(
            source="s", trust="inference", clone_id="c", locator="memory/a.md",
            content="abc", start=1, end=2,
        )
        self.assertEqual(made.content_hash, digest)
        self.assertEqual(made.evidence_id, expected)

        # The clone, the trust and the time are not part of the identifier.
        self.assertEqual(
            first.evidence_id,
            make_record(clone_id="other", trust="inference", timestamp="").evidence_id,
        )

    def test_evidence_id_changes_with_each_input(self):
        base = make_record().evidence_id
        for changes in (
            {"source": "documents"},
            {"locator": "memory/other.md"},
            {"start": 2},
            {"end": 2},
            {"content": "Different text.\n"},
        ):
            with self.subTest(changes=changes):
                self.assertNotEqual(base, make_record(**changes).evidence_id)
        # The limits between the values are part of the hash.
        self.assertNotEqual(evidence_id("ab", "c", 0, 0, "h"), evidence_id("a", "bc", 0, 0, "h"))
        self.assertNotEqual(evidence_id("a", "b", 1, 23, "h"), evidence_id("a", "b", 12, 3, "h"))

    def test_evidence_id_accepts_text_that_is_not_ascii(self):
        record = make_record(locator="memory/café.md", content="naïve ☃\n")
        self.assertRegex(record.evidence_id, r"^E-[0-9a-f]{16}$")
        self.assertEqual(
            record.content_hash, hashlib.sha256(record.content.encode("utf-8")).hexdigest()
        )

    def test_record_matches_schema(self):
        schema = record_schema()
        record = make_record()
        data = record.to_dict()
        self.assertEqual(validate(data, schema), [])
        self.assertEqual(
            set(data), {field.name for field in dataclasses.fields(Record)}
        )
        self.assertEqual(set(schema["required"]), set(data))
        self.assertEqual(set(schema["properties"]), set(data))
        self.assertEqual(schema["properties"]["trust"]["enum"], list(TRUST_LEVELS))
        self.assertEqual(schema["properties"]["schema_version"]["const"], records.SCHEMA_VERSION)

        # The data survives JSON text and gives the same record.
        again = json.loads(json.dumps(data))
        self.assertEqual(validate(again, schema), [])
        self.assertEqual(Record.from_dict(again), record)

        # A record with the defaults (no lines, no time) is valid too.
        plain = Record.create(
            source="claude_code", trust="transcript", clone_id="c", locator="session-1",
            content="",
        )
        self.assertEqual((plain.start, plain.end, plain.timestamp), (0, 0, ""))
        self.assertEqual(validate(plain.to_dict(), schema), [])

        # The schema refuses bad data.
        for key, value in (
            ("trust", "gossip"),
            ("evidence_id", "E-123"),
            ("start", -1),
            ("content_hash", "abc"),
            ("schema_version", 2),
            ("extra", 1),
        ):
            with self.subTest(key=key):
                bad = dict(data)
                bad[key] = value
                self.assertNotEqual(validate(bad, schema), [])
        missing = dict(data)
        del missing["content"]
        self.assertNotEqual(validate(missing, schema), [])

    def test_record_is_frozen_and_checked(self):
        record = make_record()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            record.content = "changed"
        with self.assertRaises(ValueError):
            make_record(trust="gossip")
        with self.assertRaises(ValueError):
            make_record(start=-1)

    def test_coverage_states(self):
        self.assertEqual(
            COVERAGE_STATUSES, ("complete", "partial", "unavailable", "disabled", "failed")
        )
        for status in COVERAGE_STATUSES:
            with self.subTest(status=status):
                coverage = Coverage(source="codex", status=status)
                self.assertEqual(coverage.status, status)
        with self.assertRaises(ValueError):
            Coverage(source="codex", status="mostly")
        with self.assertRaises(ValueError):
            Coverage(source="codex", status="complete", found=-1)

        coverage = Coverage(
            source="codex", status="partial", reason="2 files are too large",
            found=5, read=3, excluded=2, format_version="1",
        )
        self.assertEqual(
            coverage.to_dict(),
            {
                "source": "codex",
                "status": "partial",
                "reason": "2 files are too large",
                "found": 5,
                "read": 3,
                "excluded": 2,
                "format_version": "1",
            },
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            coverage.status = "complete"

    def test_trust_order(self):
        self.assertEqual(
            TRUST_LEVELS,
            (
                "implementation",
                "approved_spec",
                "instructions",
                "shared_memory",
                "agent_memory",
                "transcript",
                "inference",
            ),
        )
        for index, stronger in enumerate(TRUST_LEVELS):
            self.assertEqual(trust_rank(stronger), index)
            self.assertEqual(compare_trust(stronger, stronger), 0)
            for weaker in TRUST_LEVELS[index + 1:]:
                with self.subTest(stronger=stronger, weaker=weaker):
                    self.assertEqual(compare_trust(stronger, weaker), 1)
                    self.assertEqual(compare_trust(weaker, stronger), -1)
        self.assertEqual(compare_trust("implementation", "inference"), 1)
        self.assertEqual(compare_trust("transcript", "shared_memory"), -1)
        with self.assertRaises(ValueError):
            compare_trust("implementation", "gossip")
        with self.assertRaises(ValueError):
            trust_rank("")


class AdapterInterfaceTests(unittest.TestCase):
    def test_adapter_is_abstract(self):
        with self.assertRaises(TypeError):
            SourceAdapter()

    def test_adapter_docstring_states_the_rules(self):
        text = SourceAdapter.__doc__
        self.assertIn("read-only", text)
        self.assertIn("Path.home()", text)
        self.assertIn("never raises", text)

    def test_adapter_uses_home_from_the_context(self):
        class NotesAdapter(SourceAdapter):
            name = "notes"

            def collect(self, context):
                path = context.home / "notes.txt"
                if not path.is_file():
                    return [], Coverage(self.name, "unavailable", "no notes file"), context.watermark
                try:
                    content = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as error:
                    reason = type(error).__name__
                    return [], Coverage(self.name, "failed", reason, found=1), context.watermark
                record = Record.create(
                    source=self.name, trust="agent_memory", clone_id=context.repo.clone_id,
                    locator="notes.txt", content=content,
                )
                return [record], Coverage(self.name, "complete", found=1, read=1), record.content_hash

        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            repo = make_identity(home)
            adapter = NotesAdapter()

            context = SourceContext(repo=repo, config=default_config(), home=home)
            self.assertIsNone(context.watermark)
            found, coverage, watermark = adapter.collect(context)
            self.assertEqual((found, coverage.status, watermark), ([], "unavailable", None))

            (home / "notes.txt").write_bytes(b"\xff\xfe\xff")
            found, coverage, watermark = adapter.collect(context)
            self.assertEqual((found, coverage.status), ([], "failed"))
            self.assertNotEqual(coverage.reason, "")

            (home / "notes.txt").write_text("Use the gate.\n", encoding="utf-8")
            found, coverage, watermark = adapter.collect(context)
            self.assertEqual(coverage.status, "complete")
            self.assertEqual(found[0].source, "notes")
            self.assertEqual(found[0].clone_id, repo.clone_id)
            self.assertEqual(validate(found[0].to_dict(), record_schema()), [])

            later = SourceContext(repo=repo, config=default_config(), home=home, watermark=watermark)
            self.assertEqual(adapter.collect(later)[2], watermark)


if __name__ == "__main__":
    unittest.main()
