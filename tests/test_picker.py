import os
import unittest
from unittest import mock

from src import picker


class HeadlessPickerTests(unittest.TestCase):
    def test_pick_directory_rejects_headless(self):
        with (
            mock.patch.object(picker.os, "name", "posix"),
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            with self.assertRaisesRegex(RuntimeError, "type the path directly"):
                picker.pick_directory()

    def test_pick_files_rejects_headless(self):
        with (
            mock.patch.object(picker.os, "name", "posix"),
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            with self.assertRaisesRegex(RuntimeError, "type the path directly"):
                picker.pick_files()

    def test_pick_directory_allowed_with_display(self):
        with (
            mock.patch.object(picker.os, "name", "posix"),
            mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            mock.patch("tkinter.Tk") as tk,
        ):
            tk.return_value.withdraw.side_effect = RuntimeError("stop before dialog")
            with self.assertRaisesRegex(RuntimeError, "stop before dialog"):
                picker.pick_directory()


if __name__ == "__main__":
    unittest.main()
