import asyncio
import os
import shlex
import time

from datetime import datetime
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    OptionList,
    RichLog,
    Static,
)
from textual.theme import BUILTIN_THEMES
from textual.widgets._option_list import Option

HELP = (
    "commands: help | devices | dest [path|--pick] | "
    "send <path|folder> [path...] | send --pick | send --pick-folder | "
    "accept | reject | conflict <overwrite|rename|skip> | cancel | pause | "
    "retry | skip | resume <transfer-id> [file-id] | pending | status | "
    "history [n] | theme | back | quit"
)

STATE_STYLE = {
    "Completed": "green",
    "Failed": "red",
    "Interrupted": "yellow",
    "Paused": "yellow",
    "Cancelled": "grey62",
    "Rejected": "grey62",
}


def _format_size(size):
    size = float(size or 0)
    if size < 1024:
        return "{:.0f} B".format(size)
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return "{:.1f} {}".format(size, unit)


def _format_date(ns):
    if not ns:
        return "-"
    return datetime.fromtimestamp(ns / 1e9).strftime("%Y-%m-%d %H:%M")


def _split_command(line):
    if os.name == "nt":
        parts = shlex.split(line, posix=False)
        return [
            token[1:-1]
            if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'"
            else token
            for token in parts
        ]
    return shlex.split(line)


def _choose_destination(application):
    from src.picker import pick_directory

    selected = pick_directory()
    if not selected:
        return None
    return application.set_receive_dir(selected)


class OfferScreen(ModalScreen[bool]):
    BINDINGS = [Binding("y", "accept", "Accept"), Binding("n", "reject", "Reject")]

    def __init__(
        self, transfer_id, peer_device_id, files, root_name=None, directory_count=0
    ):
        super().__init__()
        self.transfer_id = transfer_id
        self.peer_device_id = peer_device_id
        self.files = files
        self.root_name = root_name
        self.directory_count = directory_count

    def compose(self) -> ComposeResult:
        if self.root_name is not None:
            total = sum(f.get("size") or 0 for f in self.files)
            lines = [
                "Folder: {}".format(self.root_name),
                "{} file(s), {} directory(es), {}".format(
                    len(self.files), self.directory_count, _format_size(total)
                ),
            ]
            names = [f.get("relative_path") or f.get("name", "?") for f in self.files]
        else:
            lines = ["{} file(s):".format(len(self.files))]
            names = [f.get("name", "?") for f in self.files]
        lines.extend("  " + name for name in names[:20])
        if len(names) > 20:
            lines.append("  ... and {} more".format(len(names) - 20))
        yield Vertical(
            Label("Incoming transfer from {}".format(self.peer_device_id)),
            Horizontal(
                Button("Accept", variant="success", id="accept"),
                Button("Reject", variant="error", id="reject"),
                classes="offer-actions",
            ),
            VerticalScroll(
                Static("\n".join(lines), id="offer-summary"),
                id="offer-scroll",
            ),
            classes="dialog offer-dialog",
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


class ThemeScreen(ModalScreen[str | None]):
    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("enter", "apply", "Apply"),
    ]

    def __init__(self, current_theme, original_theme):
        super().__init__()
        self.current_theme = current_theme
        self.original_theme = original_theme

    def compose(self) -> ComposeResult:
        theme_names = list(BUILTIN_THEMES)
        options = [
            Option(name.replace("-", " ").title(), id=name) for name in theme_names
        ]
        yield Vertical(
            Label("Theme"),
            OptionList(*options, id="theme-list"),
            Static(
                "Move to preview. Enter keeps, Esc restores.",
                id="theme-hint",
            ),
            classes="theme-dialog",
        )

    def on_mount(self):
        names = list(BUILTIN_THEMES)
        if self.current_theme in names:
            self.query_one("#theme-list", OptionList).highlighted = names.index(
                self.current_theme
            )

    def on_option_list_option_highlighted(self, event):
        if event.option_list.id != "theme-list":
            return
        theme = str(event.option.id)
        self.current_theme = theme
        self.app.theme = theme

    def action_cancel(self):
        self.app.theme = self.original_theme
        self.dismiss(None)

    def action_apply(self):
        self.dismiss(self.current_theme)


class QuitScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "confirm", "Exit"),
        Binding("n", "cancel", "Stay"),
        Binding("escape", "cancel", "Stay"),
    ]

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Exit DirectP2P?"),
            Static("Press y to exit or n to stay.", id="quit-message"),
            Horizontal(
                Button("Exit", id="confirm"),
                Button("Stay", id="cancel"),
                classes="quit-actions",
            ),
            classes="quit-dialog",
        )

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "confirm")

    def action_confirm(self):
        self.dismiss(True)

    def action_cancel(self):
        self.dismiss(False)


class ConflictScreen(ModalScreen[str]):
    BINDINGS = [Binding("escape", "rename", "Rename")]

    def __init__(self, name, destination):
        super().__init__()
        self.file_name = name
        self.destination = destination

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Name conflict"),
            VerticalScroll(
                Static(
                    "{} already exists at\n{}".format(self.file_name, self.destination),
                    id="conflict-message",
                ),
                id="conflict-scroll",
            ),
            Horizontal(
                Button("Overwrite", variant="error", id="overwrite"),
                Button("Rename", variant="primary", id="rename"),
                Button("Skip", id="skip"),
                classes="dialog-actions",
            ),
            classes="dialog",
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
        self.mode = "files"
        self._picked = None
        self._picked_text = ""

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Send files to {}".format(self.peer_name)),
            Input(placeholder="path1;path2", id="paths"),
            Horizontal(
                Button("Pick files", id="pick"),
                Button("Pick folder", id="pick-folder"),
                Button("Send", variant="primary", id="send"),
                Button("Cancel", id="cancel"),
                classes="dialog-actions",
            ),
            VerticalScroll(
                Static("", id="preview"),
                Static("", id="error"),
                id="preview-scroll",
            ),
            classes="dialog",
        )

    def _paths(self):
        raw = self.query_one("#paths", Input).value
        # Picked paths bypass the ';' split so a ';' in a real path is not a delimiter.
        if self._picked is not None and raw == self._picked_text:
            return list(self._picked)
        return [p.strip() for p in raw.replace("\n", ";").split(";") if p.strip()]

    def _set_paths(self, paths):
        self._picked = list(paths)
        self._picked_text = ";".join(paths)
        self.query_one("#paths", Input).value = self._picked_text

    def _start_preview(self, paths):
        if isinstance(paths, str):
            paths = [paths]
        paths = list(paths)
        try:
            self.query_one("#preview", Static).update("scanning...")
        except Exception:
            pass
        self.run_worker(self._preview(paths), exit_on_error=False)

    @staticmethod
    def _file_preview_lines(paths):
        total = 0
        names = []
        for path in paths:
            try:
                total += os.path.getsize(path)
            except OSError:
                pass
            names.append(os.path.basename(path) or path)
        lines = [
            "Files: {}   Size: {}".format(len(paths), _format_size(total)),
        ]
        lines.extend("  " + name for name in names[:20])
        if len(names) > 20:
            lines.append("  ... and {} more".format(len(names) - 20))
        return lines

    async def _preview(self, paths):
        try:
            if len(paths) == 1 and os.path.isdir(paths[0]):
                data = await asyncio.to_thread(
                    self.app.application.preview_folder, paths[0]
                )
                lines = [
                    "Folder: {}".format(data["root_name"]),
                    "Files: {}   Directories: {}   Size: {}".format(
                        data["file_count"],
                        data["directory_count"],
                        _format_size(data["total_size"]),
                    ),
                ]
                if data.get("skipped_symlinks"):
                    lines.append(
                        "Warning: {} symlink(s) skipped".format(
                            data["skipped_symlinks"]
                        )
                    )
                if data.get("header_bytes", 0) > data.get("limit_bytes", 0):
                    lines.append(
                        "Warning: offer is {} bytes, limit {} bytes; split the folder".format(
                            data["header_bytes"], data["limit_bytes"]
                        )
                    )
                files = data.get("files") or []
                if files:
                    lines.append("Files:")
                    lines.extend("  " + name for name in files[:20])
                    if len(files) > 20:
                        lines.append("  ... and {} more".format(len(files) - 20))
            else:
                lines = await asyncio.to_thread(self._file_preview_lines, paths)
        except Exception as exc:
            try:
                self.query_one("#error", Static).update(
                    "preview unavailable: {}".format(exc)
                )
            except Exception:
                pass
            return
        try:
            self.query_one("#preview", Static).update("\n".join(lines))
        except Exception:
            pass

    def _submit(self):
        paths = self._paths()
        if paths:
            self.dismiss(paths)

    def action_cancel(self):
        self.dismiss(None)

    def on_input_submitted(self, event):
        self._submit()

    def on_input_changed(self, event):
        if event.input.id != "paths":
            return
        raw = event.value
        if self._picked is not None and raw == self._picked_text:
            return
        candidates = [p.strip() for p in raw.replace("\n", ";").split(";") if p.strip()]
        if candidates and all(os.path.exists(p) for p in candidates):
            self._start_preview(candidates)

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
                self.mode = "files"
                self._set_paths(picked)
                self._start_preview(picked)
        elif button_id == "pick-folder":
            try:
                from src.picker import pick_directory

                picked = pick_directory(title="Select source folder")
            except Exception as exc:
                self.query_one("#error", Static).update(
                    "folder picker unavailable: {}".format(exc)
                )
                return
            if not picked:
                return
            self.mode = "folder"
            self._set_paths([picked])
            self._start_preview(picked)


