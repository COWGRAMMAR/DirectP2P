from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, RichLog, Static


class OfferScreen(ModalScreen[bool]):
    BINDINGS = [Binding("y", "accept", "Accept"), Binding("n", "reject", "Reject")]

    def __init__(self, transfer_id, peer_device_id, files):
        super().__init__()
        self.transfer_id = transfer_id
        self.peer_device_id = peer_device_id
        self.files = files

    def compose(self) -> ComposeResult:
        names = "\n".join("  " + f.get("name", "?") for f in self.files)
        yield Vertical(
            Label("Incoming transfer from {}".format(self.peer_device_id)),
            Static("{} file(s):\n{}".format(len(self.files), names)),
            Horizontal(
                Button("Accept", variant="success", id="accept"),
                Button("Reject", variant="error", id="reject"),
            ),
        )

    def on_button_pressed(self, event):
        if event.button.id == "accept":
            self.dismiss(True)
        else:
            self.dismiss(False)

    def action_accept(self):
        self.dismiss(True)

    def action_reject(self):
        self.dismiss(False)


class ConflictScreen(ModalScreen[str]):
    BINDINGS = [Binding("escape", "rename", "Rename")]

    def __init__(self, name, destination):
        super().__init__()
        self.name = name
        self.destination = destination

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Name conflict"),
            Static("{} already exists at\n{}".format(self.name, self.destination)),
            Horizontal(
                Button("Overwrite", variant="error", id="overwrite"),
                Button("Rename", variant="primary", id="rename"),
                Button("Skip", id="skip"),
            ),
        )

    def on_button_pressed(self, event):
        self.dismiss(event.button.id)

    def action_rename(self):
        self.dismiss("rename")


class SendScreen(ModalScreen[list]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, peer_name):
        super().__init__()
        self.peer_name = peer_name

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Send files to {}".format(self.peer_name)),
            Input(placeholder="path1;path2", id="paths"),
            Horizontal(
                Button("Pick files", id="pick"),
                Button("Send", variant="primary", id="send"),
                Button("Cancel", id="cancel"),
            ),
            Static("", id="error"),
        )

    def _paths(self):
        raw = self.query_one("#paths", Input).value
        return [p.strip() for p in raw.replace("\n", ";").split(";") if p.strip()]

    def _submit(self):
        paths = self._paths()
        if paths:
            self.dismiss(paths)

    def action_cancel(self):
        self.dismiss(None)

    def on_input_submitted(self, event):
        self._submit()

    def on_button_pressed(self, event):
        button_id = event.button.id
        if button_id == "cancel":
            self.dismiss(None)
        elif button_id == "send":
            self._submit()
        elif button_id == "pick":
            try:
                from src.picker import pick_files

                picked = pick_files()
            except Exception as exc:
                self.query_one("#error", Static).update("picker: {}".format(exc))
                return
            if picked:
                self.query_one("#paths", Input).value = ";".join(picked)


class HistoryScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape", "close", "Close")]

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Transfer history"),
            DataTable(id="history"),
            Button("Close", id="close"),
        )

    def on_mount(self):
        table = self.query_one("#history", DataTable)
        table.add_columns("Name", "Direction", "Status", "Size", "Peer")
        for record in self._records:
            table.add_row(
                record.name or record.transfer_id,
                record.direction,
                record.status,
                str(record.size_bytes),
                record.peer_device_name or "",
            )

    _records = []

    def on_button_pressed(self, event):
        self.dismiss(None)

    def action_close(self):
        self.dismiss(None)


class InterruptedScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self, sessions):
        super().__init__()
        self.sessions = sessions

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Interrupted transfers"),
            DataTable(id="sessions"),
            Horizontal(
                Button("Resume selected", variant="primary", id="resume"),
                Button("Close", id="close"),
            ),
            Static("", id="note"),
        )

    def on_mount(self):
        table = self.query_one("#sessions", DataTable)
        table.add_columns("Transfer", "Direction", "State", "Files")
        for session in self.sessions:
            table.add_row(
                session.get("transfer_id"),
                session.get("direction"),
                session.get("session_state"),
                str(len(session.get("files") or [])),
            )

    def on_button_pressed(self, event):
        if event.button.id == "close":
            self.dismiss(None)
            return
        table = self.query_one("#sessions", DataTable)
        index = table.cursor_row
        if index is None or index < 0 or index >= len(self.sessions):
            self.query_one("#note", Static).update("no session selected")
            return
        session = self.sessions[index]
        try:
            self.app.application.resume_transfer(session["transfer_id"])
            self.query_one("#note", Static).update("resume requested")
        except Exception as exc:
            self.query_one("#note", Static).update(str(exc))

    def action_close(self):
        self.dismiss(None)


