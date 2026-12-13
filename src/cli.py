import os
import shlex
import sys
import threading

from src.app import ApplicationError

HELP = (
    "commands: devices | send <peer-index> <path> [path...] | accept | reject | "
    "cancel | retry | skip | resume <transfer-id> [file-id] | pending | status | "
    "history [n] | help | quit"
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
        write("usage: send <peer-index> <path> [path...]")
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
    app.send_files(device["device_id"], args[1:])
    write("sending {} file(s) to {}".format(len(args) - 1, device.get("device_name")))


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

    def write(line):
        with lock:
            stdout.write(line + "\n")
            stdout.flush()

    def on_event(event):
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
            elif command == "send":
                _cmd_send(app, args, write)
            elif command == "accept":
                write("accepted" if app.accept_transfer() else "no pending offer")
            elif command == "reject":
                write("rejected" if app.reject_transfer() else "no pending offer")
            elif command == "cancel":
                write(
                    "cancelled"
                    if app.cancel_transfer()
                    else "no active incoming transfer"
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