class HistoryScreen(ModalScreen[None]):
    BINDINGS = [
        Binding("escape", "close", "Close"),
        Binding("a", "filter_all", "All"),
        Binding("s", "filter_sent", "Sent"),
        Binding("r", "filter_received", "Received"),
    ]

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Transfer history", id="history-title"),
            DataTable(id="history", cursor_type="row"),
            Button("Close", id="close"),
            classes="dialog",
        )

    def on_mount(self):
        table = self.query_one("#history", DataTable)
        table.add_columns("Date", "Name", "Direction", "Status", "Size", "Peer")
        self._fill_table(None)

    def _fill_table(self, direction):
        table = self.query_one("#history", DataTable)
        table.clear()
        for index, record in enumerate(self._records):
            if direction is not None and record.direction != direction:
                continue
            table.add_row(
                _format_date(record.transfer_time_ns),
                record.name or record.transfer_id,
                record.direction,
                Text(record.status, style=STATE_STYLE.get(record.status, "")),
                _format_size(record.size_bytes),
                record.peer_device_name or "",
                key=str(index),
            )
        names = {None: "All", "outgoing": "Sent", "incoming": "Received"}
        self.query_one("#history-title", Label).update(
            "Transfer history - {}   (a: All  s: Sent  r: Received)".format(
                names[direction]
            )
        )

    _records = []

    def on_button_pressed(self, event):
        self.dismiss(None)

    def action_close(self):
        self.dismiss(None)

    def action_filter_all(self):
        self._fill_table(None)

    def action_filter_sent(self):
        self._fill_table("outgoing")

    def action_filter_received(self):
        self._fill_table("incoming")

    def on_data_table_row_selected(self, event):
        event.stop()
        record = self._records[int(event.row_key.value)]
        self.app.push_screen(HistoryDetailScreen(record))


class HistoryDetailScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self, record):
        super().__init__()
        self.record = record

    def compose(self) -> ComposeResult:
        r = self.record
        lines = [
            "Name:      {}".format(r.name or "-"),
            "Type:      {}".format(r.extension or "-"),
            "Size:      {} ({} bytes)".format(_format_size(r.size_bytes), r.size_bytes),
            "Date:      {}".format(_format_date(r.transfer_time_ns)),
            "Direction: {}".format(r.direction),
            "Peer:      {}".format(r.peer_device_name or "-"),
            "Status:    {}".format(r.status),
            "Transfer:  {}".format(r.transfer_id),
        ]
        yield Vertical(
            Label("Transfer detail"),
            VerticalScroll(
                Static(Text("\n".join(lines)), id="detail-text"),
                id="detail-scroll",
            ),
            Button("Close", id="close"),
            classes="dialog",
        )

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
                classes="dialog-actions",
            ),
            Static("", id="note"),
            classes="dialog",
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


