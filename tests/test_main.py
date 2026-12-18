import io
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.app import BusyError
from src.cli import run_cli
from src.main import create_application, default_db_path


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class FakeDiscovery:
    def __init__(self):
        self.peers = {}
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class FakeApp:
    def __init__(self, devices=None):
        self.devices = devices or []
        self.sent = []
        self.sent_folders = []
        self.history_limits = []
        self.accepted = 0
        self.rejected = 0
        self.shutdown_called = False
        self.callback = None

    def get_devices(self):
        return list(self.devices)

    def send_files(self, device_id, paths):
        self.sent.append((device_id, list(paths)))

    def send_paths(self, device_id, paths):
        self.sent.append((device_id, list(paths)))

    def send_folder(self, device_id, root):
        self.sent_folders.append((device_id, root))

    def accept_transfer(self):
        self.accepted += 1
        return True

    def reject_transfer(self):
        self.rejected += 1
        return True

    def get_transfer_status(self):
        return {
            "busy": False,
            "direction": None,
            "transfer_id": None,
            "pending_offer": None,
            "session": None,
            "last_error": None,
        }

    def get_transfer_history(self, *, direction=None, limit=None):
        self.history_limits.append(limit)
        return []

    def subscribe_events(self, callback):
        self.callback = callback
        return lambda: None

    def shutdown(self):
        self.shutdown_called = True


def run_script(app, script):
    stdout = io.StringIO()
    run_cli(app, stdin=io.StringIO(script), stdout=stdout)
    return stdout.getvalue()


class DefaultDbPathTests(unittest.TestCase):
    def test_override(self):
        with patch.dict(os.environ, {"DIRECTP2P_DB": "custom.db"}):
            self.assertEqual(default_db_path(), "custom.db")

    def test_default_location(self):
        with patch.dict(os.environ, {}, clear=True):
            path = default_db_path()
        self.assertEqual(Path(path).parts[-2:], ("data", "history.db"))


class CreateApplicationTests(unittest.TestCase):
    def test_start_and_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "history.db")
            port = free_port()
            discovery = FakeDiscovery()
            app = create_application(db_path, tcp_port=port, discovery=discovery)
            self.assertEqual(str(app._db_path), str(db_path))
            self.assertEqual(app._tcp_port, port)

            app.start()
            self.assertTrue(discovery.started)
            self.assertTrue(os.path.exists(db_path))
            probe = socket.create_connection(("127.0.0.1", port), timeout=2)
            probe.close()

            app.shutdown()
            self.assertTrue(discovery.stopped)

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.bind(("127.0.0.1", port))
            finally:
                sock.close()


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "file.bin")
        with open(self.path, "wb") as handle:
            handle.write(b"data")
        self.device = {
            "device_id": "peer-1",
            "device_name": "Peer One",
            "ip": "127.0.0.1",
            "tcp_port": 4000,
            "online": True,
        }

    def test_valid_commands(self):
        app = FakeApp([self.device])
        output = run_script(
            app,
            'devices\nsend 1 "{}"\naccept\nreject\nquit\n'.format(self.path),
        )
        self.assertIn("Peer One", output)
        self.assertEqual(app.sent, [("peer-1", [self.path])])
        self.assertEqual(app.accepted, 1)
        self.assertEqual(app.rejected, 1)
        self.assertTrue(app.shutdown_called)

    @unittest.skipUnless(os.name == "nt", "windows path semantics")
    def test_send_unquoted_windows_path_keeps_backslashes(self):
        app = FakeApp([self.device])
        run_script(app, "send 1 C:\\temp\\payload.txt\nquit\n")
        self.assertEqual(app.sent, [("peer-1", ["C:\\temp\\payload.txt"])])

    @unittest.skipUnless(os.name == "nt", "windows path semantics")
    def test_send_quoted_windows_path_with_space(self):
        app = FakeApp([self.device])
        run_script(app, 'send 1 "C:\\my folder\\payload.txt"\nquit\n')
        self.assertEqual(app.sent, [("peer-1", ["C:\\my folder\\payload.txt"])])

    def test_send_directory_uses_send_folder(self):
        app = FakeApp([self.device])
        output = run_script(app, 'send 1 "{}"\nquit\n'.format(self._tmp.name))
        self.assertIn("sending folder", output)
        self.assertEqual(app.sent_folders, [("peer-1", self._tmp.name)])
        self.assertEqual(app.sent, [])

    def test_send_mixed_files_and_folder_rejected(self):
        app = FakeApp([self.device])
        output = run_script(
            app,
            'send 1 "{}" "{}"\nquit\n'.format(self.path, self._tmp.name),
        )
        self.assertIn("not both", output)
        self.assertEqual(app.sent, [])
        self.assertEqual(app.sent_folders, [])

    def test_unknown_command_keeps_running(self):
        app = FakeApp()
        output = run_script(app, "nonsense\nquit\n")
        self.assertIn("unknown command: nonsense", output)
        self.assertTrue(app.shutdown_called)

    def test_history_limit(self):
        app = FakeApp()
        run_script(app, "history 2\nquit\n")
        self.assertEqual(app.history_limits, [2])

    def test_send_bad_index(self):
        app = FakeApp([self.device])
        output = run_script(app, 'send 5 "{}"\nquit\n'.format(self.path))
        self.assertIn("no peer at index 5", output)
        self.assertEqual(app.sent, [])
        self.assertTrue(app.shutdown_called)

    def test_send_busy(self):
        app = FakeApp([self.device])

        def busy(device_id, paths):
            raise BusyError("busy for test")

        app.send_paths = busy
        output = run_script(app, 'send 1 "{}"\nquit\n'.format(self.path))
        self.assertIn("busy for test", output)
        self.assertTrue(app.shutdown_called)

    def test_send_routes_through_send_paths(self):
        app = FakeApp([self.device])

        def forbidden(device_id, paths):
            raise AssertionError("send_files called directly")

        app.send_files = forbidden
        output = run_script(app, 'send 1 "{}"\nquit\n'.format(self.path))
        self.assertIn("sending 1 file(s)", output)
        self.assertEqual(app.sent, [("peer-1", [self.path])])

    def test_sendfolder_path_calls_send_paths(self):
        app = FakeApp([self.device])
        output = run_script(app, 'sendfolder 1 "{}"\nquit\n'.format(self._tmp.name))
        self.assertIn("sending folder", output)
        self.assertEqual(app.sent, [("peer-1", [self._tmp.name])])

    def test_sendfolder_pick_cancelled(self):
        app = FakeApp([self.device])
        with patch("src.picker.pick_directory", return_value=None) as picker:
            output = run_script(app, "sendfolder 1 --pick\nquit\n")
        self.assertIn("no folder selected", output)
        self.assertEqual(app.sent, [])
        picker.assert_called_once_with(title="Select source folder")

    def test_sendfolder_pick_error(self):
        app = FakeApp([self.device])
        with patch("src.picker.pick_directory", side_effect=RuntimeError("no display")):
            output = run_script(app, "sendfolder 1 --pick\nquit\n")
        self.assertIn("folder picker unavailable: no display", output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(app.sent, [])

    def test_sendfolder_bad_index(self):
        app = FakeApp([self.device])
        output = run_script(app, 'sendfolder 5 "{}"\nquit\n'.format(self._tmp.name))
        self.assertIn("no peer at index 5", output)
        self.assertEqual(app.sent, [])


if __name__ == "__main__":
    unittest.main()
