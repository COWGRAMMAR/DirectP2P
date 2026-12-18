import os
import shlex
import sys
import threading
import time

from src.app import ApplicationError

HELP = (
    "commands: devices | dest [path|--pick] | "
    "send <peer-index> <path|folder> [path...] | "
    "send <peer-index> --pick | send <peer-index> --pick-folder | "
    "sendfolder <peer-index> [path|--pick] | "
    "accept | reject | "
    "conflict <overwrite|rename|skip> | cancel | pause | retry | skip | "
    "resume <transfer-id> [file-id] | pending | status | history [n] | "
    "help | quit"
)


def _split(line):
    if os.name == "nt":
        parts = shlex.split(line, posix=False)
        return [
            token[1:-1]
            if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'"
            else token
            for token in parts
        ]
    return shlex.split(line)


def _format_event(event):
    data = event.data
    if event.kind == "peers_changed":
        return "[event] peers: {} device(s)".format(len(data.get("devices") or []))
    if event.kind == "offer_received":
        return "[event] offer from {} transfer={} files={}".format(
            data.get("peer_device_id"),
            data.get("transfer_id"),
            len(data.get("files") or []),
        )
    if event.kind == "conflict_received":
        return "[event] name conflict: {} already exists at {}".format(
            data.get("name"), data.get("destination")
        )
    if event.kind == "transfer_updated":
        session = data.get("session") or {}
        return "[event] transfer {} state={}".format(
            data.get("transfer_id"), session.get("session_state")
        )
    if event.kind == "transfer_finished":
        return "[event] finished {} transfer={} error={}".format(
            data.get("direction"),
            data.get("transfer_id"),
            data.get("error") or "-",
        )
    return None


def _format_progress(session, state):
    files = session.get("files") or []
    total = sum(f.get("size_bytes") or 0 for f in files)
    done = sum(f.get("offset_bytes") or 0 for f in files)
    transfer_id = session.get("transfer_id")
    now = time.monotonic()
    start = state.setdefault(transfer_id, now)
    elapsed = max(now - start, 1e-9)
    speed = done / elapsed
    percent = 100.0 if total == 0 else min(done / total * 100.0, 100.0)
    eta = 0.0 if speed == 0 or done >= total else (total - done) / speed
    return "[progress] transfer {} {:.0f}% {:.1f} KiB/s eta {:.0f}s".format(
        transfer_id, percent, speed / 1024.0, eta
    )


def _cmd_devices(app, write):
    devices = app.get_devices()
    if not devices:
        write("no devices")
        return
    for index, device in enumerate(devices, start=1):
        write(
            "{}. {} {}:{} online={}".format(
                index,
                device.get("device_name"),
                device.get("ip"),
                device.get("tcp_port"),
                device.get("online"),
            )
        )


def _cmd_send(app, args, write):
    if len(args) < 2:
        write(
            "usage: send <peer-index> <path|folder> [path...] | "
            "send <peer-index> --pick | send <peer-index> --pick-folder"
        )
        return
    try:
        index = int(args[0])
    except ValueError:
        write("peer index must be a number: {}".format(args[0]))
        return
    devices = app.get_devices()
    if index < 1 or index > len(devices):
        write("no peer at index {}".format(index))
        return
    device = devices[index - 1]
    paths = args[1:]
    if paths == ["--pick"]:
        try:
            from src.picker import pick_files

            paths = pick_files()
        except Exception as exc:
            write("file picker unavailable: {}".format(exc))
            return
        if not paths:
            write("no files selected")
            return
    elif paths == ["--pick-folder"]:
        try:
            from src.picker import pick_directory

            selected = pick_directory("Select folder to send")
        except Exception as exc:
            write("folder picker unavailable: {}".format(exc))
            return
        if not selected:
            write("no folder selected")
            return
        paths = [selected]
    folders = [path for path in paths if os.path.isdir(path)]
    if folders:
        if len(paths) > 1:
            write("send accepts either files or one folder, not both")
            return
        app.send_folder(device["device_id"], folders[0])
        write("sending folder {} to {}".format(folders[0], device.get("device_name")))
        return
    app.send_paths(device["device_id"], paths)
    write("sending {} file(s) to {}".format(len(paths), device.get("device_name")))


def _cmd_sendfolder(app, args, write):
    try:
        index = int(args[0])
    except (IndexError, ValueError):
        write("usage: sendfolder <peer-index> [path|--pick]")
        return
    devices = app.get_devices()
    if index < 1 or index > len(devices):
        write("no peer at index {}".format(index))
        return
    device = devices[index - 1]
    arg = args[1] if len(args) > 1 else "--pick"
    if arg == "--pick":
        try:
            from src.picker import pick_directory

            selected = pick_directory(title="Select source folder")
        except Exception as exc:
            write("folder picker unavailable: {}".format(exc))
            return
        if not selected:
            write("no folder selected")
            return
        folder = selected
    else:
        folder = arg
    app.send_paths(device["device_id"], [folder])
    write("sending folder {} to {}".format(folder, device.get("device_name")))