class DeviceListScreen(Screen):
    BINDINGS = [
        Binding("enter", "open_device", "Open"),
        Binding("r", "refresh", "Refresh"),
        Binding("h", "history", "History"),
        Binding("q", "quit_app", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        yield Header()

        yield VerticalScroll(
            Static("AVAILABLE DEVICES", classes="section-title"),
            DataTable(id="peers", cursor_type="row"),
            Static(
                "No devices found. Waiting for nearby devices...",
                id="devices-hint",
            ),
            Static("TRANSFER ACTIVITY", classes="section-title"),
            Container(
                Static(
                    "No active transfers\nYour transfers will appear here.",
                    id="transfer-activity",
                ),
                id="transfer-container",
            ),
            Static("DESTINATION", classes="section-title"),
            Horizontal(
                Input(
                    value=self.app.application.get_receive_dir(),
                    placeholder="Destination folder path",
                    id="destination",
                ),
                Button("Change Folder", id="btn-dest"),
                id="destination-container",
            ),
            id="device-body",
        )

        yield Footer()

    def on_mount(self):
        table = self.query_one("#peers", DataTable)
        table.add_columns("#", "Name", "IP", "Port", "Online")
        self._refresh()
        self.set_interval(1.0, self._refresh)

    def _refresh(self):
        self.app.refresh_devices()
        devices = self.app.devices
        table = self.query_one("#peers", DataTable)
        table.clear()
        for index, device in enumerate(devices, start=1):
            table.add_row(
                str(index),
                device.get("device_name") or "",
                device.get("ip") or "",
                str(device.get("tcp_port") or ""),
                "up" if device.get("online") else "down",
            )
        self.query_one("#devices-hint", Static).update(
            "select a device and press Enter"
            if devices
            else "No devices found. Waiting for nearby devices..."
        )
        destination = self.app.application.get_receive_dir()
        field = self.query_one("#destination", Input)
        if not field.has_focus and field.value != destination:
            field.value = destination

    def _selected_device(self):
        table = self.query_one("#peers", DataTable)
        index = table.cursor_row
        if index is None or index < 0 or index >= len(self.app.devices):
            return None
        return self.app.devices[index]

    def action_open_device(self):
        device = self._selected_device()
        if device is not None:
            self.app.open_main(device)

    def on_data_table_row_selected(self, event):
        event.stop()
        self.action_open_device()

    def action_refresh(self):
        self._refresh()

    def action_history(self):
        screen = HistoryScreen()
        screen._records = self.app.application.get_transfer_history()
        self.app.push_screen(screen)

    def on_button_pressed(self, event):
        if event.button.id == "btn-dest":
            self._pick_destination()

    def on_input_submitted(self, event):
        if event.input.id != "destination":
            return
        event.stop()
        path = event.value.strip()
        try:
            resolved = self.app.application.set_receive_dir(path)
        except Exception as exc:
            self.app.notify(str(exc), severity="error")
            return
        event.input.value = resolved
        event.input.blur()

    def _pick_destination(self):
        try:
            resolved = _choose_destination(self.app.application)
        except Exception as exc:
            self.app.notify(str(exc), severity="error")
            return
        if resolved is None:
            return
        self.query_one("#destination", Input).value = resolved

    def action_quit_app(self):
        self.app.push_screen(QuitScreen(), self.app.on_quit_confirmed)


class MainScreen(Screen):
    BINDINGS = [
        Binding("s", "send", "Send"),
        Binding("y", "accept", "Accept"),
        Binding("n", "reject", "Reject"),
        Binding("p", "pause", "Pause"),
        Binding("x", "cancel", "Cancel"),
        Binding("t", "retry", "Retry"),
        Binding("k", "skip", "Skip"),
        Binding("h", "history", "History"),
        Binding("escape", "back", "Devices"),
        Binding("q", "quit_app", "Quit"),
    ]

    def __init__(self, device):
        super().__init__()
        self.device = device

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Static(self._peer_label(), id="peer"),
            Static("starting", id="status"),
            Static("no active transfer", id="transfer"),
            RichLog(id="log", max_lines=200),
            Horizontal(
                Button("Send", variant="primary", id="btn-send"),
                Button("Accept", id="btn-accept"),
                Button("Pause", id="btn-pause"),
                Button("Folder", id="btn-folder"),
                Button("Devices", id="btn-back"),
                id="main-actions",
            ),
            Input(
                placeholder="type a command, e.g. help | dest --pick | pause",
                id="command",
            ),
            id="main-body",
        )
        yield Footer()

    def _peer_label(self):
        return "{} {}:{}".format(
            self.device.get("device_name") or "peer",
            self.device.get("ip") or "",
            self.device.get("tcp_port") or "",
        )

    def on_mount(self):
        self._refresh_transfer()
        self.set_interval(1.0, self._refresh_transfer)

    def write(self, text):
        try:
            self.query_one("#log", RichLog).write(text)
        except Exception:
            pass

    def _refresh_transfer(self):
        status = self.app.application.get_transfer_status()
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
            completed = sum(1 for f in files if f.get("file_state") == "Completed")
            active = next(
                (f for f in files if f.get("file_state") != "Completed"),
                files[-1] if files else None,
            )
            text = "{} {}% ({}/{} files) {}".format(
                session.get("session_state"),
                percent,
                completed,
                len(files),
                active.get("original_name") if active else "-",
            )
        else:
            text = "no active transfer"
        try:
            self.query_one("#transfer", Static).update(text)
            self.query_one("#status", Static).update(
                "busy={} direction={} error={}".format(
                    status.get("busy"),
                    status.get("direction") or "-",
                    status.get("last_error") or "-",
                )
            )
        except Exception:
            pass

    def on_button_pressed(self, event):
        button_id = event.button.id
        if button_id == "btn-send":
            self.action_send()
        elif button_id == "btn-accept":
            self.action_accept()
        elif button_id == "btn-pause":
            self.action_pause()
        elif button_id == "btn-folder":
            self._command_dest(["--pick"])
        elif button_id == "btn-back":
            self.action_back()

    def on_input_submitted(self, event):
        if event.input.id != "command":
            return
        line = event.value.strip()
        event.input.value = ""
        self.run_command(line)

    def run_command(self, line):
        try:
            parts = _split_command(line)
        except ValueError as exc:
            self.write("bad input: {}".format(exc))
            return
        if not parts:
            return
        command, args = parts[0], parts[1:]
        app = self.app.application
        try:
            if command == "help":
                self.write(HELP)
            elif command == "devices":
                self._command_devices()
            elif command == "send":
                self._command_send(args)
            elif command == "dest":
                self._command_dest(args)
            elif command == "accept":
                self.write("accepted" if app.accept_transfer() else "no pending offer")
            elif command == "reject":
                self.write("rejected" if app.reject_transfer() else "no pending offer")
            elif command == "conflict":
                if not args or args[0] not in ("overwrite", "rename", "skip"):
                    self.write("usage: conflict <overwrite|rename|skip>")
                else:
                    self.write(
                        "conflict resolved"
                        if app.resolve_conflict(args[0])
                        else "no pending conflict"
                    )
            elif command == "cancel":
                self.write(
                    "cancel requested"
                    if app.cancel_transfer()
                    else "no active transfer"
                )
            elif command == "pause":
                self.write(
                    "pausing" if app.pause_transfer() else "no active incoming transfer"
                )
            elif command == "retry":
                self.write("retry requested" if app.retry_file() else "no failed file")
            elif command == "skip":
                self.write("skip requested" if app.skip_file() else "no failed file")
            elif command == "resume":
                if not args:
                    self.write("usage: resume <transfer-id> [file-id]")
                else:
                    file_id = args[1] if len(args) > 1 else None
                    resumed = app.resume_transfer(args[0], file_id)
                    self.write(
                        "resuming"
                        if resumed
                        else "incoming session resumes when the sender reconnects"
                    )
            elif command == "pending":
                self._command_pending()
            elif command == "status":
                self._command_status()
            elif command == "history":
                self.action_history()
            elif command == "theme":
                self.app.push_screen(ThemeScreen(self.app.theme, self.app.theme))
            elif command == "back":
                self.action_back()
            elif command == "quit":
                self.app.exit()
            else:
                self.write("unknown command: {}".format(command))
        except Exception as exc:
            self.write(str(exc))

    def _command_devices(self):
        devices = self.app.application.get_devices()
        if not devices:
            self.write("no devices")
            return
        for index, device in enumerate(devices, start=1):
            self.write(
                "{}. {} {}:{} online={}".format(
                    index,
                    device.get("device_name"),
                    device.get("ip"),
                    device.get("tcp_port"),
                    device.get("online"),
                )
            )

    def _command_send(self, args):
        paths = args
        if paths == ["--pick"]:
            try:
                from src.picker import pick_files

                paths = pick_files()
            except Exception as exc:
                self.write("file picker unavailable: {}".format(exc))
                return
            if not paths:
                self.write("no files selected")
                return
        elif paths == ["--pick-folder"]:
            try:
                from src.picker import pick_directory

                selected = pick_directory(title="Select source folder")
            except Exception as exc:
                self.write("folder picker unavailable: {}".format(exc))
                return
            if not selected:
                self.write("no folder selected")
                return
            paths = [selected]
        elif not paths:
            self.write(
                "usage: send <path|folder> [path...] | send --pick | send --pick-folder"
            )
            return
        self._send_paths(paths)

    def _send_paths(self, paths):
        device_id = self.device["device_id"]
        peer = self.device.get("device_name")
        try:
            self.app.application.send_paths(device_id, paths)
        except Exception as exc:
            self.write(str(exc))
            return
        if len(paths) == 1 and os.path.isdir(paths[0]):
            self.write(
                "sending folder {} to {}".format(
                    os.path.basename(os.path.normpath(paths[0])), peer
                )
            )
        else:
            self.write("sending {} file(s) to {}".format(len(paths), peer))

    def _command_dest(self, args):
        app = self.app.application
        if not args:
            self.write("destination: {}".format(app.get_receive_dir()))
            return
        if args[0] == "--pick":
            try:
                resolved = _choose_destination(app)
            except Exception as exc:
                self.write("folder picker unavailable: {}".format(exc))
                return
            if resolved is None:
                self.write("no folder selected")
                return
            self.write("destination: {}".format(resolved))
            return
        if len(args) != 1:
            self.write("usage: dest [path|--pick]")
            return
        resolved = app.set_receive_dir(args[0])
        self.write("destination: {}".format(resolved))

    def _command_pending(self):
        pending = self.app.application.get_transfer_status().get("pending_offer")
        if not pending:
            self.write("no pending offer")
            return
        self.write(
            "pending transfer={} from={} files={}".format(
                pending.get("transfer_id"),
                pending.get("peer_device_id"),
                len(pending.get("files") or []),
            )
        )

    def _command_status(self):
        status = self.app.application.get_transfer_status()
        session = status.get("session") or {}
        self.write("busy: {}".format(status.get("busy")))
        self.write("direction: {}".format(status.get("direction") or "-"))
        self.write("transfer: {}".format(status.get("transfer_id") or "-"))
        self.write("state: {}".format(session.get("session_state") or "-"))
        self.write("destination: {}".format(self.app.application.get_receive_dir()))
        conflict = status.get("pending_conflict")
        if conflict:
            self.write(
                "pending_conflict: {} at {}".format(
                    conflict.get("name"), conflict.get("destination")
                )
            )
        offer = status.get("pending_offer")
        if offer:
            paths = offer.get("files") or []
            self.write(
                "pending_offer: root={} files={} first={}".format(
                    offer.get("root_name") or "-",
                    len(paths),
                    paths[0] if paths else "-",
                )
            )
        files = session.get("files") or []
        if files:
            active = next(
                (f for f in files if f.get("file_state") != "Completed"), files[-1]
            )
            self.write("active_file: {}".format(active.get("original_name") or "-"))
        self.write("last_error: {}".format(status.get("last_error") or "-"))

    def action_send(self):
        def done(paths):
            if not paths:
                return
            self._send_paths(paths)

        self.app.push_screen(SendScreen(self.device.get("device_name") or "peer"), done)

    def action_accept(self):
        if not self.app.application.accept_transfer():
            self.write("no pending offer")

    def action_reject(self):
        if not self.app.application.reject_transfer():
            self.write("no pending offer")

    def action_pause(self):
        if not self.app.application.pause_transfer():
            self.write("no active incoming transfer")

    def action_cancel(self):
        if self.app.application.cancel_transfer():
            self.write("cancel requested")
        else:
            self.write("no active transfer")

    def action_retry(self):
        if not self.app.application.retry_file():
            self.write("no failed file")

    def action_skip(self):
        if not self.app.application.skip_file():
            self.write("no failed file")

    def action_history(self):
        screen = HistoryScreen()
        screen._records = self.app.application.get_transfer_history()
        self.app.push_screen(screen)

    def action_back(self):
        self.app.open_devices()

    def action_quit_app(self):
        self.app.push_screen(QuitScreen(), self.app.on_quit_confirmed)


class DirectP2PApp(App):
    TITLE = "DirectP2P"
    BINDINGS = [
        Binding("q", "quit_app", "Quit"),
        Binding("ctrl+t", "theme", "Theme"),
    ]

    DEFAULT_CSS = """
    Screen {
        background: $background;
    }

    ModalScreen {
        align: center middle;
        padding: 1;
    }

    .section-title {
        color: $primary;
        text-style: bold;
        padding: 1 0 0 0;
        height: auto;
        width: 100%;
    }

    #device-body {
        width: 100%;
        height: 1fr;
    }

    #peers {
        height: auto;
        min-height: 4;
        max-height: 10;
        margin: 0;
        width: 100%;
    }

    #devices-hint {
        color: $text-muted;
        padding: 0;
        height: auto;
        min-height: 1;
        width: 100%;
    }

    #transfer-container {
        height: auto;
        min-height: 4;
        max-height: 7;
        border: round $surface-lighten-3;
        margin: 0;
        padding: 1;
        width: 100%;
    }

    #transfer-activity {
        width: 100%;
        height: auto;
        content-align: left middle;
    }

    #destination-container {
        height: auto;
        min-height: 3;
        width: 100%;
        margin: 0;
    }

    #destination {
        height: 3;
        width: 1fr;
        min-width: 0;
        border: round $surface-lighten-3;
        padding: 0 1;
        color: $text;
    }

    #btn-dest {
        width: auto;
        min-width: 14;
        height: 3;
        margin-left: 1;
    }

    #main-body {
        width: 100%;
        height: 1fr;
        padding: 0 1;
    }

    #peer, #status, #transfer {
        width: 100%;
        height: auto;
    }

    #log {
        width: 100%;
        height: 1fr;
        min-height: 3;
        border: round $surface-lighten-3;
    }

    #main-actions {
        width: 100%;
        height: auto;
        overflow-x: auto;
    }

    #main-actions Button {
        width: 1fr;
        min-width: 6;
        margin-right: 1;
    }

    #command {
        width: 100%;
        height: 3;
    }

    .dialog, .offer-dialog {
        width: 96%;
        max-width: 100%;
        height: 94%;
        max-height: 100%;
        border: round $surface-lighten-3;
        padding: 0 1;
        overflow: hidden;
    }

    .dialog Label, .dialog Static, .dialog Input, .offer-dialog Label {
        width: 100%;
    }

    .quit-dialog {
        width: 48;
        height: auto;
        max-width: 80%;
        border: round $surface-lighten-3;
        padding: 1 2;
        background: $surface;
    }

    .quit-dialog Label, .quit-dialog Static {
        width: 100%;
    }

    .quit-actions {
        width: 100%;
        height: auto;
        margin-top: 1;
    }

    .quit-actions Button {
        width: 1fr;
        max-width: 20;
        min-width: 12;
        height: 3;
        border: round $surface-lighten-3;
        background: $surface-lighten-2;
        color: $text;
        text-style: none;
        margin-right: 1;
    }

    .theme-dialog {
        width: 56;
        height: auto;
        max-width: 80%;
        border: round $surface-lighten-3;
        padding: 1 2;
        background: $surface;
    }

    .theme-dialog Label, .theme-dialog Static, .theme-dialog OptionList {
        width: 100%;
    }

    #theme-list {
        height: 18;
        max-height: 60%;
        margin: 1 0;
    }

    .quit-actions Button:focus {
        background-tint: white 10%;
    }

    .quit-actions #confirm {
        color: $error;
    }

    .dialog-actions, .offer-actions {
        width: 100%;
        height: auto;
        overflow-x: auto;
        margin-bottom: 1;
    }

    .dialog-actions Button, .offer-actions Button {
        width: 1fr;
        min-width: 6;
        margin-right: 1;
    }

    #offer-scroll, #preview-scroll, #detail-scroll, #conflict-scroll {
        width: 100%;
        height: 1fr;
        min-height: 1;
    }

    #offer-summary, #preview, #error, #detail-text, #conflict-message, #note {
        width: 100%;
        height: auto;
    }

    #paths {
        width: 100%;
        height: 3;
    }

    #history, #sessions {
        width: 100%;
        height: 1fr;
        min-height: 3;
    }

    #history-title {
        width: 100%;
        height: auto;
    }
    """

    def __init__(self, application):
        super().__init__()
        self.application = application
        self.devices = []
        self.main_screen = None
        self._transfer_start = {}

    def on_mount(self):
        self.application.subscribe_events(self._on_app_event)
        self.refresh_devices()
        self.open_devices()
        self._check_interrupted()

    def refresh_devices(self):
        self.devices = self.application.get_devices()
        return self.devices

    def open_devices(self):
        if isinstance(self.screen, MainScreen):
            self.pop_screen()
            self.main_screen = None
            return
        if not isinstance(self.screen, DeviceListScreen):
            self.push_screen(DeviceListScreen())

    def open_main(self, device):
        self.main_screen = MainScreen(device)
        self.push_screen(self.main_screen)

    def _call(self, func, *args):
        try:
            self.call_from_thread(func, *args)
        except Exception:
            pass

    def _on_app_event(self, event):
        self._call(self._handle_event, event)

    def _handle_event(self, event):
        if event.kind == "peers_changed":
            self.refresh_devices()
            if isinstance(self.screen, DeviceListScreen):
                self.screen._refresh()
            return
        if event.kind == "offer_received":
            self._ask_offer(event.data)
            return
        if event.kind == "conflict_received":
            self._ask_conflict(event.data)
            return
        if event.kind == "transfer_updated":
            self._show_transfer(event.data.get("session") or {})
            return
        if event.kind == "transfer_finished":
            error = event.data.get("error")
            status = event.data.get("status") or {}
            state = status.get("session_state") or ("Failed" if error else "Completed")
            text = "Transfer {}".format(state.lower())
            if error:
                text += ": {}".format(error)
            files = status.get("files") or []
            if files:
                completed = sum(1 for f in files if f.get("file_state") == "Completed")
                text += " ({}/{} file(s))".format(completed, len(files))
            self._set_transfer_text(text, state=state)
        if event.kind == "transfer_finished" and self.main_screen is not None:
            self.main_screen.write(
                "finished {} error={}".format(
                    event.data.get("direction"), event.data.get("error") or "-"
                )
            )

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
                data.get("root_name"),
                data.get("directory_count") or 0,
            ),
            done,
        )

    def _ask_conflict(self, data):
        def done(choice):
            self.application.resolve_conflict(choice or "rename")

        self.push_screen(
            ConflictScreen(data.get("name"), data.get("destination")), done
        )

    def _check_interrupted(self):
        sessions = self.application.get_resumable_sessions()
        if sessions:
            self.push_screen(InterruptedScreen(sessions))

    def _set_transfer_text(self, text, state=None):
        for screen in self.screen_stack:
            if isinstance(screen, DeviceListScreen):
                screen.query_one("#transfer-activity", Static).update(
                    Text(text, style=STATE_STYLE.get(state, ""))
                )

    def _show_transfer(self, session):
        files = session.get("files") or []
        total = sum(f.get("size_bytes") or 0 for f in files)
        done = sum(f.get("offset_bytes") or 0 for f in files)
        transfer_id = session.get("transfer_id")
        now = time.monotonic()
        start = self._transfer_start.setdefault(transfer_id, now)
        speed = done / max(now - start, 1e-9)
        percent = 100.0 if total == 0 else min(done / total * 100.0, 100.0)
        eta = 0 if speed == 0 or done >= total else int((total - done) / speed)
        filled = int(percent / 5)
        bar = "█" * filled + "░" * (20 - filled)

        verb = "Sending" if session.get("direction") == "outgoing" else "Receiving"
        active = next(
            (f for f in files if f.get("file_state") != "Completed"),
            files[-1] if files else None,
        )
        name = active.get("original_name") if active else "-"
        completed = sum(1 for f in files if f.get("file_state") == "Completed")
        if len(files) > 1:
            name += " (+{} files)".format(len(files) - 1)
        if len(files) != 1:
            name += " [{}/{} done]".format(completed, len(files))
        peer_id = session.get("peer_device_id")
        peer = next(
            (
                d.get("device_name")
                for d in self.devices
                if d.get("device_id") == peer_id
            ),
            peer_id,
        )

        state = session.get("session_state")
        self._set_transfer_text(
            "{}: {} ({})\nPeer: {}\n{} {:.0f}%   {:.1f} MB/s   ETA {:02d}:{:02d}".format(
                verb,
                name,
                state,
                peer,
                bar,
                percent,
                speed / 1048576.0,
                eta // 60,
                eta % 60,
            ),
            state,
        )

    def on_quit_confirmed(self, confirmed):
        if confirmed:
            self.exit()

    def action_theme(self):
        self.push_screen(ThemeScreen(self.theme, self.theme))

    def action_quit_app(self):
        self.push_screen(QuitScreen(), self.on_quit_confirmed)


def run_tui(application):
    DirectP2PApp(application).run()
