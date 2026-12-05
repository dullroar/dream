"""Tests for the path and symlink checks.

Run me when: I change src/dream/pathsafe.py.
"""
import os
import tempfile
import unittest
from pathlib import Path

from dream import pathsafe
from dream.errors import DreamError


def _can_symlink():
    """Return true when this platform and this user can make a symlink."""
    if not hasattr(os, "symlink"):
        return False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        try:
            os.symlink(os.path.join(tmp, "target"), os.path.join(tmp, "link"))
        except (OSError, NotImplementedError):
            return False
    return True


needs_symlink = unittest.skipUnless(_can_symlink(), "os.symlink is not permitted on this platform")


class PathSafeTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()

    def write(self, relative, data=b"text\n", base=None):
        path = (base or self.root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def walk(self, subdir=".", **options):
        """Return the yielded paths (relative, POSIX form) and the skipped entries."""
        skipped = []
        files = [
            path.relative_to(self.root).as_posix()
            for path in pathsafe.walk_text_files(self.root, subdir, skipped=skipped, **options)
        ]
        return files, skipped

    # resolve_inside

    def test_resolve_returns_real_path(self):
        target = self.write("memory/a.md")
        self.assertEqual(pathsafe.resolve_inside(self.root, "memory/a.md"), target)
        self.assertEqual(pathsafe.resolve_inside(self.root, Path("memory") / "a.md"), target)
        self.assertEqual(pathsafe.resolve_inside(self.root, "."), self.root)

    def test_resolve_accepts_path_that_does_not_exist(self):
        self.assertEqual(pathsafe.resolve_inside(self.root, "memory/new.md"), self.root / "memory" / "new.md")

    def test_traversal_rejected(self):
        self.write("secret.txt", base=self.outside)
        self.write("memory/a.md")
        for relative in (
            "..",
            "../outside/secret.txt",
            "memory/../../outside/secret.txt",
            "memory/../a.md",
            "memory\\..\\..\\outside\\secret.txt",
            "memory/..",
        ):
            with self.subTest(relative=relative):
                with self.assertRaises(DreamError):
                    pathsafe.resolve_inside(self.root, relative)
        # Two dots in a file name are not a `..` part.
        self.assertEqual(pathsafe.resolve_inside(self.root, "memory/a..md"), self.root / "memory" / "a..md")

    def test_absolute_path_rejected(self):
        inside = self.write("memory/a.md")
        for relative in (
            str(inside),
            str(self.outside / "secret.txt"),
            inside,
            "/etc/hosts",
            "\\server\\share\\file.txt",
            "\\\\server\\share\\file.txt",
            "C:\\Windows\\win.ini",
            "C:/Windows/win.ini",
            "C:relative.txt",
        ):
            with self.subTest(relative=relative):
                with self.assertRaises(DreamError):
                    pathsafe.resolve_inside(self.root, relative)

    def test_empty_and_nul_rejected(self):
        for relative in ("", "a\x00b"):
            with self.subTest(relative=relative):
                with self.assertRaises(DreamError):
                    pathsafe.resolve_inside(self.root, relative)

    def test_root_must_be_directory(self):
        with self.assertRaises(DreamError):
            pathsafe.resolve_inside(self.tmp / "absent", "a.md")
        with self.assertRaises(DreamError):
            list(pathsafe.walk_text_files(self.tmp / "absent", "."))

    @needs_symlink
    def test_symlink_escape_rejected(self):
        self.write("secret.txt", base=self.outside)
        os.symlink(self.outside, self.root / "link_dir", target_is_directory=True)
        os.symlink(self.outside / "secret.txt", self.root / "link_file")
        os.symlink(self.outside / "absent.txt", self.root / "link_absent")
        for relative in ("link_dir", "link_dir/secret.txt", "link_dir/new.txt", "link_file", "link_absent"):
            with self.subTest(relative=relative):
                with self.assertRaises(DreamError):
                    pathsafe.resolve_inside(self.root, relative)
        # A symlink that stays inside the root is permitted. The result is the real path.
        target = self.write("memory/a.md")
        os.symlink(target, self.root / "link_inside")
        self.assertEqual(pathsafe.resolve_inside(self.root, "link_inside"), target)
        # The walk does not start in a directory outside the root.
        with self.assertRaises(DreamError):
            list(pathsafe.walk_text_files(self.root, "link_dir"))

    @needs_symlink
    def test_root_can_be_symlink(self):
        target = self.write("memory/a.md")
        alias = self.tmp / "alias"
        os.symlink(self.root, alias, target_is_directory=True)
        self.assertEqual(pathsafe.resolve_inside(alias, "memory/a.md"), target)
        self.assertEqual(list(pathsafe.walk_text_files(alias, "memory")), [target])

    # is_text_file

    def test_is_text_file(self):
        text = self.write("a.md", b"line\n" * 10)
        self.assertTrue(pathsafe.is_text_file(text, 1000))
        self.assertTrue(pathsafe.is_text_file(text, 50))
        self.assertFalse(pathsafe.is_text_file(text, 49))
        self.assertTrue(pathsafe.is_text_file(self.write("empty.md", b""), 0))
        self.assertFalse(pathsafe.is_text_file(self.write("b.bin", b"abc\x00def"), 1000))
        # Only the first 8192 bytes are examined.
        late = self.write("late.bin", b"a" * pathsafe.SNIFF_BYTES + b"\x00")
        self.assertTrue(pathsafe.is_text_file(late, 100000))
        edge = self.write("edge.bin", b"a" * (pathsafe.SNIFF_BYTES - 1) + b"\x00")
        self.assertFalse(pathsafe.is_text_file(edge, 100000))
        self.assertFalse(pathsafe.is_text_file(self.root, 1000))
        self.assertFalse(pathsafe.is_text_file(self.root / "absent.md", 1000))

    # is_skipped_dir

    def test_is_skipped_dir(self):
        names = (".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "vendor", ".tox", ".mypy_cache")
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(pathsafe.is_skipped_dir(name))
        self.assertTrue(pathsafe.is_skipped_dir("Node_Modules"))
        for name in ("memory", "src", "docs", ".github", "vendors", "git", ""):
            with self.subTest(name=name):
                self.assertFalse(pathsafe.is_skipped_dir(name))

    # walk_text_files

    def test_walk_sorted_and_nested(self):
        for relative in ("memory/b.md", "memory/a.md", "memory/sub/deep/c.md", "memory/sub/AGENTS.md", "other/x.md"):
            self.write(relative)
        files, skipped = self.walk("memory")
        self.assertEqual(files, ["memory/a.md", "memory/b.md", "memory/sub/AGENTS.md", "memory/sub/deep/c.md"])
        self.assertEqual(skipped, [])
        files, skipped = self.walk()
        self.assertEqual(len(files), 5)
        self.assertEqual(files[-1], "other/x.md")

    def test_walk_absent_subdir(self):
        self.assertEqual(self.walk("memory"), ([], []))

    def test_walk_returns_skipped_list(self):
        self.write("memory/a.md")
        self.write("memory/b.bin", b"\x00")
        walker = pathsafe.walk_text_files(self.root, "memory")
        files = []
        while True:
            try:
                files.append(next(walker))
            except StopIteration as stop:
                result = stop.value
                break
        self.assertEqual(files, [self.root / "memory" / "a.md"])
        self.assertEqual(result, [pathsafe.Skipped("memory/b.bin", pathsafe.REASON_BINARY)])

    def test_binary_file_skipped(self):
        self.write("memory/a.md")
        self.write("memory/image.png", b"\x89PNG\r\n\x00\x00data")
        self.write("memory/large.md", b"a" * 2000)
        files, skipped = self.walk("memory", limit_bytes=1000)
        self.assertEqual(files, ["memory/a.md"])
        self.assertEqual(
            skipped,
            [
                pathsafe.Skipped("memory/image.png", pathsafe.REASON_BINARY),
                pathsafe.Skipped("memory/large.md", pathsafe.REASON_TOO_LARGE),
            ],
        )
        self.assertFalse(pathsafe.is_text_file(self.root / "memory" / "image.png", 1000))
        self.assertFalse(pathsafe.is_text_file(self.root / "memory" / "large.md", 1000))

    def test_ignored_and_vendor_skipped(self):
        self.write("docs/guide.md")
        self.write("docs/vendor/lib/readme.md")
        self.write("docs/keep/vendor.md")
        skipped_dirs = (".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "vendor", ".tox", ".mypy_cache")
        for name in skipped_dirs:
            self.write(f"{name}/inner/file.md")
        files, skipped = self.walk()
        self.assertEqual(files, ["docs/guide.md", "docs/keep/vendor.md"])
        expected = sorted(skipped_dirs) + ["docs/vendor"]
        self.assertEqual(sorted(entry.path for entry in skipped), sorted(expected))
        self.assertEqual({entry.reason for entry in skipped}, {pathsafe.REASON_SKIPPED_DIR})

    @needs_symlink
    def test_walk_symlinks(self):
        self.write("secret.txt", base=self.outside)
        self.write("memory/a.md")
        self.write("other/b.md")
        self.write(".git/config")
        memory = self.root / "memory"
        os.symlink(self.outside, memory / "dir_out", target_is_directory=True)
        os.symlink(self.root / "other", memory / "dir_in", target_is_directory=True)
        os.symlink(self.outside / "secret.txt", memory / "file_out")
        os.symlink(self.root / "other" / "b.md", memory / "file_in")
        os.symlink(self.root / ".git" / "config", memory / "file_git")
        os.symlink(self.root / "absent.md", memory / "file_broken")
        files, skipped = self.walk("memory")
        self.assertEqual(files, ["memory/a.md", "memory/file_in"])
        self.assertEqual(
            skipped,
            [
                pathsafe.Skipped("memory/dir_in", pathsafe.REASON_SYMLINK_DIR),
                pathsafe.Skipped("memory/dir_out", pathsafe.REASON_SYMLINK_DIR),
                pathsafe.Skipped("memory/file_broken", pathsafe.REASON_NOT_REGULAR),
                pathsafe.Skipped("memory/file_git", pathsafe.REASON_SKIPPED_DIR),
                pathsafe.Skipped("memory/file_out", pathsafe.REASON_SYMLINK_OUTSIDE),
            ],
        )


if __name__ == "__main__":
    unittest.main()