def _cmd_dest(app, args, write):
    if not args:
        write("destination: {}".format(app.get_receive_dir()))
        return
    if args[0] == "--pick":
        try:
            from src.picker import pick_directory

            selected = pick_directory()
        except Exception as exc:
            write("folder picker unavailable: {}".format(exc))
            return
        if not selected:
            write("no folder selected")
            return
        path = selected
    elif len(args) == 1:
        path = args[0]
    else:
        write("usage: dest [path|--pick]")
        return
    resolved = app.set_receive_dir(path)
    write("destination: {}".format(resolved))


def _cmd_pending(app, write):
    pending = app.get_transfer_status().get("pending_offer")
    if not pending:
        write("no pending offer")
        return
    write(
        "pending transfer={} from={} files={}".format(
            pending.get("transfer_id"),
            pending.get("peer_device_id"),
            len(pending.get("files") or []),
        )
    )


def _cmd_status(app, write):
    status = app.get_transfer_status()
    session = status.get("session") or {}
    write("busy: {}".format(status.get("busy")))
    write("direction: {}".format(status.get("direction") or "-"))
    write("transfer: {}".format(status.get("transfer_id") or "-"))
    write("state: {}".format(session.get("session_state") or "-"))
    write("destination: {}".format(app.get_receive_dir()))
    conflict = status.get("pending_conflict")
    if conflict:
        write(
            "pending_conflict: {} at {}".format(
                conflict.get("name"), conflict.get("destination")
            )
        )
    write("last_error: {}".format(status.get("last_error") or "-"))


def _cmd_history(app, args, write):
    limit = None
    if args and args[0].isdigit() and int(args[0]) > 0:
        limit = int(args[0])
    records = app.get_transfer_history(limit=limit)
    if not records:
        write("no history")
        return
    for record in records:
        write(
            "{} direction={} status={} size={} peer={}".format(
                record.name or record.transfer_id,
                record.direction,
                record.status,
                record.size_bytes,
                record.peer_device_name,
            )
        )


def run_cli(app, *, stdin=sys.stdin, stdout=sys.stdout):
    lock = threading.Lock()
    progress_state = {}

    def write(line):
        with lock:
            stdout.write(line + "\n")
            stdout.flush()

    def on_event(event):
        if event.kind == "transfer_updated":
            write(_format_progress(event.data.get("session") or {}, progress_state))
            return
        line = _format_event(event)
        if line is not None:
            write(line)

    app.subscribe_events(on_event)

    while True:
        with lock:
            stdout.write("> ")
            stdout.flush()
        line = stdin.readline()
        if not line:
            return
        try:
            parts = _split(line)
        except ValueError as exc:
            write("bad input: {}".format(exc))
            continue
        if not parts:
            continue

        command, args = parts[0], parts[1:]
        try:
            if command == "devices":
                _cmd_devices(app, write)
            elif command == "dest":
                _cmd_dest(app, args, write)
            elif command == "send":
                _cmd_send(app, args, write)
            elif command == "sendfolder":
                _cmd_sendfolder(app, args, write)
            elif command == "accept":
                write("accepted" if app.accept_transfer() else "no pending offer")
            elif command == "reject":
                write("rejected" if app.reject_transfer() else "no pending offer")
            elif command == "conflict":
                if not args or args[0] not in ("overwrite", "rename", "skip"):
                    write("usage: conflict <overwrite|rename|skip>")
                else:
                    write(
                        "conflict resolved"
                        if app.resolve_conflict(args[0])
                        else "no pending conflict"
                    )
            elif command == "cancel":
                write(
                    "cancel requested"
                    if app.cancel_transfer()
                    else "no active incoming transfer"
                )
            elif command == "pause":
                write(
                    "pausing" if app.pause_transfer() else "no active incoming transfer"
                )
            elif command == "retry":
                write("retry requested" if app.retry_file() else "no failed file")
            elif command == "skip":
                write("skip requested" if app.skip_file() else "no failed file")
            elif command == "resume":
                if not args:
                    write("usage: resume <transfer-id> [file-id]")
                else:
                    file_id = args[1] if len(args) > 1 else None
                    resumed = app.resume_transfer(args[0], file_id)
                    write(
                        "resuming"
                        if resumed
                        else "incoming session resumes when the sender reconnects"
                    )
            elif command == "pending":
                _cmd_pending(app, write)
            elif command == "status":
                _cmd_status(app, write)
            elif command == "history":
                _cmd_history(app, args, write)
            elif command == "help":
                write(HELP)
            elif command == "quit":
                app.shutdown()
                write("bye")
                return
            else:
                write("unknown command: {}".format(command))
        except ApplicationError as exc:
            write(str(exc))
