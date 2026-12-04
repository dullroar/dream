"""Tests for scripts/install.sh and scripts/uninstall.sh.

The tests set HOME to a temporary directory and use --no-venv, so they need no network.
They never touch the real home. The scripts are for POSIX systems; the tests skip on Windows.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INSTALL = REPO / "scripts" / "install.sh"
UNINSTALL = REPO / "scripts" / "uninstall.sh"
MARKER = "dream-installer-marker v1"
SKILLS = ("dream", "dream-now", "dream-kickoff")
LAUNCHERS = ("dream", "dream-now")
SCHEDULER_TOOLS = ("crontab", "systemctl", "at", "batch", "launchctl", "schtasks")


def tree(root: Path) -> dict[str, tuple[str, str]]:
    """Map each path below root to its kind and the hash of its content."""
    result: dict[str, tuple[str, str]] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ("link", os.readlink(path))
        elif path.is_dir():
            result[rel] = ("dir", "")
        else:
            result[rel] = ("file", hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def git_status(path: Path) -> str:
    return subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=path, capture_output=True, text=True, check=True,
    ).stdout


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "the installer is a POSIX shell script")
class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.fakebin = self.tmp / "fakebin"
        self.fakebin.mkdir()
        self.calls = self.tmp / "scheduler-calls.log"
        for tool in SCHEDULER_TOOLS:
            script = self.fakebin / tool
            script.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{self.calls}"\n', encoding="utf-8")
            script.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DREAM_", "XDG_")) and k != "PYTHONPATH"}
        env["HOME"] = str(self.home)
        env["PATH"] = f"{self.fakebin}{os.pathsep}{env.get('PATH', '')}"
        return env

    def run_script(self, script: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(script), *args], cwd=cwd or self.tmp, env=self.env(),
            capture_output=True, text=True, timeout=120,
        )

    def install(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return self.run_script(INSTALL, "--no-venv", *args, cwd=cwd)

    def skill_dirs(self, prefix: str = "") -> list[Path]:
        roots = (self.home / ".claude" / "skills", self.home / ".agents" / "skills")
        return [root / f"{prefix}{name}" for root in roots for name in SKILLS]

    def test_install_twice_gives_same_result(self) -> None:
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        after_first = tree(self.home)
        second = self.install()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(after_first, tree(self.home))
        for path in self.skill_dirs():
            text = (path / "SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(text.count(MARKER), 1, path)
        for name in LAUNCHERS:
            self.assertTrue((self.home / ".local" / "bin" / name).is_file())

    def test_existing_foreign_skill_kept_and_reported(self) -> None:
        foreign = self.home / ".claude" / "skills" / "dream"
        foreign.mkdir(parents=True)
        (foreign / "SKILL.md").write_text("---\nname: dream\ndescription: other\n---\nmine\n", encoding="utf-8")
        before = tree(foreign)
        result = self.install()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("conflict", result.stdout)
        self.assertIn(str(foreign), result.stdout)
        self.assertEqual(before, tree(foreign))
        # The other files are installed.
        for path in self.skill_dirs():
            if path != foreign:
                self.assertIn(MARKER, (path / "SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue((self.home / ".local" / "bin" / "dream").is_file())

    def test_foreign_launcher_kept_and_reported(self) -> None:
        bindir = self.home / ".local" / "bin"
        bindir.mkdir(parents=True)
        (bindir / "dream").write_text("#!/bin/sh\necho other\n", encoding="utf-8")
        result = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertIn("conflict", result.stdout)
        self.assertEqual((bindir / "dream").read_text(encoding="utf-8"), "#!/bin/sh\necho other\n")
        self.assertIn(MARKER, (bindir / "dream-now").read_text(encoding="utf-8"))

    def test_alternative_name_option(self) -> None:
        foreign = self.home / ".claude" / "skills" / "dream"
        foreign.mkdir(parents=True)
        (foreign / "SKILL.md").write_text("foreign\n", encoding="utf-8")
        result = self.install("--name-prefix", "repo-")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((foreign / "SKILL.md").read_text(encoding="utf-8"), "foreign\n")
        for path, name in zip(self.skill_dirs("repo-"), SKILLS * 2):
            text = (path / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn(MARKER, text)
            self.assertIn(f"\nname: repo-{name}\n", text)
            self.assertTrue(text.startswith("---\n"))
        bad = self.install("--name-prefix", "../x")
        self.assertEqual(bad.returncode, 2)

    def test_uninstall_removes_only_our_files(self) -> None:
        foreign = self.home / ".agents" / "skills" / "other-skill"
        foreign.mkdir(parents=True)
        (foreign / "SKILL.md").write_text("---\nname: other-skill\n---\n", encoding="utf-8")
        bindir = self.home / ".local" / "bin"
        bindir.mkdir(parents=True)
        (bindir / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
        config = self.home / ".config" / "dream"
        config.mkdir(parents=True)
        (config / "config.toml").write_text("# synthetic\n", encoding="utf-8")
        venv = self.home / ".local" / "share" / "dream" / "venv"
        venv.mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("home = /nowhere\n", encoding="utf-8")

        self.assertEqual(self.install().returncode, 0)
        result = self.run_script(UNINSTALL)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for path in self.skill_dirs():
            self.assertFalse(path.exists(), path)
        for name in LAUNCHERS:
            self.assertFalse((bindir / name).exists())
        self.assertFalse(venv.exists())
        self.assertTrue((foreign / "SKILL.md").is_file())
        self.assertTrue((bindir / "tool").is_file())
        self.assertTrue((config / "config.toml").is_file())
        self.assertIn(str(config), result.stdout)
        self.assertIn(str(self.home / ".local" / "state" / "dream"), result.stdout)

    def test_no_scheduler_entry_made(self) -> None:
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.run_script(UNINSTALL).returncode, 0)
        self.assertEqual(self.install().returncode, 0)
        self.assertFalse(self.calls.exists(), "a scheduler tool was called")
        for rel in tree(self.home):
            lowered = rel.lower()
            for word in ("cron", "systemd", "launchagents", "launchdaemons"):
                self.assertNotIn(word, lowered, rel)

    def test_files_are_copies_not_links(self) -> None:
        self.assertEqual(self.install().returncode, 0)
        paths = [p for d in self.skill_dirs() for p in [d, *d.rglob("*")]]
        paths += [self.home / ".local" / "bin" / name for name in LAUNCHERS]
        self.assertTrue(paths)
        for path in paths:
            self.assertFalse(path.is_symlink(), path)
            self.assertTrue(path.exists(), path)
        for path, name in zip(self.skill_dirs(), SKILLS * 2):
            installed = (path / "SKILL.md").stat()
            source = (REPO / "skills" / name / "SKILL.md").stat()
            self.assertNotEqual((installed.st_dev, installed.st_ino), (source.st_dev, source.st_ino))

    def test_target_repository_not_changed(self) -> None:
        target = self.tmp / "target"
        target.mkdir()
        subprocess.run(["git", "init", "-q", str(target)], check=True)
        (target / "memory").mkdir()
        (target / "memory" / "fact.md").write_text("---\ngist: synthetic\n---\n", encoding="utf-8")
        before_target = (tree(target), git_status(target))
        before_repo = git_status(REPO)
        result = self.install(cwd=target)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.run_script(UNINSTALL, cwd=target).returncode, 0)
        self.assertEqual(before_target, (tree(target), git_status(target)))
        self.assertEqual(before_repo, git_status(REPO))

    def test_dry_run_writes_nothing(self) -> None:
        result = self.install("--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("would:", result.stdout)
        self.assertEqual(tree(self.home), {})
        venv_run = self.run_script(INSTALL, "--dry-run")
        self.assertEqual(venv_run.returncode, 0, venv_run.stdout + venv_run.stderr)
        self.assertIn("venv", venv_run.stdout)
        self.assertEqual(tree(self.home), {})
        self.assertEqual(self.install().returncode, 0)
        before = tree(self.home)
        removal = self.run_script(UNINSTALL, "--dry-run")
        self.assertEqual(removal.returncode, 0)
        self.assertEqual(before, tree(self.home))

    def test_launcher_runs_the_tool(self) -> None:
        self.assertEqual(self.install().returncode, 0)
        for name in LAUNCHERS:
            result = subprocess.run(
                [str(self.home / ".local" / "bin" / name), "--help"], cwd=self.tmp, env=self.env(),
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
