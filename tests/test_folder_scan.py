import os
import stat
import threading
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.transfer.folder_scan import (
    FolderScanCancelled,
    _check_relative_path,
    scan_folder,
)


def symlinks_supported():
    with tempfile.TemporaryDirectory() as probe:
        target = Path(probe) / "target"
        target.write_text("x")
        try:
            os.symlink(target, Path(probe) / "link")
        except (OSError, NotImplementedError):
            return False
    return True


class FolderScanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()

    def write(self, relative, data=b"x"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def require_symlinks(self):
        if not symlinks_supported():
            self.skipTest("symlinks not permitted on this platform")

    def relative_files(self, scan):
        return [entry.relative_path for entry in scan.files]

    def test_cancel_event_before_scan_raises(self):
        self.write("a.txt")
        event = threading.Event()
        event.set()
        with self.assertRaises(FolderScanCancelled):
            scan_folder(self.root, cancel_event=event)

    def test_cancel_event_during_walk_raises(self):
        for index in range(20):
            self.write("dir{}/file{}.txt".format(index, index))
        event = mock.Mock()
        event.is_set.side_effect = [False, False, True]
        with self.assertRaises(FolderScanCancelled):
            scan_folder(self.root, cancel_event=event)

    def test_single_file(self):
        path = self.write("a.txt", b"aaa")
        scan = scan_folder(self.root)

        self.assertEqual(scan.root_name, "root")
        self.assertEqual(self.relative_files(scan), ["a.txt"])
        self.assertEqual(scan.files[0].path, path)
        self.assertEqual(scan.directories, ())
        self.assertEqual(scan.file_count, 1)
        self.assertEqual(scan.directory_count, 0)
        self.assertEqual(scan.skipped_symlinks, 0)

    def test_multiple_subfolders(self):
        self.write("one/first.txt")
        self.write("two/second.txt")
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["one/first.txt", "two/second.txt"])
        self.assertEqual(scan.directories, ())

    def test_nested_folder(self):
        self.write("x/y/z.txt")
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["x/y/z.txt"])
        self.assertEqual(scan.directories, ())

    def test_empty_folder(self):
        scan = scan_folder(self.root)

        self.assertEqual(scan.files, ())
        self.assertEqual(scan.directories, ())
        self.assertEqual(scan.file_count, 0)
        self.assertEqual(scan.directory_count, 0)

    def test_empty_subfolder_is_listed(self):
        (self.root / "empty").mkdir()
        scan = scan_folder(self.root)

        self.assertEqual(scan.files, ())
        self.assertEqual(scan.directories, ("empty",))

    def test_empty_folder_inside_folder(self):
        self.write("filled/f.txt")
        (self.root / "empty").mkdir()
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["filled/f.txt"])
        self.assertEqual(scan.directories, ("empty",))

    def test_nested_empty_folders_are_all_listed(self):
        (self.root / "outer" / "inner").mkdir(parents=True)
        scan = scan_folder(self.root)

        self.assertEqual(scan.directories, ("outer", "outer/inner"))

    def test_same_name_in_different_directories(self):
        self.write("a/same.txt")
        self.write("b/same.txt")
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["a/same.txt", "b/same.txt"])

    def test_directories_exclude_file_ancestors(self):
        self.write("parent/child/file.txt")
        (self.root / "sibling").mkdir()
        scan = scan_folder(self.root)

        self.assertEqual(scan.directories, ("sibling",))

    def test_order_is_deterministic(self):
        for name in ("c.txt", "a.txt", "b.txt"):
            self.write(name)
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["a.txt", "b.txt", "c.txt"])

    def test_relative_paths_use_posix_separator(self):
        self.write("sub/file.txt")
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["sub/file.txt"])
        self.assertNotIn("\\", scan.files[0].relative_path)

    def test_symlink_to_file_is_skipped(self):
        self.require_symlinks()
        real = self.write("real.txt", b"real")
        os.symlink(real, self.root / "link.txt")
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["real.txt"])
        self.assertEqual(scan.skipped_symlinks, 1)

    def test_symlink_to_directory_is_skipped(self):
        self.require_symlinks()
        sub = self.root / "sub"
        sub.mkdir()
        (sub / "f.txt").write_bytes(b"x")
        os.symlink(sub, self.root / "linkdir", target_is_directory=True)
        scan = scan_folder(self.root)

        self.assertEqual(self.relative_files(scan), ["sub/f.txt"])
        self.assertEqual(scan.directories, ())
        self.assertEqual(scan.skipped_symlinks, 1)

    def test_symlink_cycle_terminates(self):
        self.require_symlinks()
        os.symlink(self.root, self.root / "loop", target_is_directory=True)
        scan = scan_folder(self.root)

        self.assertEqual(scan.files, ())
        self.assertEqual(scan.directories, ())
        self.assertEqual(scan.skipped_symlinks, 1)

    def test_skipped_symlinks_counts_files_and_directories(self):
        self.require_symlinks()
        real = self.write("real.txt", b"real")
        sub = self.root / "sub"
        sub.mkdir()
        os.symlink(real, self.root / "file-link.txt")
        os.symlink(sub, self.root / "dir-link", target_is_directory=True)
        scan = scan_folder(self.root)

        self.assertEqual(scan.skipped_symlinks, 2)

    def test_missing_root_is_rejected(self):
        with self.assertRaises(ValueError):
            scan_folder(self.base / "missing")

    def test_file_root_is_rejected(self):
        path = self.base / "file.txt"
        path.write_bytes(b"x")
        with self.assertRaises(ValueError):
            scan_folder(path)

    def test_symlink_root_is_rejected(self):
        self.require_symlinks()
        link = self.base / "root-link"
        os.symlink(self.root, link, target_is_directory=True)
        with self.assertRaises(ValueError):
            scan_folder(link)

    def test_special_file_is_skipped(self):
        special = self.root / "pipe"
        special.write_bytes(b"")
        real_lstat = os.lstat

        def fake_lstat(path):
            if Path(path) == special:
                return os.stat_result((stat.S_IFIFO, 0, 0, 0, 0, 0, 0, 0, 0, 0))
            return real_lstat(path)

        with mock.patch("src.transfer.folder_scan.os.lstat", side_effect=fake_lstat):
            scan = scan_folder(self.root)

        self.assertEqual(scan.files, ())

    def test_unreadable_directory_raises(self):
        blocked = self.root / "blocked"
        blocked.mkdir()
        real_scandir = os.scandir

        def fake_scandir(path):
            if Path(path) == blocked:
                raise PermissionError("denied")
            return real_scandir(path)

        with mock.patch("os.scandir", side_effect=fake_scandir):
            with self.assertRaises(PermissionError):
                scan_folder(self.root)


class PathRuleTests(unittest.TestCase):
    def assert_rejected(self, relative):
        with self.assertRaises(ValueError):
            _check_relative_path(relative)

    def test_reserved_windows_names_rejected(self):
        for name in ("CON", "con.txt", "NUL", "COM1", "LPT9", "aux.tar.gz"):
            self.assert_rejected(name)

    def test_forbidden_characters_rejected(self):
        for name in ("a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b"):
            self.assert_rejected(name)

    def test_trailing_dot_or_space_rejected(self):
        self.assert_rejected("a.")
        self.assert_rejected("a ")

    def test_component_length_limit(self):
        self.assert_rejected("a" * 256)

    def test_total_path_length_limit(self):
        self.assert_rejected("/".join(["a" * 255] * 5))

    def test_empty_segment_rejected(self):
        self.assert_rejected("a//b")

    def test_valid_unicode_path_accepted(self):
        _check_relative_path("folder/naïve 文件.txt")


if __name__ == "__main__":
    unittest.main()
