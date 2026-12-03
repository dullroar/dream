"""Tests for the prepare step: deduplicate, redact and chunk.

Run me when: I change src/dream/prepare.py.

Each secret-like string is built at run time from parts, so that no tracked
file contains a complete one. No test uses a file, the network or a model.
"""
import hashlib
import json
import random
import unittest

from dream import prepare as prep
from dream.config import Config, Limits, Safety
from dream.errors import UsageError
from dream.records import Record

BODY = "a1B2c3D4e5F6g7H8" * 3
ALLOWANCE = 100


def api_key():
    return "sk-" + "ant-" + BODY


def pass_value():
    return "Tr0ub4dor" + "-" + "x9Zq"


def pass_line(value):
    return "pass" + "word" + " = " + value


def config(max_input_tokens=1100, filter_secrets=True):
    return Config(
        limits=Limits(max_input_tokens=max_input_tokens),
        safety=Safety(filter_secrets=filter_secrets),
    )


def record(content, locator="memory/a.md", source="repository_memory", trust="shared_memory", start=0, end=0):
    return Record.create(
        source=source, trust=trust, clone_id="clone-1", locator=locator, content=content, start=start, end=end
    )


def run(records, cfg=None, **options):
    options.setdefault("prompt_allowance", ALLOWANCE)
    return prep.prepare(records, cfg or config(), **options)


def all_records(chunks):
    return [item for chunk in chunks for item in chunk.records]