class DirectP2PApp(App):
    TITLE = "DirectP2P"
    BINDINGS = [
        Binding("s", "send", "Send"),
        Binding("y", "accept", "Accept"),
        Binding("n", "reject", "Reject"),
        Binding("x", "cancel", "Cancel"),
        Binding("t", "retry", "Retry"),
        Binding("k", "skip", "Skip"),
        Binding("h", "history", "History"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit_app", "Quit"),
    ]

    def __init__(self, application):
        super().__init__()
        self.application = application
        self._devices = []
        self._last_state = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static("starting", id="status"),
            DataTable(id="peers", cursor_type="row"),
            Static("no active transfer", id="transfer"),
            RichLog(id="log", max_lines=200),
        )
        yield Footer()

    def on_mount(self):
        table = self.query_one("#peers", DataTable)
        table.add_columns("#", "Name", "IP", "Port", "Online")
        self.application.subscribe_events(self._on_app_event)
        self._refresh_peers()
        self._refresh_transfer()
        self.set_interval(1.0, self._refresh_transfer)
        self._check_interrupted()

    def _call(self, func, *args):
        try:
            self.call_from_thread(func, *args)
        except Exception:
            pass

    def _on_app_event(self, event):
        self._call(self._handle_event, event)

    def _handle_event(self, event):
        log = self.query_one("#log", RichLog)
        if event.kind == "peers_changed":
            self._refresh_peers()
        elif event.kind == "offer_received":
            log.write("offer from {}".format(event.data.get("peer_device_id")))
            self._ask_offer(event.data)
        elif event.kind == "conflict_received":
            self._ask_conflict(event.data)
        elif event.kind == "transfer_updated":
            self._refresh_transfer()
        elif event.kind == "transfer_finished":
            log.write(
                "finished {} error={}".format(
                    event.data.get("direction"), event.data.get("error") or "-"
                )
            )
            self._refresh_transfer()

    def _ask_offer(self, data):
        def done(accepted):
            if accepted:
                self.application.accept_transfer()
            else:
                self.application.reject_transfer()

        self.push_screen(
            OfferScreen(
                data.get("transfer_id"),
                data.get("peer_device_id"),
                data.get("files") or [],
            ),
            done,
        )

    def _ask_conflict(self, data):
        def done(choice):
            self.application.resolve_conflict(choice or "rename")

        self.push_screen(
            ConflictScreen(data.get("name"), data.get("destination")), done
        )

    def _refresh_peers(self):
        self._devices = self.application.get_devices()
        table = self.query_one("#peers", DataTable)
        table.clear()
        for index, device in enumerate(self._devices, start=1):
            table.add_row(
                str(index),
                device.get("device_name") or "",
                device.get("ip") or "",
                str(device.get("tcp_port") or ""),
                "up" if device.get("online") else "down",
            )

    def _refresh_transfer(self):
        status = self.application.get_transfer_status()
        session = status.get("session") or {}
        conflict = status.get("pending_conflict")
        offer = status.get("pending_offer")
        if conflict:
            text = "conflict: {}".format(conflict.get("name"))
        elif offer:
            text = "offer pending from {}".format(offer.get("peer_device_id"))
        elif session:
            files = session.get("files") or []
            total = sum(f.get("size_bytes") or 0 for f in files)
            done = sum(f.get("offset_bytes") or 0 for f in files)
            percent = 100 if total == 0 else int(done / total * 100)
            text = "{} {}% ({}/{})".format(
                session.get("session_state"), percent, done, total
            )
        else:
            text = "no active transfer"
        self.query_one("#transfer", Static).update(text)
        self.query_one("#status", Static).update(
            "busy={} direction={} error={}".format(
                status.get("busy"),
                status.get("direction") or "-",
                status.get("last_error") or "-",
            )
        )

    def _check_interrupted(self):
        sessions = self.application.get_resumable_sessions()
        if sessions:
            self.push_screen(InterruptedScreen(sessions))

    def _selected_peer(self):
        table = self.query_one("#peers", DataTable)
        index = table.cursor_row
        if index is None or index < 0 or index >= len(self._devices):
            return None
        return self._devices[index]

    def action_refresh(self):
        self._refresh_peers()

    def action_send(self):
        peer = self._selected_peer()
        if peer is None:
            self.query_one("#log", RichLog).write("select a peer first")
            return

        def done(paths):
            if not paths:
                return
            try:
                self.application.send_files(peer["device_id"], paths)
                self.query_one("#log", RichLog).write(
                    "sending {} file(s) to {}".format(len(paths), peer.get("device_name"))
                )
            except Exception as exc:
                self.query_one("#log", RichLog).write(str(exc))

        self.push_screen(SendScreen(peer.get("device_name") or "peer"), done)

    def action_accept(self):
        if not self.application.accept_transfer():
            self.query_one("#log", RichLog).write("no pending offer")

    def action_reject(self):
        if not self.application.reject_transfer():
            self.query_one("#log", RichLog).write("no pending offer")

    def action_cancel(self):
        if not self.application.cancel_transfer():
            self.query_one("#log", RichLog).write("no active incoming transfer")

    def action_retry(self):
        if not self.application.retry_file():
            self.query_one("#log", RichLog).write("no failed file")

    def action_skip(self):
        if not self.application.skip_file():
            self.query_one("#log", RichLog).write("no failed file")

    def action_history(self):
        screen = HistoryScreen()
        screen._records = self.application.get_transfer_history()
        self.push_screen(screen)

    def action_quit_app(self):
        self.exit()


def run_tui(application):
    DirectP2PApp(application).run()
