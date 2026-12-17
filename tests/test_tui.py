import unittest

from textual.widgets import Input

from src.tui.app import (
    DeviceListScreen,
    DirectP2PApp,
    HistoryScreen,
    MainScreen,
    SendScreen,
)


class FakeApplication:
    def __init__(self):
        self.devices = []
        self.calls = []
        self.pauses = 0
        self.receive_dir = "received"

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
            "session": None,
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
        return False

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
                "d", "e", "s", "t", " ", "/", "t", "m", "p", "/", "n", "e", "w",
                "enter",
            )
            await pilot.pause()
            self.assertEqual(fake.receive_dir, "/tmp/new")


if __name__ == "__main__":
    unittest.main()
