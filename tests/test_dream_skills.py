"""Tests for the two product skills in `skills/`.

The skills are thin. They start the `dream` command and explain its output.
They have no pipeline logic, and they never tell the agent to wait for a batch or to poll it.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "skills"
SKILL_NAMES = ("dream", "dream-now")
MAX_LINES = 60

# The front-matter keys that all three agents accept (docs/research/harnesses.md).
ALLOWED_KEYS = {"name", "description"}

FENCE = re.compile(r"^\s*(```|~~~)")
NEGATION = re.compile(r"\b(not|never|no)\b", re.IGNORECASE)
POLLING_WORDS = re.compile(
    r"\b(poll\w*|wait\w*|sleep\w*|loop\w*|retry|retries|repeatedly|every \d+|until the batch)\b",
    re.IGNORECASE,
)


def read_skill(name: str) -> str:
    return (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8")


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Return the front-matter keys and the body. Raise ValueError for a bad front matter."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("the file does not start with '---'")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ValueError("the front matter has no closing '---'") from None
    keys: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if match is None:
            raise ValueError(f"the front-matter line is not 'key: value': {line!r}")
        key, value = match.group(1), match.group(2).strip()
        if key in keys:
            raise ValueError(f"the key {key!r} occurs two times")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        keys[key] = value
    return keys, "\n".join(lines[end + 1 :])


def code_block_lines(text: str) -> list[str]:
    """Return the non-empty lines inside the fenced code blocks."""
    result: list[str] = []
    inside = False
    for line in text.splitlines():
        if FENCE.match(line):
            inside = not inside
            continue
        if inside and line.strip():
            result.append(line.strip())
    return result


def sentences(text: str) -> list[str]:
    flat = " ".join(line.strip() for line in text.splitlines())
    return [part for part in re.split(r"(?<=[.!?])\s+", flat) if part]


class SkillTests(unittest.TestCase):
    def test_both_skills_exist(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                path = SKILLS_DIR / name / "SKILL.md"
                self.assertTrue(path.is_file(), f"missing {path}")
                self.assertTrue(read_skill(name).strip())

    def test_front_matter_is_valid(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                keys, body = split_front_matter(read_skill(name))
                self.assertEqual(set(keys), ALLOWED_KEYS)
                self.assertEqual(keys["name"], name)
                self.assertGreaterEqual(len(keys["description"]), 20)
                self.assertLessEqual(len(keys["description"]), 1024)
                self.assertNotIn(":", keys["description"])
                self.assertTrue(body.strip())

    def test_skill_only_calls_the_cli(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                _, body = split_front_matter(read_skill(name))
                commands = code_block_lines(body)
                self.assertTrue(commands, "the skill has no command in a code block")
                for command in commands:
                    first = command.split()[0]
                    self.assertIn(first, {"dream", "dream-now"}, f"not a dream command: {command!r}")
                    self.assertNotRegex(command, r"[|;&<>`$]", f"shell syntax in {command!r}")

    def test_skill_is_short(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                self.assertLess(len(read_skill(name).splitlines()), MAX_LINES)

    def test_no_polling_instruction(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                _, body = split_front_matter(read_skill(name))
                for sentence in sentences(body):
                    if POLLING_WORDS.search(sentence):
                        self.assertRegex(
                            sentence, NEGATION, f"the sentence tells the agent to wait or poll: {sentence!r}"
                        )
                self.assertRegex(body, r"(?i)do not poll")

    def test_dangerous_commands_need_a_user_request(self) -> None:
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                _, body = split_front_matter(read_skill(name))
                commands = code_block_lines(body)
                for command in commands:
                    self.assertNotRegex(command, r"^dream (apply|authorize|purge)\b")
                self.assertIn("Do not run `dream apply` or `dream authorize` unless the user asks", body)
                self.assertIn("Do not edit the files of the report by hand", body)

    def test_skills_name_the_follow_up_commands(self) -> None:
        dream_commands = code_block_lines(split_front_matter(read_skill("dream"))[1])
        for command in ("dream", "dream status", "dream collect", "dream review"):
            self.assertIn(command, dream_commands)
        now_commands = code_block_lines(split_front_matter(read_skill("dream-now"))[1])
        self.assertEqual(now_commands, ["dream-now", "dream review"])

    def test_helpers_find_bad_front_matter(self) -> None:
        with self.assertRaises(ValueError):
            split_front_matter("name: dream\n")
        with self.assertRaises(ValueError):
            split_front_matter("---\nname: dream\n")
        with self.assertRaises(ValueError):
            split_front_matter("---\nname dream\n---\nbody\n")
        bad_body = "```sh\nsleep 60\n```\nWait until the batch is done.\n"
        self.assertEqual(code_block_lines(bad_body), ["sleep 60"])
        flagged = [s for s in sentences(bad_body) if POLLING_WORDS.search(s) and not NEGATION.search(s)]
        self.assertTrue(flagged)


if __name__ == "__main__":
    unittest.main()
