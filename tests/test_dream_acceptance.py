"""Check the acceptance record docs/acceptance.md. The last step of plan dream-v1 writes that record.

Run me when: I change docs/acceptance.md.

The record has one table row for each acceptance criterion A01 to A14 of docs/requirements.md
(section 12, in the order of the list). A row looks like this:

    | A01 | short text of the criterion | test:test_dream_x.SomeTests.test_name, file:docs/records/pilot.md |

Each evidence item is `test:<unittest name>` (the test must exist) or `file:<path>` (the file must
exist and must not be empty). A row without evidence fails. Do not weaken this test.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / "docs" / "acceptance.md"
CRITERIA = [f"A{number:02d}" for number in range(1, 15)]
ROW = re.compile(r"^\|\s*(A\d\d)\s*\|[^|]*\|([^|]*)\|\s*$")


def read_rows():
    rows = {}
    for line in RECORD.read_text(encoding="utf-8").splitlines():
        match = ROW.match(line)
        if match:
            rows[match.group(1)] = [item.strip() for item in match.group(2).split(",") if item.strip()]
    return rows


@unittest.skipUnless(RECORD.exists(), "docs/acceptance.md does not exist yet")
class AcceptanceRecordTests(unittest.TestCase):
    def test_every_criterion_has_a_row(self):
        self.assertEqual(sorted(read_rows()), CRITERIA)

    def test_every_row_has_evidence_that_exists(self):
        loader = unittest.TestLoader()
        for criterion, items in read_rows().items():
            self.assertTrue(items, f"{criterion} has no evidence")
            for item in items:
                kind, _, value = item.partition(":")
                if kind == "test":
                    suite = loader.loadTestsFromName(value)
                    self.assertFalse(loader.errors, f"{criterion}: test not found: {value}")
                    self.assertGreater(suite.countTestCases(), 0, f"{criterion}: no test in {value}")
                elif kind == "file":
                    path = ROOT / value
                    self.assertTrue(path.is_file() and path.stat().st_size > 0, f"{criterion}: {value}")
                else:
                    self.fail(f"{criterion}: unknown evidence item: {item}")


if __name__ == "__main__":
    unittest.main()
