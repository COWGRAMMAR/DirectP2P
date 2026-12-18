import os
import tempfile
import unittest

from types import SimpleNamespace
from unittest import mock

from textual.theme import BUILTIN_THEMES
from textual.widgets import Input, OptionList, Static

from src.tui.app import (
    DeviceListScreen,
    DirectP2PApp,
    HistoryScreen,
    MainScreen,
    QuitScreen,
    SendScreen,
    ThemeScreen,
)


class FakeApplication:
    def __init__(self):
        self.devices = []
        self.calls = []
        self.path_calls = []
        self.folders = []
        self.pauses = 0
        self.cancels = 0
        self.cancel_result = False
        self.receive_dir = "received"
        self.preview_calls = []
        self.preview_error = None
        self.preview_result = {
            "root_name": "root",
            "file_count": 0,
            "directory_count": 0,
            "total_size": 0,
            "skipped_symlinks": 0,
            "header_bytes": 0,
            "limit_bytes": 32768,
            "files": [],
        }
        self.status_session = None

    def subscribe_events(self, callback):
        self.callback = callback

        def unsubscribe():
            pass

        return unsubscribe

    def get_devices(self):
        return self.devices

    def get_receive_dir(self):
        return str(self.receive_dir)

    def set_receive_dir(self, path):
        self.receive_dir = path
        return str(path)

    def get_transfer_status(self):
        return {
            "busy": False,
            "direction": None,
            "transfer_id": None,
            "pending_offer": None,
            "pending_conflict": None,
            "session": self.status_session,
            "last_error": None,
        }

    def get_resumable_sessions(self):
        return []

    def get_transfer_history(self):
        return []

    def accept_transfer(self):
        return False

    def reject_transfer(self):
        return False

    def cancel_transfer(self):
        self.cancels += 1
        return self.cancel_result

    def pause_transfer(self):
        self.pauses += 1
        return True

    def retry_file(self):
        return False

    def skip_file(self):
        return False

    def resolve_conflict(self, choice):
        return False

    def send_files(self, device_id, paths):
        self.calls.append((device_id, paths))

    def send_folder(self, device_id, root):
        self.folders.append((device_id, root))

    def send_paths(self, device_id, paths):
        self.path_calls.append((device_id, paths))

    def preview_folder(self, root):
        self.preview_calls.append(root)
        if self.preview_error is not None:
            raise self.preview_error
        return dict(self.preview_result)

    def resume_transfer(self, transfer_id, file_id=None):
        return False


def _peer():
    return {
        "device_id": "peer-1",
        "device_name": "Laptop B",
        "ip": "192.168.1.2",
        "tcp_port": 38471,
        "online": True,
    }


async def _open_main(pilot, app):
    await pilot.pause()
    app.screen.query_one("#peers").focus()
    await pilot.press("enter")
    await pilot.pause()


def _activity(app):
    for screen in app.screen_stack:
        if isinstance(screen, DeviceListScreen):
            return screen.query_one("#transfer-activity", Static)


class TuiSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_device_list_is_first_screen(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, DeviceListScreen)
            table = app.screen.query_one("#peers")
            self.assertEqual(table.row_count, 1)

    async def test_theme_selector_previews_and_restores(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            original = app.theme
            await pilot.press("ctrl+t")
            await pilot.pause()
            self.assertIsInstance(app.screen, ThemeScreen)
            names = list(BUILTIN_THEMES)
            option_list = app.screen.query_one("#theme-list", OptionList)
            option_list.highlighted = names.index("nord")
            await pilot.pause()
            self.assertEqual(app.theme, "nord")
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(app.theme, original)

            await pilot.press("ctrl+t")
            await pilot.pause()
            app.screen.query_one("#theme-list", OptionList).highlighted = names.index(
                "gruvbox"
            )
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(app.theme, "gruvbox")

    async def test_q_requires_confirmation_before_exit(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            with mock.patch.object(app, "exit") as exit_app:
                await pilot.press("q")
                await pilot.pause()
                self.assertIsInstance(app.screen, QuitScreen)
                dialog = app.screen.query_one(".quit-dialog")
                self.assertLess(dialog.region.width, app.size.width - 10)
                self.assertLess(dialog.region.height, app.size.height - 10)
                exit_app.assert_not_called()

                await pilot.press("n")
                await pilot.pause()
                self.assertIsInstance(app.screen, DeviceListScreen)
                exit_app.assert_not_called()

                await pilot.press("q")
                await pilot.pause()
                await pilot.press("y")
                await pilot.pause()
                exit_app.assert_called_once()

    async def test_selecting_device_opens_main_screen(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            table = app.screen.query_one("#peers")
            table.focus()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, MainScreen)
            self.assertEqual(app.screen.device["device_id"], "peer-1")

    async def test_keys_open_modal_screens_from_main(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            self.assertIsInstance(app.screen, SendScreen)
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("h")
            await pilot.pause()
            self.assertIsInstance(app.screen, HistoryScreen)

    async def test_command_bar_calls_application(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            command = app.screen.query_one("#command", Input)
            command.focus()
            await pilot.press("p", "a", "u", "s", "e", "enter")
            await pilot.pause()
            self.assertEqual(fake.pauses, 1)

    async def test_send_folder_command_routes_through_send_paths(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            with tempfile.TemporaryDirectory() as tmp:
                app.screen.run_command('send "{}"'.format(tmp))
                await pilot.pause()
                self.assertEqual(fake.path_calls, [("peer-1", [tmp])])
            self.assertEqual(fake.calls, [])
            self.assertEqual(fake.folders, [])

    async def test_send_screen_pick_folder_fills_path_and_sends_folder_mode(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            self.assertIsInstance(screen, SendScreen)
            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch(
                    "src.picker.pick_directory", return_value=tmp
                ) as pick_directory:
                    await pilot.click("#pick-folder")
                    await pilot.pause()
                    self.assertEqual(screen.mode, "folder")
                    self.assertEqual(screen.query_one("#paths", Input).value, tmp)
                    await pilot.click("#send")
                    await pilot.pause()
                pick_directory.assert_called_once_with(title="Select source folder")
                self.assertEqual(fake.path_calls, [("peer-1", [tmp])])
            self.assertEqual(fake.folders, [])

    async def test_send_screen_cancel_does_not_call_application(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            self.assertIsInstance(app.screen, SendScreen)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, MainScreen)
            self.assertEqual(fake.path_calls, [])
            self.assertEqual(fake.folders, [])
            self.assertEqual(fake.calls, [])

    async def test_dest_pick_uses_choose_destination(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            with mock.patch(
                "src.tui.app._choose_destination", return_value="/picked"
            ) as choose_destination:
                app.screen._command_dest(["--pick"])
                await pilot.pause()
            choose_destination.assert_called_once_with(fake)

    async def test_destination_input_is_editable_without_picker(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            field = app.screen.query_one("#destination", Input)
            self.assertEqual(field.value, "received")
            field.focus()
            field.value = "/headless/new-destination"
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(fake.receive_dir, "/headless/new-destination")

    async def test_offer_screen_pins_actions_above_scrollable_summary(self):
        fake = FakeApplication()
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app._ask_offer(
                {
                    "transfer_id": "t1",
                    "peer_device_id": "peer-1",
                    "root_name": "Big",
                    "directory_count": 1,
                    "files": [
                        {
                            "name": "f{}.bin".format(i),
                            "relative_path": "Big/f{}.bin".format(i),
                            "size": 1,
                        }
                        for i in range(200)
                    ],
                }
            )
            await pilot.pause()
            screen = app.screen
            actions = screen.query_one(".offer-actions")
            scroll = screen.query_one("#offer-scroll")
            self.assertEqual(actions.children[0].id, "accept")
            self.assertEqual(actions.children[1].id, "reject")
            self.assertIs(screen.query_one("#offer-summary").parent, scroll)

    async def test_send_screen_pick_files_shows_preview_for_any_extension(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            with tempfile.TemporaryDirectory() as tmp:
                custom = os.path.join(tmp, "archive.xyz")
                with open(custom, "wb") as handle:
                    handle.write(b"12345")
                with mock.patch("src.picker.pick_files", return_value=[custom]):
                    await pilot.click("#pick")
                    await pilot.pause(0.2)
                preview = str(screen.query_one("#preview", Static).content)
                self.assertIn("Files: 1", preview)
                self.assertIn("archive.xyz", preview)

    async def test_send_screen_typed_folder_path_shows_preview(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        fake.preview_result = {
            "root_name": "Typed",
            "file_count": 2,
            "directory_count": 0,
            "total_size": 8,
            "skipped_symlinks": 0,
            "header_bytes": 100,
            "limit_bytes": 32768,
            "files": ["typed.md", "nested/data.json"],
        }
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            with tempfile.TemporaryDirectory() as tmp:
                screen.query_one("#paths", Input).value = tmp
                await pilot.pause(0.2)
                self.assertEqual(fake.preview_calls, [tmp])
                preview = str(screen.query_one("#preview", Static).content)
                self.assertIn("typed.md", preview)
                self.assertIn("nested/data.json", preview)

    async def test_dest_command_sets_destination(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            command = app.screen.query_one("#command", Input)
            command.focus()
            await pilot.press(
                "d",
                "e",
                "s",
                "t",
                " ",
                "/",
                "t",
                "m",
                "p",
                "/",
                "n",
                "e",
                "w",
                "enter",
            )
            await pilot.pause()
            self.assertEqual(fake.receive_dir, "/tmp/new")


class TuiFolderTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_screen_pick_files_fills_input_and_sends(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            with mock.patch("src.picker.pick_files", return_value=["a.txt"]):
                await pilot.click("#pick")
                await pilot.pause()
            self.assertEqual(app.screen.query_one("#paths", Input).value, "a.txt")
            await pilot.click("#send")
            await pilot.pause()
            self.assertEqual(fake.path_calls, [("peer-1", ["a.txt"])])

    async def test_send_screen_multiple_files_logs_file_count(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            logs = []
            app.main_screen.write = logs.append
            await pilot.press("s")
            await pilot.pause()
            app.screen.query_one("#paths", Input).value = "a.txt;b.txt"
            await pilot.click("#send")
            await pilot.pause()
            self.assertEqual(fake.path_calls, [("peer-1", ["a.txt", "b.txt"])])
            self.assertIn("sending 2 file(s)", " ".join(logs))

    async def test_send_folder_command_logs_folder_name(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            logs = []
            app.screen.write = logs.append
            with tempfile.TemporaryDirectory() as tmp:
                app.screen.run_command('send "{}"'.format(tmp))
                await pilot.pause()
                self.assertEqual(fake.path_calls, [("peer-1", [tmp])])
                self.assertIn("sending folder", logs[0])

    async def test_send_screen_picker_cancel_keeps_input(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            screen.query_one("#paths", Input).value = "keep.txt"
            with mock.patch("src.picker.pick_directory", return_value=None):
                await pilot.click("#pick-folder")
                await pilot.pause()
            self.assertIs(app.screen, screen)
            self.assertEqual(screen.query_one("#paths", Input).value, "keep.txt")
            self.assertEqual(fake.path_calls, [])

    async def test_send_screen_picker_error_shows_message(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            with mock.patch(
                "src.picker.pick_directory", side_effect=RuntimeError("no display")
            ):
                await pilot.click("#pick-folder")
                await pilot.pause()
            error = str(screen.query_one("#error", Static).content)
            self.assertIn("folder picker unavailable: no display", error)
            self.assertNotIn("Traceback", error)

    async def test_send_screen_preview_shows_folder_summary(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        fake.preview_result = {
            "root_name": "Project",
            "file_count": 120,
            "directory_count": 14,
            "total_size": 2048,
            "skipped_symlinks": 2,
            "header_bytes": 40000,
            "limit_bytes": 32768,
        }
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch("src.picker.pick_directory", return_value=tmp):
                    await pilot.click("#pick-folder")
                    await pilot.pause(0.2)
            self.assertEqual(fake.preview_calls, [tmp])
            preview = str(screen.query_one("#preview", Static).content)
            self.assertIn("Folder: Project", preview)
            self.assertIn("Files: 120", preview)
            self.assertIn("Directories: 14", preview)
            self.assertIn("Size: 2.0 KB", preview)
            self.assertIn("2 symlink(s) skipped", preview)
            self.assertIn("split the folder", preview)

    async def test_send_screen_preview_error_shows_message(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        fake.preview_error = RuntimeError("scan denied")
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            screen = app.screen
            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch("src.picker.pick_directory", return_value=tmp):
                    await pilot.click("#pick-folder")
                    await pilot.pause(0.2)
            error = str(screen.query_one("#error", Static).content)
            self.assertIn("preview unavailable: scan denied", error)

    async def test_transfer_updated_shows_active_relative_path_and_counts(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app._handle_event(
                SimpleNamespace(
                    kind="transfer_updated",
                    data={
                        "session": {
                            "transfer_id": "t1",
                            "direction": "outgoing",
                            "session_state": "Active",
                            "peer_device_id": "peer-1",
                            "files": [
                                {
                                    "original_name": "root/a.txt",
                                    "file_state": "Completed",
                                    "size_bytes": 10,
                                    "offset_bytes": 10,
                                },
                                {
                                    "original_name": "root/sub/b.txt",
                                    "file_state": "Active",
                                    "size_bytes": 10,
                                    "offset_bytes": 2,
                                },
                            ],
                        }
                    },
                )
            )
            text = _activity(app).content.plain
            self.assertIn("root/sub/b.txt", text)
            self.assertIn("1/2", text)
            self.assertIn("60%", text)

    async def test_transfer_updated_empty_folder_does_not_divide_by_zero(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app._handle_event(
                SimpleNamespace(
                    kind="transfer_updated",
                    data={
                        "session": {
                            "transfer_id": "t0",
                            "direction": "incoming",
                            "session_state": "Active",
                            "files": [],
                        }
                    },
                )
            )
            text = _activity(app).content.plain
            self.assertIn("100%", text)
            self.assertIn("0/0", text)

    async def test_cancel_reports_no_active_and_cancelled_state(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            logs = []
            app.screen.write = logs.append
            app.screen.action_cancel()
            self.assertEqual(fake.cancels, 1)
            self.assertTrue(any("no active transfer" in line for line in logs))
            fake.cancel_result = True
            app.screen.action_cancel()
            self.assertIn("cancel requested", logs)
            app._handle_event(
                SimpleNamespace(
                    kind="transfer_finished",
                    data={
                        "direction": "incoming",
                        "error": None,
                        "status": {"session_state": "Cancelled", "files": []},
                    },
                )
            )
            text = _activity(app).content.plain
            self.assertIn("Transfer cancelled", text)
            self.assertNotIn("Transfer completed", text)

    async def test_transfer_finished_error_and_partial_summary(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await _open_main(pilot, app)
            app._handle_event(
                SimpleNamespace(
                    kind="transfer_finished",
                    data={
                        "direction": "outgoing",
                        "error": "peer offline",
                        "status": {
                            "session_state": "Failed",
                            "files": [
                                {"file_state": "Completed"},
                                {"file_state": "Failed"},
                            ],
                        },
                    },
                )
            )
            text = _activity(app).content.plain
            self.assertIn("peer offline", text)
            self.assertIn("1/2", text)
            self.assertNotIn("Traceback", text)

    async def test_offer_screen_folder_plain_and_empty(self):
        fake = FakeApplication()
        app = DirectP2PApp(fake)
        async with app.run_test() as pilot:
            await pilot.pause()
            app._ask_offer(
                {
                    "transfer_id": "t1",
                    "peer_device_id": "peer-1",
                    "root_name": "Project",
                    "directory_count": 3,
                    "files": [
                        {
                            "name": "a.txt",
                            "relative_path": "Project/sub/a.txt",
                            "size": 100,
                        }
                    ],
                }
            )
            await pilot.pause()
            summary = str(app.screen.query_one("#offer-summary", Static).content)
            self.assertIn("Folder: Project", summary)
            self.assertIn("1 file(s), 3 directory(es)", summary)
            self.assertIn("Project/sub/a.txt", summary)

            app._ask_offer(
                {
                    "transfer_id": "t2",
                    "peer_device_id": "peer-1",
                    "files": [{"name": "a.txt"}, {"name": "b.txt"}],
                }
            )
            await pilot.pause()
            summary = str(app.screen.query_one("#offer-summary", Static).content)
            self.assertIn("2 file(s)", summary)
            self.assertIn("a.txt", summary)
            self.assertNotIn("directory(es)", summary)

            app._ask_offer(
                {
                    "transfer_id": "t3",
                    "peer_device_id": "peer-1",
                    "root_name": "Empty",
                    "directory_count": 2,
                    "files": [],
                }
            )
            await pilot.pause()
            summary = str(app.screen.query_one("#offer-summary", Static).content)
            self.assertIn("Folder: Empty", summary)
            self.assertIn("0 file(s), 2 directory(es)", summary)

    async def test_conflict_screen_mounts_and_scrolls_long_path(self):
        fake = FakeApplication()
        app = DirectP2PApp(fake)
        async with app.run_test(size=(50, 16)) as pilot:
            await pilot.pause()
            app._ask_conflict({"name": "a" * 80, "destination": "C:/" + "folder/" * 20})
            await pilot.pause()
            self.assertEqual(app.screen.file_name, "a" * 80)
            scroll = app.screen.query_one("#conflict-scroll")
            self.assertGreater(scroll.region.height, 0)
            buttons = app.screen.query_one(".dialog-actions")
            self.assertLessEqual(buttons.region.y + buttons.region.height, 16)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, DeviceListScreen)

    async def test_dialogs_fit_small_terminal_and_main_log_resizes(self):
        fake = FakeApplication()
        fake.devices = [_peer()]
        app = DirectP2PApp(fake)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            body = app.screen.query_one("#device-body")
            self.assertEqual(body.region.height, 22)
            await pilot.resize_terminal(50, 16)
            await pilot.pause()
            self.assertEqual(app.screen.query_one("#device-body").region.height, 14)
            await pilot.resize_terminal(80, 24)
            await pilot.pause()

            app.screen.query_one("#peers").focus()
            await pilot.press("enter")
            await pilot.pause()
            small_log = app.screen.query_one("#log").region.height
            await pilot.resize_terminal(120, 40)
            await pilot.pause()
            self.assertGreater(app.screen.query_one("#log").region.height, small_log)
            await pilot.resize_terminal(50, 16)
            await pilot.pause()
            self.assertIsInstance(app.screen, MainScreen)
            actions = app.screen.query_one("#main-actions")
            self.assertLessEqual(actions.region.y + actions.region.height, 16)

            await pilot.press("s")
            await pilot.pause()
            dialog = app.screen.query_one(".dialog")
            scroll = app.screen.query_one("#preview-scroll")
            buttons = app.screen.query_one(".dialog-actions")
            self.assertLessEqual(
                scroll.region.y + scroll.region.height,
                dialog.region.y + dialog.region.height,
            )
            self.assertLessEqual(
                buttons.region.y + buttons.region.height,
                dialog.region.y + dialog.region.height,
            )
            await pilot.press("escape")
            await pilot.pause()

            app._ask_offer(
                {
                    "transfer_id": "t1",
                    "peer_device_id": "peer-1",
                    "root_name": "Big",
                    "directory_count": 1,
                    "files": [
                        {
                            "name": "f{}.bin".format(i),
                            "relative_path": "Big/f{}.bin".format(i),
                            "size": 1,
                        }
                        for i in range(200)
                    ],
                }
            )
            await pilot.pause()
            summary = str(app.screen.query_one("#offer-summary").content)
            self.assertIn("200 file(s)", summary)
            self.assertIn("... and 180 more", summary)
            self.assertNotIn("Big/f199.bin", summary)
            dialog = app.screen.query_one(".offer-dialog")
            buttons = app.screen.query_one(".offer-actions")
            scroll = app.screen.query_one("#offer-scroll")
            self.assertLessEqual(
                buttons.region.y + buttons.region.height,
                dialog.region.y + dialog.region.height,
            )
            self.assertLessEqual(
                scroll.region.y + scroll.region.height,
                dialog.region.y + dialog.region.height,
            )
            await pilot.press("n")
            await pilot.pause()


if __name__ == "__main__":
    unittest.main()
