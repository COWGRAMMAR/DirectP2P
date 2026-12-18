import os
import unittest
from pathlib import Path
from unittest import mock

from src import default_paths
from src.app import Application
from src.storage import open_storage
from src.transfer.receiver import Receiver


class DefaultPathsTests(unittest.TestCase):
    def test_windows_known_folder_is_preferred(self):
        with mock.patch.object(default_paths.sys, "platform", "win32"), mock.patch.object(
            default_paths, "_windows_downloads_dir", return_value=Path("D:/Downloads")
        ), mock.patch.object(
            default_paths, "_registry_downloads_dir", return_value=Path("E:/Downloads")
        ):
            self.assertEqual(default_paths.downloads_dir(), Path("D:/Downloads"))
            self.assertEqual(
                default_paths.default_receive_dir(), Path("D:/Downloads/DirectP2P")
            )

    def test_registry_fallback_when_known_folder_unavailable(self):
        with mock.patch.object(default_paths.sys, "platform", "win32"), mock.patch.object(
            default_paths, "_windows_downloads_dir", return_value=None
        ), mock.patch.object(
            default_paths, "_registry_downloads_dir", return_value=Path("E:/Downloads")
        ):
            self.assertEqual(default_paths.downloads_dir(), Path("E:/Downloads"))

    def test_final_fallback_is_home_downloads(self):
        platform = "temp-fallback"
        with mock.patch.object(default_paths.sys, "platform", platform):
            self.assertEqual(
                default_paths.downloads_dir(), Path.home() / "Downloads"
            )

    def test_application_default_uses_resolved_downloads(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite"
            with mock.patch.dict(os.environ, {"DIRECTP2P_RECEIVE_DIR": ""}), mock.patch(
                "src.app.default_receive_dir", return_value=Path("D:/Downloads/DirectP2P")
            ):
                app = Application(db)
                self.assertEqual(
                    app.get_receive_dir(), str(Path("D:/Downloads/DirectP2P"))
                )

    def test_receiver_default_uses_resolved_downloads(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite"
            storage = open_storage(db)
            try:
                with mock.patch.dict(
                    os.environ, {"DIRECTP2P_RECEIVE_DIR": ""}
                ), mock.patch(
                    "src.transfer.receiver.default_receive_dir",
                    return_value=Path("D:/Downloads/DirectP2P"),
                ):
                    receiver = Receiver(storage, device_id="device")
                    self.assertEqual(
                        receiver._base_dir, Path("D:/Downloads/DirectP2P")
                    )
            finally:
                storage.close()


if __name__ == "__main__":
    unittest.main()
