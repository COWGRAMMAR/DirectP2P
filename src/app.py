import os
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from src.network.discovery import DiscoveryService
from src.network.listener import PortUnavailable, TcpListener
from src.network.protocol import PROTOCOL_VERSION, send_message
from src.storage import TransferSessionDetail, open_storage
from src.storage.errors import StorageError
from src.transfer.receiver import Receiver
from src.transfer.sender import Sender, SenderCancelled
from src.transfer.state import FileState, SessionState


class ApplicationError(Exception):
    pass


class BusyError(ApplicationError):
    pass


class PeerUnavailableError(ApplicationError):
    pass


class NotRunningError(ApplicationError):
    pass


@dataclass(frozen=True)
class AppEvent:
    kind: str
    data: dict


def _resolve_device_name(override):
    if override:
        return override
    return (
        os.environ.get("DIRECTP2P_DEVICE_NAME")
        or os.environ.get("COMPUTERNAME")
        or "DirectP2P"
    )


def _normalize_allowed_dirs(allowed_dirs):
    if allowed_dirs is None:
        return None
    return [os.path.realpath(path) for path in allowed_dirs]


def _is_within_any(path, roots):
    target = os.path.normcase(os.path.realpath(path))
    for root in roots:
        normalized = os.path.normcase(os.path.realpath(root))
        try:
            if os.path.commonpath([target, normalized]) == normalized:
                return True
        except ValueError:
            continue
    return False


