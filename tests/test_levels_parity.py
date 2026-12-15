"""Parity of the full test level with the hosted tests workflow.

Run me when: you change test-levels.toml or .github/workflows/tests.yml.

The test uses the standard library only. It does not import runner code.
It reads the `run:` commands of the workflow and the commands of
`[levels.full]`, and compares them after these known differences:

1. The workflow sets `PYTHONPATH` in an `env:` block. The level command has
   the same variable as a prefix.
2. The workflow calls `python`. The level command calls `python3`
   (`python` can be missing on a Linux host).
3. The shell quotes of an argument can differ. The comparison uses the
   arguments after shell splitting.
"""
import re
import shlex
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DECLARATION = ROOT / "test-levels.toml"


def normalize(command, env=None):
    """Return (sorted env pairs, argument tuple) for one command."""
    tokens = shlex.split(command)
    pairs = dict(env or {})
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        key, _, value = tokens.pop(0).partition("=")
        pairs[key] = value
    if tokens and tokens[0] == "python":  # known difference 2
        tokens[0] = "python3"
    return tuple(sorted(pairs.items())), tuple(tokens)


def workflow_commands(text):
    """Return the normalized `run:` commands of a workflow file.

    This is a line reader for the simple layout of tests.yml: one `env:` block
    of `KEY: value` lines and single-line `run:` values.
    """
    env = {}
    in_env = False
    env_indent = 0
    commands = []
    for line in text.splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if in_env and stripped and indent <= env_indent:
            in_env = False
        if stripped == "env:":
            in_env, env_indent = True, indent
            continue
        if in_env:
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", stripped)
            if match:
                env[match.group(1)] = match.group(2).strip("\"'")
            continue
        match = re.match(r"^(?:-\s+)?run:\s*(.+)$", stripped)
        if match:
            commands.append((match.group(1), env))
    return [normalize(command, env) for command, env in commands]


def level_commands(data):
    return [normalize(command) for command in data["levels"]["full"]["commands"]]


def differences(workflow, level):
    """Return the messages for each changed, new and removed command."""
    messages = []
    for command in workflow:
        if command not in level:
            messages.append(f"workflow command not in the full level: {command}")
    for command in level:
        if command not in workflow:
            messages.append(f"full level command not in the workflow: {command}")
    return messages


class LevelsParityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with DECLARATION.open("rb") as handle:
            cls.data = tomllib.load(handle)
        full = cls.data["levels"]["full"]
        cls.workflow_path = ROOT / full["ci_workflow"]
        cls.workflow_text = cls.workflow_path.read_text(encoding="utf-8")

    def test_declaration_keys(self):
        self.assertEqual(self.data["schema_version"], 1)
        self.assertEqual(list(self.data["levels"]), ["full"])
        self.assertNotIn("escalate", self.data)
        full = self.data["levels"]["full"]
        self.assertTrue(full["commands"])
        self.assertGreaterEqual(full["timeout_minutes"], 10)
        self.assertEqual(full["ids"], "unittest-verbose")

    def test_workflow_matches_full_level(self):
        workflow = workflow_commands(self.workflow_text)
        self.assertTrue(workflow)
        self.assertEqual(differences(workflow, level_commands(self.data)), [])

    def test_workflow_env_is_read(self):
        env, _ = workflow_commands(self.workflow_text)[0]
        self.assertIn(("PYTHONPATH", "src"), env)

    def test_changed_workflow_command_is_found(self):
        text = self.workflow_text.replace("test_dream_*.py", "test_other_*.py")
        self.assertNotEqual(text, self.workflow_text)
        found = differences(workflow_commands(text), level_commands(self.data))
        self.assertEqual(len(found), 2)

    def test_new_workflow_command_is_found(self):
        text = self.workflow_text.rstrip("\n") + "\n      - run: python3 extra.py\n"
        found = differences(workflow_commands(text), level_commands(self.data))
        self.assertEqual(len(found), 1)
        self.assertIn("extra.py", found[0])

    def test_removed_workflow_command_is_found(self):
        lines = [line for line in self.workflow_text.splitlines() if "run:" not in line]
        found = differences(workflow_commands("\n".join(lines)), level_commands(self.data))
        self.assertEqual(len(found), 1)
        self.assertIn("full level command not in the workflow", found[0])


if __name__ == "__main__":
    unittest.main()