class PrepareTests(unittest.TestCase):
    def test_estimate_rounds_up(self):
        self.assertEqual([prep.estimate_tokens("x" * n) for n in (0, 1, 3, 4, 6, 7)], [0, 1, 1, 2, 2, 3])

    def test_duplicates_removed(self):
        text = "The build uses the standard library only.\n"
        weak = record(text, locator="session-1", source="claude_code", trust="transcript")
        strong = record(text, locator="AGENTS.md", source="documents", trust="instructions")
        middle = record(text, locator="memory/build.md")
        other = record("A different fact.\n", locator="memory/other.md")

        chunks, report = run([weak, middle, other, strong])

        items = all_records(chunks)
        self.assertEqual(report.duplicates, 2)
        self.assertEqual(report.records_in, 4)
        self.assertEqual(report.records_out, 2)
        same = [item for item in items if item.record.content_hash == strong.content_hash]
        self.assertEqual(len(same), 1)
        self.assertEqual(same[0].record.evidence_id, strong.evidence_id)
        self.assertEqual(same[0].record.trust, "instructions")
        self.assertEqual(same[0].also_seen_in, tuple(sorted([weak.evidence_id, middle.evidence_id])))
        unique = [item for item in items if item.record.evidence_id == other.evidence_id]
        self.assertEqual(len(unique), 1)
        self.assertEqual(unique[0].also_seen_in, ())

    def test_same_record_twice_is_one_duplicate(self):
        one = record("One fact.\n")
        chunks, report = run([one, one])
        self.assertEqual(report.duplicates, 1)
        self.assertEqual([item.also_seen_in for item in all_records(chunks)], [()])

    def test_chunks_are_deterministic(self):
        records = [
            record(f"Fact number {n}.\n" * 20, locator=f"memory/f{n:02}.md", source=source, trust=trust)
            for n in range(12)
            for source, trust in (("repository_memory", "shared_memory"), ("claude_code", "agent_memory"))
        ]
        first, first_report = run(records, config(700))
        shuffled = list(records)
        random.Random(7).shuffle(shuffled)
        second, second_report = run(shuffled, config(700))

        self.assertGreater(len(first), 2)
        self.assertEqual([c.to_dict() for c in first], [c.to_dict() for c in second])
        self.assertEqual(first_report, second_report)
        # Each chunk has one source. The sources and the records are in sorted order.
        for chunk in first:
            self.assertEqual({item.record.source for item in chunk.records}, {chunk.source})
        keys = [(i.record.source, i.record.locator, i.record.start) for i in all_records(first)]
        self.assertEqual(keys, sorted(keys))
        # The identifier is the SHA-256 of the evidence identifiers.
        for chunk in first:
            text = json.dumps(list(chunk.evidence_ids), separators=(",", ":"))
            self.assertEqual(chunk.chunk_id, hashlib.sha256(text.encode("ascii")).hexdigest())
        self.assertEqual(len({chunk.chunk_id for chunk in first}), len(first))

    def test_chunk_respects_budget(self):
        records = [record(f"Line {n} of the memory.\n" * 30, locator=f"memory/m{n:02}.md") for n in range(10)]
        cfg = config(1100)
        chunks, report = run(records, cfg)

        budget = cfg.limits.max_input_tokens - ALLOWANCE
        self.assertEqual(report.chunk_budget_tokens, budget)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(report.chunks, len(chunks))
        for chunk in chunks:
            self.assertLessEqual(chunk.tokens, budget)
            self.assertEqual(chunk.tokens, sum(prep.record_tokens(item) for item in chunk.records))
            content = sum(prep.estimate_tokens(item.record.content) for item in chunk.records)
            self.assertLessEqual(content, chunk.tokens)
        # The records are whole: none was split, and none was lost.
        self.assertEqual(report.split_records, 0)
        self.assertEqual(
            sorted(item.record.evidence_id for item in all_records(chunks)),
            sorted(r.evidence_id for r in records),
        )
        # More than one record goes in a chunk when there is space.
        self.assertTrue(any(len(chunk.records) > 1 for chunk in chunks))

    def test_budget_too_small_is_an_error(self):
        with self.assertRaises(UsageError):
            run([record("A fact.\n")], config(100))
        with self.assertRaises(UsageError):
            run([record("A fact.\n" * 50)], config(ALLOWANCE + 5))

    def test_redaction_before_chunking(self):
        key = api_key()
        # The key is across the boundary where a split of the raw text would cut it.
        filler = "An ordinary line of text about the project.\n"
        text = filler * 40 + "key: " + key + "\n" + filler * 40
        small = record("Use " + pass_line(pass_value()) + " for the test server.\n", locator="memory/b.md")
        chunks, report = run([record(text), small], config(500))

        self.assertGreater(len(chunks), 1)
        sent = json.dumps([chunk.to_dict() for chunk in chunks])
        self.assertNotIn(key, sent)
        self.assertNotIn(pass_value(), sent)
        for piece in (key[:12], key[-12:]):
            self.assertNotIn(piece, sent)
        self.assertIn("[REDACTED:api-key]", sent)
        self.assertIn("[REDACTED:password]", sent)
        self.assertEqual(report.redactions, 2)
        self.assertEqual(dict(report.redaction_kinds), {"api-key": 1, "password": 1})
        self.assertEqual(report.excluded, ())
        # The identity of a redacted record is that of the source record.
        kept = [i for i in all_records(chunks) if i.record.locator == "memory/b.md"]
        self.assertEqual(kept[0].record.evidence_id, small.evidence_id)
        self.assertEqual(kept[0].record.content_hash, small.content_hash)

    def test_oversized_record_split(self):
        lines = [f"line {n:04} of a long session record\n" for n in range(1, 401)]
        text = "".join(lines)
        big = record(text, locator="session-9", source="claude_code", trust="transcript")
        cfg = config(600)
        chunks, report = run([big], cfg)

        budget = cfg.limits.max_input_tokens - ALLOWANCE
        parts = all_records(chunks)
        self.assertEqual(report.split_records, 1)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(part.record.content for part in parts), text)
        expected_start = 1
        for part in parts:
            content = part.record.content
            self.assertTrue(content.endswith("\n"))
            self.assertEqual(part.part_of, big.evidence_id)
            self.assertEqual(part.record.start, expected_start)
            self.assertEqual(part.record.end, expected_start + content.count("\n") - 1)
            self.assertEqual(content, "".join(lines[part.record.start - 1 : part.record.end]))
            self.assertEqual(
                part.record,
                record(content, "session-9", "claude_code", "transcript", part.record.start, part.record.end),
            )
            expected_start = part.record.end + 1
        self.assertEqual(expected_start, 401)
        self.assertEqual(len({part.record.evidence_id for part in parts}), len(parts))
        for chunk in chunks:
            self.assertLessEqual(chunk.tokens, budget)

    def test_split_keeps_source_line_numbers(self):
        text = "".join(f"row {n}\n" for n in range(300))
        big = record(text, locator="docs/big.md", source="documents", trust="approved_spec", start=101, end=400)
        chunks, _ = run([big], config(400))
        parts = all_records(chunks)
        self.assertEqual(parts[0].record.start, 101)
        self.assertEqual(parts[-1].record.end, 400)
        self.assertEqual("".join(part.record.content for part in parts), text)

    def test_one_long_line_is_split(self):
        text = "".join(chr(ord("a") + n % 26) + str(n) for n in range(2000))
        cfg = config(400)
        chunks, report = run([record(text)], cfg)
        parts = all_records(chunks)
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(part.record.content for part in parts), text)
        self.assertEqual({(part.record.start, part.record.end) for part in parts}, {(1, 1)})
        for chunk in chunks:
            self.assertLessEqual(chunk.tokens, cfg.limits.max_input_tokens - ALLOWANCE)

    def test_exclusions_reported_without_values(self):
        key = api_key()
        secret_record = record("The deploy key is " + key + "\n", locator="memory/deploy.md")
        env_record = record(pass_line(pass_value()) + "\n", locator="config/.env", source="documents")
        clean = record("A clean fact.\n", locator="memory/clean.md")

        chunks, report = run([secret_record, env_record, clean], strict=True)

        self.assertEqual([i.record.evidence_id for i in all_records(chunks)], [clean.evidence_id])
        by_reason = {item.reason: item for item in report.excluded}
        self.assertEqual(set(by_reason), {prep.REASON_RESTRICTED, prep.REASON_SECRET})
        self.assertEqual(by_reason[prep.REASON_SECRET].evidence_id, secret_record.evidence_id)
        self.assertEqual(by_reason[prep.REASON_SECRET].locator, "memory/deploy.md")
        self.assertEqual(by_reason[prep.REASON_SECRET].kinds, ("api-key",))
        self.assertEqual(by_reason[prep.REASON_RESTRICTED].locator, "config/.env")
        self.assertEqual(report.redactions, 0)
        self.assertTrue(report.strict)

        for text in (json.dumps(report.to_dict()), repr(report), json.dumps([c.to_dict() for c in chunks])):
            self.assertNotIn(key, text)
            self.assertNotIn(key[-12:], text)
            self.assertNotIn(pass_value(), text)

        # Without strict mode, the record stays with clean text. The restricted file is still excluded.
        chunks, report = run([secret_record, env_record, clean])
        self.assertEqual([item.reason for item in report.excluded], [prep.REASON_RESTRICTED])
        self.assertEqual(report.redactions, 1)
        self.assertNotIn(key, json.dumps([c.to_dict() for c in chunks]) + json.dumps(report.to_dict()))

    def test_filter_off_still_excludes_restricted_file(self):
        env_record = record("NAME=value\n", locator=".env", source="documents")
        plain = record("A fact.\n")
        chunks, report = run([env_record, plain], config(filter_secrets=False), strict=True)
        self.assertFalse(report.filter_secrets)
        self.assertEqual([item.reason for item in report.excluded], [prep.REASON_RESTRICTED])
        self.assertEqual([i.record.evidence_id for i in all_records(chunks)], [plain.evidence_id])

    def test_no_records(self):
        chunks, report = run([])
        self.assertEqual(chunks, [])
        self.assertEqual((report.records_in, report.records_out, report.chunks), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