class Application:
    APPROVAL_TIMEOUT = 15
    POLL_INTERVAL = 1.0

    def __init__(
        self,
        db_path,
        *,
        receive_dir=None,
        device_name=None,
        tcp_port=38471,
        discovery=None,
        allowed_dirs=None,
        now_ns=time.time_ns,
    ):
        self._db_path = db_path
        self._receive_dir = receive_dir
        self._device_name = device_name
        self._tcp_port = tcp_port
        self._injected_discovery = discovery
        self._allowed_dirs = _normalize_allowed_dirs(allowed_dirs)
        self._now_ns = now_ns

        self._lock = threading.Lock()
        self._running = False
        self._storage = None
        self._device_id = None
        self._listener = None
        self._discovery = None
        self._stop_event = threading.Event()
        self._poller_thread = None
        self._worker_thread = None

        self._active_direction = None
        self._active_conn = None
        self._active_transfer_id = None
        self._outgoing_socket = None
        self._pending = None
        self._pending_conflict = None
        self._control = None
        self._last_error = None

        self._subscribers = []
        self._poller_peers = None
        self._poller_session = None

    def set_receive_dir(self, path):
        if not path:
            raise ApplicationError("destination path is required")
        resolved = Path(path).expanduser()
        if not resolved.is_absolute():
            resolved = Path.cwd() / resolved
        try:
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ApplicationError(f"cannot create destination: {exc}") from exc
        with self._lock:
            self._receive_dir = resolved
        return str(resolved)

    def get_receive_dir(self):
        with self._lock:
            configured = self._receive_dir
        if configured is not None:
            return str(configured)
        override = os.environ.get("DIRECTP2P_RECEIVE_DIR")
        if override:
            return override
        return str(Path.home() / "Downloads" / "DirectP2P")

    def start(self):
        with self._lock:
            if self._running:
                return

        storage = open_storage(self._db_path)
        listener = None
        discovery = None
        try:
            device_id = storage.initialize_device_id()
            self._reconcile_startup(storage, device_id)
            name = _resolve_device_name(self._device_name)
            with self._lock:
                self._storage = storage
                self._device_id = device_id
                self._device_name = name

            listener = TcpListener(
                port=self._tcp_port,
                host="0.0.0.0",
                on_offer=self._on_offer,
                is_busy=self.is_busy,
            )
            listener.start()
            discovery = self._injected_discovery or DiscoveryService(
                device_id, name, self._tcp_port
            )
            discovery.start()
        except BaseException:
            if discovery is not None:
                try:
                    discovery.stop()
                except Exception:
                    pass
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
            with self._lock:
                self._storage = None
            storage.close()
            raise

        with self._lock:
            self._listener = listener
            self._discovery = discovery
            self._poller_peers = None
            self._poller_session = None
            self._running = True
            self._stop_event.clear()

        poller = threading.Thread(target=self._poll_loop, daemon=True)
        with self._lock:
            self._poller_thread = poller
        poller.start()

    def shutdown(self):
        with self._lock:
            if not self._running and self._storage is None and self._listener is None:
                return
            self._running = False
            pending = self._pending
            if pending is not None:
                pending["decision"] = False
                pending["event"].set()
            pending_conflict = self._pending_conflict
            if pending_conflict is not None:
                pending_conflict["decision"] = "skip"
                pending_conflict["event"].set()
            conn = self._active_conn
            sock = self._outgoing_socket
            control = self._control
            stop_event = self._stop_event
            poller = self._poller_thread
            worker = self._worker_thread
            listener = self._listener
            discovery = self._discovery
            storage = self._storage

        if control is not None:
            control["cancel_event"].set()
            decision = control.get("decision")
            if decision is not None:
                decision["value"] = "cancel"
                decision["event"].set()
        self._close_quietly(conn)
        self._close_quietly(sock)
        stop_event.set()
        if poller is not None:
            poller.join(timeout=2)
        if discovery is not None:
            try:
                discovery.stop()
            except Exception:
                pass
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
        if worker is not None:
            worker.join(timeout=5)
        if storage is not None:
            try:
                storage.close()
            except Exception:
                pass

        with self._lock:
            self._storage = None
            self._listener = None
            self._discovery = None
            self._poller_thread = None
            self._worker_thread = None
            self._active_conn = None
            self._active_transfer_id = None
            self._outgoing_socket = None
            self._active_direction = None
            self._pending = None
            self._pending_conflict = None
            self._control = None

    @staticmethod
    def _close_quietly(sock):
        if sock is None:
            return
        try:
            sock.close()
        except Exception:
            pass

    def _reconcile_startup(self, storage, device_id):
        now = self._now_ns()
        try:
            sessions = storage.get_sessions_by_state(
                SessionState.Transferring, local_device_id=device_id
            )
        except StorageError:
            return
        for detail in sessions:
            transfer_id = detail.transfer.transfer_id
            try:
                storage.update_session_state(
                    transfer_id, SessionState.Interrupted, updated_at_ns=now
                )
            except StorageError:
                continue
            for record in detail.files:
                # Only Transferring has a legal edge to Interrupted; a Verifying
                # file stays put and is re-verified when the session resumes.
                if record.file_state != FileState.Transferring:
                    continue
                try:
                    storage.update_file_state(
                        record.file_id, FileState.Interrupted, updated_at_ns=now
                    )
                except StorageError:
                    pass

    def is_busy(self):
        with self._lock:
            return self._active_direction is not None

    def get_devices(self):
        return self._peers_snapshot() or []

    def _peers_snapshot(self):
        with self._lock:
            discovery = self._discovery
        if discovery is None:
            return []
        try:
            items = dict(discovery.peers)
        except RuntimeError:
            return None
        devices = []
        for device_id, peer in items.items():
            devices.append(
                {
                    "device_id": device_id,
                    "device_name": peer.get("device_name"),
                    "ip": peer.get("ip"),
                    "tcp_port": peer.get("tcp_port"),
                    "online": peer.get("online"),
                }
            )
        return devices

    def send_files(self, device_id, paths):
        with self._lock:
            running = self._running
            self._last_error = None
        if not running:
            raise NotRunningError("application is not running")

        peers = self._peers_snapshot() or []
        peer = next((p for p in peers if p["device_id"] == device_id), None)
        if peer is None or not peer.get("online"):
            raise PeerUnavailableError("peer unavailable: " + str(device_id))

        paths = list(paths)
        if not paths or not all(os.path.isfile(p) for p in paths):
            raise ApplicationError("file paths must be existing files")

        allowed = self._allowed_dirs
        if allowed is not None:
            outside = [p for p in paths if not _is_within_any(p, allowed)]
            if outside:
                raise ApplicationError(
                    "path outside allowed directories: " + outside[0]
                )

        if not self._claim("outgoing"):
            raise BusyError("a transfer session is already active")

        host = peer["ip"]
        port = peer["tcp_port"]
        worker = threading.Thread(
            target=self._send_worker,
            args=(device_id, host, port, paths, None, peer.get("device_name")),
            daemon=True,
        )
        with self._lock:
            self._worker_thread = worker
        try:
            worker.start()
        except BaseException:
            self._release("outgoing")
            raise

    def resume_transfer(self, transfer_id, file_id=None):
        with self._lock:
            running = self._running
            storage = self._storage
        if not running:
            raise NotRunningError("application is not running")
        try:
            detail = storage.get_transfer_session(transfer_id)
        except StorageError as exc:
            raise ApplicationError("unknown transfer: " + str(transfer_id)) from exc

        transfer = detail.transfer
        if transfer.direction != "outgoing":
            with self._lock:
                direction = self._active_direction
                active_id = self._active_transfer_id
                control = self._control
            if (
                direction == "incoming"
                and active_id == transfer_id
                and control is not None
                and transfer.session_state == SessionState.Paused
            ):
                decision = control.get("decision")
                if decision is not None:
                    decision["value"] = "resume"
                    decision["event"].set()
                    return True
            # An incoming session without a live pause resumes when the
            # sender reconnects; the receiver cannot open that connection.
            return False
        if transfer.session_state not in (
            SessionState.Paused,
            SessionState.Interrupted,
            SessionState.Failed,
        ):
            raise ApplicationError(
                "transfer is not resumable: " + transfer.session_state.value
            )

        if file_id is not None:
            selected = [f for f in detail.files if f.file_id == file_id]
            if not selected:
                raise ApplicationError("file not in transfer: " + str(file_id))
            # Resuming one file would still let the sender complete the session,
            # so require the other files to be finished first.
            if any(
                f.file_id != file_id and f.file_state != FileState.Completed
                for f in detail.files
            ):
                raise ApplicationError(
                    "resume the whole session; other files are still resumable"
                )
            detail = TransferSessionDetail(transfer=transfer, files=selected)

        peer_id = transfer.peer_device_id
        peers = self._peers_snapshot() or []
        peer = next((p for p in peers if p["device_id"] == peer_id), None)
        if peer is None or not peer.get("online"):
            raise PeerUnavailableError("peer unavailable: " + str(peer_id))

        if not self._claim("outgoing"):
            raise BusyError("a transfer session is already active")

        worker = threading.Thread(
            target=self._send_worker,
            args=(
                peer_id,
                peer["ip"],
                peer["tcp_port"],
                None,
                detail,
                peer.get("device_name"),
            ),
            daemon=True,
        )
        with self._lock:
            self._worker_thread = worker
        try:
            worker.start()
        except BaseException:
            self._release("outgoing")
            raise
        return True

    def _send_worker(
        self, device_id, host, port, paths, resume=None, receiver_device_name=None
    ):
        with self._lock:
            self._active_transfer_id = (
                resume.transfer.transfer_id if resume is not None else None
            )
            self._poller_session = None
        storage = None
        transfer_id = resume.transfer.transfer_id if resume is not None else None
        error = None
        cancelled = False
        try:
            storage = open_storage(self._db_path)
            sender = Sender(storage, device_id=self._device_id, connect=self._connect)

            def on_session_started(new_transfer_id):
                with self._lock:
                    self._active_transfer_id = new_transfer_id
                    self._last_error = None

            result = sender.send(
                host,
                port,
                paths,
                receiver_device_id=device_id,
                resume=resume,
                receiver_device_name=receiver_device_name,
                on_session_started=on_session_started,
            )
            transfer_id = result.transfer_id
            with self._lock:
                self._active_transfer_id = transfer_id
                self._last_error = None
        except SenderCancelled as exc:
            cancelled = True
            transfer_id = exc.transfer_id
            with self._lock:
                self._last_error = None
                if resume is None:
                    self._active_transfer_id = None
        except Exception as exc:
            transfer_id = getattr(exc, "transfer_id", None)
            error = "{}: {}".format(type(exc).__name__, exc)
            with self._lock:
                self._last_error = error
                if resume is None:
                    self._active_transfer_id = None
        finally:
            if storage is not None:
                try:
                    storage.close()
                except Exception:
                    pass
            with self._lock:
                self._outgoing_socket = None
            self._release("outgoing")
            self._emit(
                "transfer_finished",
                {
                    "transfer_id": transfer_id,
                    "direction": "outgoing",
                    "status": {"session_state": "Cancelled"} if cancelled else None,
                    "error": error,
                },
            )

    def _connect(self, addr, timeout):
        sock = socket.create_connection(addr, timeout)
        with self._lock:
            self._outgoing_socket = sock
        return sock

    def _on_offer(self, header, conn):
        with self._lock:
            running = self._running
        if not running:
            transfer_id = (
                header.get("transfer_id") if isinstance(header, dict) else None
            )
            if isinstance(transfer_id, str) and transfer_id:
                try:
                    send_message(
                        conn,
                        {
                            "type": "REJECT",
                            "protocol_version": PROTOCOL_VERSION,
                            "transfer_id": transfer_id,
                            "reason": "BUSY",
                        },
                    )
                except Exception:
                    pass
            self._close_quietly(conn)
            return

        with self._lock:
            self._last_error = None

        if not self._claim("incoming"):
            transfer_id = header.get("transfer_id")
            try:
                send_message(
                    conn,
                    {
                        "type": "REJECT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": transfer_id,
                        "reason": "BUSY",
                    },
                )
            except Exception:
                pass
            self._close_quietly(conn)
            return

        transfer_id = header.get("transfer_id")
        control = {
            "cancel_event": threading.Event(),
            "pause_event": threading.Event(),
            "decision": {"event": threading.Event(), "value": None},
        }
        with self._lock:
            self._control = control
        storage = None
        summary = None
        error = None
        try:
            storage = open_storage(self._db_path)
            receiver = Receiver(
                storage,
                device_id=self._device_id,
                base_dir=self._receive_dir,
                approve=self._approve,
                on_name_conflict=self._on_conflict,
                now_ns=self._now_ns,
                control=control,
                peer_name=lambda sender_id: next(
                    (
                        p.get("device_name")
                        for p in (self._peers_snapshot() or [])
                        if p["device_id"] == sender_id
                    ),
                    None,
                ),
            )
            with self._lock:
                self._active_conn = conn
                self._active_transfer_id = transfer_id
            error = receiver.on_offer(header, conn)
        except Exception as exc:
            error = exc
        finally:
            if storage is not None:
                try:
                    summary = self._summarize(storage.get_transfer_session(transfer_id))
                except StorageError:
                    summary = None
                try:
                    storage.close()
                except Exception:
                    pass
            with self._lock:
                self._active_conn = None
                self._active_transfer_id = None
            self._release("incoming")
            self._emit(
                "transfer_finished",
                {
                    "transfer_id": transfer_id,
                    "direction": "incoming",
                    "status": summary,
                    "error": None
                    if error is None
                    else "{}: {}".format(type(error).__name__, error),
                },
            )

    def _approve(self, offer):
        files = [
            {
                "file_id": f.file_id,
                "name": f.name,
                "size": f.size,
                "sha256": f.sha256,
            }
            for f in offer.files
        ]
        pending = {
            "transfer_id": offer.transfer_id,
            "peer_device_id": offer.sender_device_id,
            "files": files,
            "event": threading.Event(),
            "decision": None,
        }
        with self._lock:
            self._pending = pending
        self._emit(
            "offer_received",
            {
                "transfer_id": offer.transfer_id,
                "peer_device_id": offer.sender_device_id,
                "files": files,
            },
        )
        pending["event"].wait(self.APPROVAL_TIMEOUT)
        with self._lock:
            decision = pending["decision"]
            self._pending = None
        return bool(decision)

    def _on_conflict(self, file, destination):
        pending = {
            "file_id": file.file_id,
            "name": file.name,
            "destination": str(destination),
            "event": threading.Event(),
            "decision": None,
        }
        with self._lock:
            self._pending_conflict = pending
        self._emit(
            "conflict_received",
            {
                "file_id": file.file_id,
                "name": file.name,
                "destination": str(destination),
            },
        )
        pending["event"].wait(self.APPROVAL_TIMEOUT)
        with self._lock:
            decision = pending["decision"]
            self._pending_conflict = None
        if decision in ("overwrite", "rename", "skip"):
            return decision
        return "rename"

    def resolve_conflict(self, choice):
        if choice not in ("overwrite", "rename", "skip"):
            raise ApplicationError("conflict choice must be overwrite, rename, or skip")
        with self._lock:
            pending = self._pending_conflict
            if pending is None:
                return False
            pending["decision"] = choice
            pending["event"].set()
            return True

    def accept_transfer(self):
        return self._decide(True)

    def reject_transfer(self):
        return self._decide(False)

    def _decide(self, decision):
        with self._lock:
            pending = self._pending
            if pending is None:
                return False
            pending["decision"] = decision
            pending["event"].set()
            return True

    def pause_transfer(self):
        with self._lock:
            direction = self._active_direction
            control = self._control
            started = self._storage is not None
        if direction != "incoming" or control is None or not started:
            return False
        event = control.get("pause_event")
        if event is None:
            return False
        event.set()
        return True

    def cancel_transfer(self):
        with self._lock:
            if self._active_direction is None or self._active_direction != "incoming":
                return False
            pending = self._pending
            control = self._control
            if pending is not None:
                pending["decision"] = False
                pending["event"].set()
                return True
        if control is None:
            return False
        control["cancel_event"].set()
        decision = control.get("decision")
        if decision is not None:
            decision["value"] = "cancel"
            decision["event"].set()
        return True

    def retry_file(self):
        return self._request_decision("retry")

    def skip_file(self):
        return self._request_decision("skip")

    def _request_decision(self, value):
        with self._lock:
            direction = self._active_direction
            transfer_id = self._active_transfer_id
            control = self._control
            started = self._storage is not None
        if direction != "incoming" or transfer_id is None or control is None:
            return False
        if not started:
            return False
        try:
            storage = open_storage(self._db_path)
            try:
                detail = storage.get_transfer_session(transfer_id)
            finally:
                storage.close()
        except StorageError:
            return False
        if not any(f.file_state == FileState.Failed for f in detail.files):
            return False
        decision = control["decision"]
        decision["value"] = value
        decision["event"].set()
        return True

    def get_transfer_status(self):
        with self._lock:
            direction = self._active_direction
            transfer_id = self._active_transfer_id
            pending = self._pending
            pending_conflict = self._pending_conflict
            last_error = self._last_error
            started = self._storage is not None

        pending_offer = None
        if pending is not None:
            pending_offer = {
                "transfer_id": pending["transfer_id"],
                "peer_device_id": pending["peer_device_id"],
                "files": [f["name"] for f in pending["files"]],
            }

        conflict = None
        if pending_conflict is not None:
            conflict = {
                "file_id": pending_conflict["file_id"],
                "name": pending_conflict["name"],
                "destination": pending_conflict["destination"],
            }

        session = None
        if started and transfer_id:
            try:
                storage = open_storage(self._db_path)
                try:
                    session = self._summarize(storage.get_transfer_session(transfer_id))
                finally:
                    storage.close()
            except StorageError:
                session = None

        return {
            "busy": direction is not None,
            "direction": direction,
            "transfer_id": transfer_id,
            "pending_offer": pending_offer,
            "pending_conflict": conflict,
            "session": session,
            "last_error": last_error,
        }

    def get_transfer_history(self, *, direction=None, limit=None):
        with self._lock:
            started = self._storage is not None
        if not started:
            return []
        storage = open_storage(self._db_path)
        try:
            return storage.list_transfer_history(direction=direction, limit=limit)
        finally:
            storage.close()

    def get_resumable_sessions(self):
        with self._lock:
            started = self._storage is not None
            device_id = self._device_id
        if not started:
            return []
        storage = open_storage(self._db_path)
        try:
            return [
                self._summarize(detail)
                for detail in storage.get_resumable_sessions(local_device_id=device_id)
            ]
        finally:
            storage.close()

    def subscribe_events(self, callback):
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe():
            with self._lock:
                try:
                    self._subscribers.remove(callback)
                except ValueError:
                    pass

        return unsubscribe

    def _emit(self, kind, data):
        event = AppEvent(kind, data)
        with self._lock:
            subscribers = list(self._subscribers)
        for callback in subscribers:
            try:
                callback(event)
            except Exception:
                pass

    def _claim(self, direction):
        with self._lock:
            if self._active_direction is not None:
                return False
            self._active_direction = direction
            return True

    def _release(self, direction):
        with self._lock:
            if self._active_direction == direction:
                self._active_direction = None
            if self._active_direction is None:
                self._control = None

    def _poll_loop(self):
        storage = None
        try:
            storage = open_storage(self._db_path)
            while not self._stop_event.wait(self.POLL_INTERVAL):
                peers = self._peers_snapshot()
                if peers is not None and peers != self._poller_peers:
                    self._poller_peers = peers
                    self._emit("peers_changed", {"devices": peers})

                with self._lock:
                    transfer_id = self._active_transfer_id
                if not transfer_id:
                    continue
                try:
                    summary = self._summarize(storage.get_transfer_session(transfer_id))
                except StorageError:
                    continue
                if summary != self._poller_session:
                    self._poller_session = summary
                    self._emit(
                        "transfer_updated",
                        {"transfer_id": transfer_id, "session": summary},
                    )
        except Exception:
            pass
        finally:
            if storage is not None:
                try:
                    storage.close()
                except Exception:
                    pass

    @staticmethod
    def _summarize(detail):
        transfer = detail.transfer
        return {
            "transfer_id": transfer.transfer_id,
            "session_state": transfer.session_state.value,
            "direction": transfer.direction,
            "peer_device_id": transfer.peer_device_id,
            "last_error_code": transfer.last_error_code,
            "last_error_message": transfer.last_error_message,
            "files": [
                {
                    "file_id": f.file_id,
                    "original_name": f.original_name,
                    "final_name": f.final_name,
                    "file_state": f.file_state.value,
                    "size_bytes": f.size_bytes,
                    "offset_bytes": f.offset_bytes,
                }
                for f in detail.files
            ],
        }
