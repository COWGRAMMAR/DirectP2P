import os
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.default_paths import default_receive_dir
from src.file_integrity import sha256_file
from src.network.protocol import (
    PROTOCOL_VERSION,
    RESUME_TIMEOUT,
    ProtocolError,
    recv_message,
    send_message,
)
from src.storage.errors import StorageError, StorageNotFoundError
from src.storage.models import TransferFileRecord, TransferRecord
from src.transfer.state import (
    FileEvent,
    FileState,
    SessionEvent,
    SessionState,
    StateTransitionError,
    file_transition,
    session_transition,
)


class ReceiverError(Exception):
    pass


class OfferValidationError(ReceiverError):
    pass


class ProtocolViolation(ReceiverError):
    pass


@dataclass(frozen=True)
class OfferFile:
    file_id: str
    name: str
    size: int
    sha256: str
    relative_path: str | None = None

    @property
    def path(self):
        return self.relative_path or self.name


@dataclass(frozen=True)
class Offer:
    transfer_id: str
    sender_device_id: str
    receiver_device_id: str
    files: tuple
    root_name: str | None = None
    directories: tuple[str, ...] = ()


class _SkipOffer(Exception):
    pass


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _transfer_id(header):
    if isinstance(header, dict):
        return header.get("transfer_id")
    return None


def _validate_sha256(value):
    if not isinstance(value, str) or len(value) != 64:
        raise OfferValidationError("sha256 must be 64 hex characters")
    try:
        int(value, 16)
    except ValueError:
        raise OfferValidationError("sha256 must be 64 hex characters") from None


def _validate_name(value):
    if not isinstance(value, str) or not value:
        raise OfferValidationError("file name must be a non-empty string")
    if value in (".", ".."):
        raise OfferValidationError("file name must not be a path segment")
    if "/" in value or "\\" in value or "\x00" in value:
        raise OfferValidationError("file name contains a path separator")
    if Path(value).name != value:
        raise OfferValidationError("file name is not a plain file name")


_MAX_SEGMENT_LENGTH = 255
_MAX_PATH_LENGTH = 1024
_FORBIDDEN_NAME_CHARS = frozenset(':*?"<>|')
_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{index}" for index in range(1, 10)]
    + [f"LPT{index}" for index in range(1, 10)]
)


def _validate_segment(segment, field):
    _validate_name(segment)
    if len(segment) > _MAX_SEGMENT_LENGTH:
        raise OfferValidationError(f"{field} segment exceeds 255 characters")
    if segment.endswith(".") or segment.endswith(" "):
        raise OfferValidationError(f"{field} segment ends with a dot or space")
    if any(char in _FORBIDDEN_NAME_CHARS for char in segment):
        raise OfferValidationError(f"{field} segment contains a forbidden character")
    if any(ord(char) < 0x20 for char in segment):
        raise OfferValidationError(f"{field} segment contains a control character")
    if segment.split(".", 1)[0].upper() in _RESERVED_NAMES:
        raise OfferValidationError(f"{field} segment uses a reserved Windows name")


def _validate_relative_path(value, field, name=None):
    if not isinstance(value, str) or not value:
        raise OfferValidationError(f"{field} must be a non-empty string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise OfferValidationError(f"{field} is not valid UTF-8") from None
    if "\\" in value:
        raise OfferValidationError(f"{field} must use '/' as separator")
    if value.startswith("/") or value.endswith("/"):
        raise OfferValidationError(f"{field} must be a relative path")
    segments = value.split("/")
    if any(not segment for segment in segments):
        raise OfferValidationError(f"{field} contains an empty segment")
    if len(value) > _MAX_PATH_LENGTH:
        raise OfferValidationError(f"{field} exceeds 1024 characters")
    for index, segment in enumerate(segments):
        if index == 0 and len(segment) >= 2 and segment[1] == ":":
            raise OfferValidationError(f"{field} must not start with a drive")
        _validate_segment(segment, field)
    if name is not None and segments[-1] != name:
        raise OfferValidationError(f"{field} must end with the file name")
    return segments


def _validate_root_name(value):
    if len(_validate_relative_path(value, "root_name")) != 1:
        raise OfferValidationError("root_name must be a single segment")


def _check_path_invariants(files, directories):
    file_paths = [item.path for item in files]
    if len(set(file_paths)) != len(file_paths):
        raise OfferValidationError("relative_path must be unique per file")
    if len(set(directories)) != len(directories):
        raise OfferValidationError("directory entries must be unique")
    directory_set = set(directories)
    file_set = set(file_paths)
    for path in file_paths:
        if path in directory_set:
            raise OfferValidationError(f"path {path!r} is both a file and a directory")
        segments = path.split("/")
        for index in range(1, len(segments)):
            parent = "/".join(segments[:index])
            if parent in file_set:
                raise OfferValidationError(
                    f"file path {parent!r} is a parent of {path!r}"
                )
    seen = {}
    for path in file_paths + directories:
        key = path.casefold()
        if key in seen:
            raise OfferValidationError(
                f"path conflict: {seen[key]!r} and {path!r} differ only by case"
            )
        seen[key] = path


def _is_inside(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return False
    return True


class Receiver:
    def __init__(
        self,
        storage,
        *,
        device_id=None,
        base_dir=None,
        approve=None,
        on_name_conflict=None,
        part_writer=None,
        now_ns=time.time_ns,
        control=None,
        peer_name=None,
    ):
        self._storage = storage
        self._device_id = device_id
        if base_dir is None:
            # Downloads is the expected save location on both Windows and Linux.
            configured = os.environ.get("DIRECTP2P_RECEIVE_DIR")
            base_dir = (
                Path(configured) if configured else default_receive_dir()
            )
        self._base_dir = Path(base_dir)
        self._approve = approve or (lambda offer: False)
        self._on_name_conflict = on_name_conflict or (
            lambda file, destination: "rename"
        )
        if part_writer is None:

            def part_writer(path, size_bytes, file_id):
                from src.transfer.part_file import PartFileWriter

                return PartFileWriter.open(
                    path,
                    expected_size=size_bytes,
                    storage=storage,
                    file_id=file_id,
                )

        self._part_writer = part_writer
        self._now_ns = now_ns
        self._peer_name = peer_name
        if control is None:
            control = {
                "cancel_event": threading.Event(),
                "pause_event": threading.Event(),
                "decision": {"event": threading.Event(), "value": None},
            }
        self._control = control
        self._lock = threading.Lock()
        self._active = False

    def _check_cancel(self):
        return self._control["cancel_event"].is_set()

    def _check_pause(self):
        event = self._control.get("pause_event")
        return bool(event and event.is_set())

    def _file_state(self, file_id):
        return self._storage.get_transfer_file(file_id).file_state

    def _session_state(self, transfer_id):
        return self._storage.get_transfer_session(transfer_id).transfer.session_state

    def _next_file_state(self, file_id, event, **conditions):
        return file_transition(self._file_state(file_id), event, **conditions)

    def _next_session_state(self, transfer_id, event, **conditions):
        return session_transition(self._session_state(transfer_id), event, **conditions)

    # Session busy claim: one lock guards both is_busy and on_offer.

    def is_busy(self):
        with self._lock:
            return self._active

    def _claim(self):
        with self._lock:
            if self._active:
                return False
            self._active = True
            return True

    def _release(self):
        with self._lock:
            self._active = False

    def on_offer(self, header, conn):
        claimed = False
        error = None
        try:
            claimed = self._claim()
            if not claimed:
                self._reject(conn, _transfer_id(header), "BUSY")
                return None
            self._serve(header, conn)
        except Exception as exc:
            # Never raise into the listener thread; report the error to the caller.
            error = exc
        finally:
            if claimed:
                self._release()
            self._close(conn)
        return error

    def _next_session_dir(self):
        stamp = datetime.fromtimestamp(self._now_ns() / 1_000_000_000).strftime(
            "%d-%m-%Y"
        )
        base = self._base_dir
        candidate = base / stamp
        suffix = 2
        while candidate.exists():
            candidate = base / f"{stamp}-{suffix}"
            suffix += 1
        return candidate

    def _directory_targets(self, session_dir, offer):
        base = session_dir
        targets = []
        if offer.root_name is not None:
            base = session_dir / offer.root_name
            targets.append(base)
        for entry in offer.directories:
            targets.append(base.joinpath(*entry.split("/")))
        return targets

    def _make_directories(self, session_dir, offer):
        for target in self._directory_targets(session_dir, offer):
            if not _is_inside(target, session_dir):
                raise OSError(f"directory escapes session dir: {target}")
            target.mkdir(parents=True, exist_ok=True)

    def _recreate_directories(self, session_dir, offer):
        for target in self._directory_targets(session_dir, offer):
            if not _is_inside(target, session_dir):
                raise OSError(f"directory escapes session dir: {target}")
            self._reject_unsafe_components(target, session_dir)
            target.mkdir(parents=True, exist_ok=True)

    def _reject_unsafe_components(self, path, session_dir):
        # A symlinked component would make mkdir write outside session_dir.
        current = path
        while current != session_dir:
            if current.is_symlink() or (current.exists() and not current.is_dir()):
                raise OSError(f"unsafe directory component: {current}")
            current = current.parent

    def _write_metadata(self, session_dir, offer):
        received_at = datetime.fromtimestamp(self._now_ns() / 1_000_000_000)
        lines = [
            f"transfer_id: {offer.transfer_id}",
            f"received_at: {received_at.strftime('%Y-%m-%d %H:%M:%S')}",
            f"sender: {offer.sender_device_id}",
            f"receiver: {offer.receiver_device_id}",
        ]
        if offer.root_name is not None:
            lines.append(f"root: {offer.root_name}")
        lines.extend([f"files: {len(offer.files)}", ""])
        for item in offer.files:
            lines.append(f"- {item.path} ({item.size} bytes)")
        path = session_dir / f"{offer.transfer_id}.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def _serve(self, header, conn):
        local = self._device_id
        if local is None:
            local = self._storage.get_device_id()
        try:
            offer = self._parse_offer(header, local)
        except OfferValidationError:
            self._reject(conn, _transfer_id(header), "INVALID_OFFER")
            return

        session_dir = self._next_session_dir()
        if not _is_inside(session_dir, self._base_dir):
            self._reject(conn, offer.transfer_id, "INVALID_OFFER")
            return

        try:
            existing = self._storage.get_transfer_session(offer.transfer_id)
        except StorageNotFoundError:
            existing = None
        if existing is not None:
            self._serve_resume(conn, offer, existing, session_dir)
            return

        try:
            policies = self._resolve_conflicts(offer, session_dir)
        except _SkipOffer:
            self._reject(conn, offer.transfer_id, "NAME_CONFLICT_SKIP")
            return

        try:
            approved = bool(self._approve(offer))
        except Exception:
            approved = False
        if not approved:
            self._record_rejected(offer, local)
            self._reject(conn, offer.transfer_id, "REJECTED")
            return

        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            self._make_directories(session_dir, offer)
            self._write_metadata(session_dir, offer)
        except OSError:
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return

        try:
            self._create_session(offer, local, session_dir)
        except (StorageError, OSError):
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return

        try:
            self._persist(offer)
        except (StorageError, OSError):
            self._fail_session_if_created(offer.transfer_id)
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return

        self._accept(conn, offer.transfer_id, folder=offer.root_name is not None)
        self._receive_files(conn, offer, session_dir, policies)

    def _serve_resume(self, conn, offer, existing, session_dir):
        transfer = existing.transfer
        if (
            transfer.direction != "incoming"
            or transfer.peer_device_id != offer.sender_device_id
            or transfer.local_device_id != offer.receiver_device_id
            or transfer.session_state
            in (SessionState.Completed, SessionState.Cancelled, SessionState.Rejected)
        ):
            self._reject(conn, offer.transfer_id, "SESSION_MISMATCH")
            return
        stored = {record.file_id: record for record in existing.files}
        for f in offer.files:
            record = stored.get(f.file_id)
            if (
                record is None
                or record.size_bytes != f.size
                or record.sha256_expected != f.sha256
                or record.original_name != f.path
            ):
                self._reject(conn, offer.transfer_id, "SESSION_MISMATCH")
                return
        if transfer.session_dir:
            session_dir = Path(transfer.session_dir)
        # Resume existing sessions even when the default receive root changed.
        if not session_dir.is_absolute():
            self._reject(conn, offer.transfer_id, "INVALID_OFFER")
            return
        try:
            self._recreate_directories(session_dir, offer)
        except OSError:
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return
        self._resume_session_state(offer.transfer_id)
        self._accept(conn, offer.transfer_id, folder=offer.root_name is not None)
        self._receive_files(conn, offer, session_dir, {}, resume=True)

    def _parse_offer(self, header, local):
        if not isinstance(header, dict) or header.get("type") != "OFFER":
            raise OfferValidationError("not an OFFER")
        transfer_id = header.get("transfer_id")
        if not isinstance(transfer_id, str) or not transfer_id:
            raise OfferValidationError("invalid transfer_id")
        try:
            transfer_id = str(uuid.UUID(transfer_id))
        except ValueError:
            raise OfferValidationError("invalid transfer_id") from None
        if header.get("receiver_device_id") != local:
            raise OfferValidationError("receiver does not match local device")
        sender = header.get("sender_device_id")
        if not isinstance(sender, str) or not sender or sender == local:
            raise OfferValidationError("sender is invalid or is the local device")
        items = header.get("files")
        root_name = header.get("root_name")
        if root_name is not None:
            _validate_root_name(root_name)
        directory_items = header.get("directories")
        if directory_items is None:
            directory_items = []
        if not isinstance(directory_items, list):
            raise OfferValidationError("directories must be a list")
        directories = []
        for entry in directory_items:
            _validate_relative_path(entry, "directory path")
            directories.append(entry)
        if not isinstance(items, list) or (not items and root_name is None):
            raise OfferValidationError("offer has no files")

        seen = set()
        files = []
        for item in items:
            if not isinstance(item, dict):
                raise OfferValidationError("invalid file entry")
            file_id = item.get("file_id")
            if not isinstance(file_id, str) or not file_id:
                raise OfferValidationError("file_id missing or duplicated")
            try:
                file_id = str(uuid.UUID(file_id))
            except ValueError:
                raise OfferValidationError("invalid file_id") from None
            if file_id in seen:
                raise OfferValidationError("file_id missing or duplicated")
            name = item.get("name")
            size = item.get("size")
            sha = item.get("sha256")
            _validate_sha256(sha)
            _validate_name(name)
            relative_path = item.get("relative_path")
            if relative_path is not None:
                _validate_relative_path(relative_path, "relative_path", name=name)
            if not _is_int(size) or size < 0:
                raise OfferValidationError("size must be a non-negative integer")
            seen.add(file_id)
            files.append(OfferFile(file_id, name, size, sha, relative_path))

        # Plain mode keeps the old rules, so new path invariants apply only
        # once folder metadata is present.
        if (
            root_name is not None
            or directories
            or any(item.relative_path is not None for item in files)
        ):
            _check_path_invariants(files, directories)
        return Offer(
            transfer_id, sender, local, tuple(files), root_name, tuple(directories)
        )

    def _resolve_conflicts(self, offer, session_dir):
        policies = {}
        for f in offer.files:
            destination = self._destination_path(session_dir, f, offer.root_name)
            if not destination.exists():
                continue
            try:
                policy = self._on_name_conflict(f, destination)
            except Exception:
                policy = "rename"
            if policy == "skip":
                raise _SkipOffer()
            policies[f.file_id] = "overwrite" if policy == "overwrite" else "rename"
        return policies

    def _file_records(self, offer, session_dir, now):
        records = []
        for index, f in enumerate(offer.files):
            part_path = (
                str(session_dir / (f.file_id + ".part"))
                if session_dir is not None
                else None
            )
            records.append(
                TransferFileRecord(
                    file_id=f.file_id,
                    transfer_id=offer.transfer_id,
                    file_index=index,
                    original_name=f.path,
                    final_name=None,
                    size_bytes=f.size,
                    sha256_expected=f.sha256,
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=None,
                    source_path=None,
                    destination_path=None,
                    part_path=part_path,
                    created_at_ns=now,
                    updated_at_ns=now,
                )
            )
        return records

    def _resolve_peer_name(self, sender_id):
        if self._peer_name is None:
            return sender_id
        try:
            name = self._peer_name(sender_id)
        except Exception:
            return sender_id
        return name or sender_id

    def _create_session(self, offer, local, session_dir):
        now = self._now_ns()
        self._storage.create_transfer_with_files(
            TransferRecord(
                transfer_id=offer.transfer_id,
                local_device_id=local,
                peer_device_id=offer.sender_device_id,
                peer_device_name=self._resolve_peer_name(offer.sender_device_id),
                direction="incoming",
                session_state=SessionState.AwaitingApproval,
                created_at_ns=now,
                updated_at_ns=now,
                session_dir=str(session_dir),
            ),
            self._file_records(offer, session_dir, now),
        )

    def _record_rejected(self, offer, local):
        now = self._now_ns()
        try:
            self._storage.create_transfer_with_files(
                TransferRecord(
                    transfer_id=offer.transfer_id,
                    local_device_id=local,
                    peer_device_id=offer.sender_device_id,
                    peer_device_name=self._resolve_peer_name(offer.sender_device_id),
                    direction="incoming",
                    session_state=SessionState.AwaitingApproval,
                    created_at_ns=now,
                    updated_at_ns=now,
                ),
                self._file_records(offer, None, now),
            )
            self._storage.update_session_state(
                offer.transfer_id,
                SessionState.Rejected,
                updated_at_ns=now,
                completed_at_ns=now,
            )
        except StorageError:
            pass

    def _persist(self, offer):
        now = self._now_ns()
        self._storage.update_session_state(
            offer.transfer_id,
            self._next_session_state(offer.transfer_id, SessionEvent.Accept),
            updated_at_ns=now,
        )

    def _receive_files(self, conn, offer, session_dir, policies, resume=False):
        blocked = False
        for f in offer.files:
            part_path = session_dir / (f.file_id + ".part")
            if resume:
                # A file the sender already finished is not requested again.
                if self._file_state(f.file_id) == FileState.Completed:
                    continue
                result = self._resume_one(
                    conn,
                    offer.transfer_id,
                    f,
                    part_path,
                    session_dir,
                    policies,
                    offer.root_name,
                )
                if result in ("cancel", "interrupted"):
                    return
                if result != "completed":
                    blocked = True
                continue
            result = self._receive_one(
                conn,
                offer.transfer_id,
                f,
                part_path,
                session_dir,
                policies,
                offer.root_name,
            )
            while result == "failed":
                result = self._await_decision(
                    conn,
                    offer.transfer_id,
                    f,
                    part_path,
                    session_dir,
                    policies,
                    offer.root_name,
                )
            if result in ("cancel", "interrupted"):
                return
        if blocked:
            if self._session_state(offer.transfer_id) == SessionState.Transferring:
                try:
                    next_state = self._next_session_state(
                        offer.transfer_id, SessionEvent.Interrupt
                    )
                except StateTransitionError:
                    return
                self._storage.update_session_state(
                    offer.transfer_id, next_state, updated_at_ns=self._now_ns()
                )
            return
        now = self._now_ns()
        self._storage.update_session_state(
            offer.transfer_id,
            self._next_session_state(offer.transfer_id, SessionEvent.QueueComplete),
            updated_at_ns=now,
            completed_at_ns=now,
        )

    def _resume_one(
        self, conn, transfer_id, f, part_path, session_dir, policies, root_name
    ):
        file_id = f.file_id
        offset = self._storage.get_latest_checkpoint(file_id).offset_bytes
        accepted = self._negotiate_resume(conn, transfer_id, f, offset)
        if accepted is None:
            self._interrupt(transfer_id, file_id)
            return "interrupted"
        if accepted is False:
            self._resume_unavailable(transfer_id, file_id)
            return "rejected"
        self._resume_file_state(transfer_id, file_id, accepted)

        try:
            writer = self._part_writer(part_path, f.size, file_id)
        except Exception:
            self._fail(transfer_id, file_id)
            self._send_file_failed(conn, transfer_id, file_id, "FILE_ERROR")
            return "failed"

        result = self._receive_chunks(conn, transfer_id, f, writer)
        if result == "failed":
            self._send_file_failed(
                conn, transfer_id, file_id, self._failure_reason(file_id)
            )
            return "failed"
        if result is not None:
            return result

        writer.close()
        if self._verify_and_finalize(
            conn, transfer_id, f, part_path, session_dir, policies, root_name
        ):
            return "completed"
        if self._file_state(file_id) == FileState.Interrupted:
            return "interrupted"
        self._send_file_failed(
            conn, transfer_id, file_id, self._failure_reason(file_id)
        )
        return "failed"

    def _resume_file_state(self, transfer_id, file_id, offset):
        state = self._file_state(file_id)
        if state == FileState.Paused:
            event, conditions = FileEvent.Resume, {"resume_negotiated": True}
        elif state == FileState.Interrupted:
            event, conditions = (
                FileEvent.Resume,
                {
                    "peer_available": True,
                    "source_valid": True,
                    "offset_agreed": True,
                },
            )
        elif state == FileState.Failed:
            event, conditions = (
                FileEvent.Retry,
                {
                    "source_valid": True,
                    "checkpoint_valid": True,
                    "resume_negotiated": True,
                    "offset": offset,
                },
            )
            if offset > 0:
                conditions["sha256_mismatch"] = False
        elif state == FileState.Pending:
            event, conditions = (
                FileEvent.Start,
                {
                    "session_active": True,
                    "source_valid": True,
                },
            )
        else:
            return
        try:
            next_state = self._next_file_state(file_id, event, **conditions)
        except StateTransitionError:
            return
        self._storage.update_file_state(
            file_id, next_state, updated_at_ns=self._now_ns()
        )

    def _resume_session_state(self, transfer_id):
        state = self._session_state(transfer_id)
        if state == SessionState.Transferring:
            return
        if state == SessionState.Paused:
            event, conditions = SessionEvent.Resume, {"resume_negotiated": True}
        elif state == SessionState.Interrupted:
            event, conditions = (
                SessionEvent.Resume,
                {
                    "peer_available": True,
                    "resume_negotiated": True,
                },
            )
        elif state == SessionState.Failed:
            event, conditions = SessionEvent.Retry, {}
        elif state == SessionState.AwaitingApproval:
            event, conditions = SessionEvent.Accept, {}
        else:
            return
        try:
            next_state = self._next_session_state(transfer_id, event, **conditions)
        except StateTransitionError:
            return
        self._storage.update_session_state(
            transfer_id, next_state, updated_at_ns=self._now_ns()
        )

    def _resume_unavailable(self, transfer_id, file_id):
        try:
            next_state = self._next_file_state(file_id, FileEvent.ResumeUnavailable)
        except StateTransitionError:
            return
        self._storage.update_file_state(
            file_id, next_state, updated_at_ns=self._now_ns()
        )

    def _receive_one(
        self, conn, transfer_id, f, part_path, session_dir, policies, root_name
    ):
        file_id = f.file_id
        try:
            self._storage.update_file_state(
                file_id,
                self._next_file_state(
                    file_id,
                    FileEvent.Start,
                    session_active=self._session_state(transfer_id)
                    == SessionState.Transferring,
                    source_valid=True,
                ),
                updated_at_ns=self._now_ns(),
            )
            writer = self._part_writer(part_path, f.size, file_id)
        except Exception:
            self._fail(transfer_id, file_id)
            self._send_file_failed(conn, transfer_id, file_id, "FILE_ERROR")
            return "failed"

        result = self._receive_chunks(conn, transfer_id, f, writer)
        if result == "failed":
            self._send_file_failed(
                conn, transfer_id, file_id, self._failure_reason(file_id)
            )
            return "failed"
        if result is not None:
            return result

        writer.close()
        if self._verify_and_finalize(
            conn, transfer_id, f, part_path, session_dir, policies, root_name
        ):
            return "completed"
        if self._file_state(file_id) == FileState.Interrupted:
            return "interrupted"
        self._send_file_failed(
            conn, transfer_id, file_id, self._failure_reason(file_id)
        )
        return "failed"

    def _receive_chunks(self, conn, transfer_id, f, writer):
        file_id = f.file_id
        cancelled = False
        try:
            while True:
                header, payload = recv_message(conn)
                kind = header["type"]

                if kind == "COMPLETE":
                    if (
                        header.get("transfer_id") != transfer_id
                        or header.get("file_id") != file_id
                    ):
                        raise ProtocolViolation("COMPLETE for a different file")
                    if writer.offset != f.size:
                        raise ProtocolViolation("COMPLETE before all bytes arrived")
                    break

                if kind == "CANCEL":
                    if header.get("transfer_id") != transfer_id:
                        raise ProtocolViolation("CANCEL for a different transfer")
                    cancelled = True
                    break

                if kind != "CHUNK":
                    raise ProtocolViolation("unexpected message " + kind)

                if (
                    header.get("transfer_id") != transfer_id
                    or header.get("file_id") != file_id
                ):
                    raise ProtocolViolation("CHUNK for a different file")
                if header.get("payload_size") != len(payload):
                    raise ProtocolViolation("payload_size does not match payload")

                offset = header["offset"]
                end = offset + len(payload)
                wrote = False

                if not payload:
                    if offset != writer.offset or offset != f.size:
                        raise ProtocolViolation("empty payload before end of file")
                elif end > writer.offset:
                    if offset != writer.offset:
                        raise ProtocolViolation("chunk offset leaves a gap or overlaps")
                    try:
                        writer.write_chunk(offset, payload)
                    except Exception:
                        writer.close()
                        self._fail(transfer_id, file_id)
                        return "failed"
                    wrote = True

                if wrote and self._check_pause():
                    outcome = self._pause(conn, transfer_id, f, writer)
                    if outcome == "cancel":
                        cancelled = True
                        break
                    if outcome == "interrupted":
                        writer.close()
                        return "interrupted"
                    continue

                if not self._send_ack(conn, transfer_id, file_id, offset):
                    cancelled = True
                    break
        except (
            ProtocolError,
            ProtocolViolation,
            socket.timeout,
            ConnectionError,
            OSError,
            StateTransitionError,
        ):
            writer.close()
            self._interrupt(transfer_id, file_id)
            return "interrupted"

        if cancelled:
            writer.close()
            self._cancel_session(transfer_id)
            return "cancel"
        return None

    def _await_decision(
        self, conn, transfer_id, f, part_path, session_dir, policies, root_name
    ):
        file_id = f.file_id
        decision = self._control["decision"]
        while True:
            if self._check_cancel():
                self._send_cancel(conn, transfer_id)
                self._cancel_session(transfer_id)
                return "cancel"
            if not decision["event"].wait(0.5):
                continue
            value = decision["value"]
            decision["value"] = None
            decision["event"].clear()

            if value == "cancel":
                self._send_cancel(conn, transfer_id)
                self._cancel_session(transfer_id)
                return "cancel"
            if value == "skip":
                return self._skip_file(conn, transfer_id, file_id, part_path)
            if value == "retry":
                result = self._retry_file(
                    conn,
                    transfer_id,
                    f,
                    part_path,
                    session_dir,
                    policies,
                    root_name,
                )
                if result != "pending":
                    return result

    def _skip_file(self, conn, transfer_id, file_id, part_path):
        try:
            os.remove(part_path)
        except FileNotFoundError:
            pass
        now = self._now_ns()
        try:
            next_state = self._next_file_state(file_id, FileEvent.Skip)
        except StateTransitionError:
            pass
        else:
            self._storage.update_file_state(file_id, next_state, updated_at_ns=now)
            self._storage.discard_file_partial(file_id, updated_at_ns=now)
        self._send(
            conn,
            {
                "type": "SKIP",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": file_id,
            },
        )
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.Skip)
        except StateTransitionError:
            pass
        else:
            self._storage.update_session_state(
                transfer_id, next_state, updated_at_ns=now
            )
        return "skip"

    def _retry_file(
        self, conn, transfer_id, f, part_path, session_dir, policies, root_name
    ):
        file_id = f.file_id
        record = self._storage.get_transfer_file(file_id)
        sha_mismatch = record.last_error_code == "HASH_MISMATCH"
        if sha_mismatch:
            offset = 0
        else:
            offset = self._storage.get_latest_checkpoint(file_id).offset_bytes
            # A missing or short .part cannot resume from a non-zero checkpoint.
            if offset > 0 and (
                not part_path.exists() or part_path.stat().st_size < offset
            ):
                return "pending"

        now = self._now_ns()
        self._storage.reset_file_for_retry(
            file_id, updated_at_ns=now, reset_offset_bytes=offset
        )
        accepted = self._negotiate_resume(conn, transfer_id, f, offset)
        if accepted is None:
            return "interrupted"
        if accepted is False:
            return "pending"

        next_state = self._next_file_state(
            file_id,
            FileEvent.Retry,
            source_valid=True,
            checkpoint_valid=True,
            resume_negotiated=True,
            offset=offset,
            sha256_mismatch=sha_mismatch,
        )
        self._storage.update_file_state(
            file_id, next_state, updated_at_ns=self._now_ns()
        )
        next_state = self._next_session_state(transfer_id, SessionEvent.Retry)
        self._storage.update_session_state(
            transfer_id, next_state, updated_at_ns=self._now_ns()
        )

        try:
            writer = self._part_writer(part_path, f.size, file_id)
        except Exception:
            self._fail(transfer_id, file_id)
            self._send_file_failed(conn, transfer_id, file_id, "FILE_ERROR")
            return "failed"

        result = self._receive_chunks(conn, transfer_id, f, writer)
        if result == "failed":
            self._send_file_failed(
                conn, transfer_id, file_id, self._failure_reason(file_id)
            )
            return "failed"
        if result is not None:
            return result

        writer.close()
        if self._verify_and_finalize(
            conn, transfer_id, f, part_path, session_dir, policies, root_name
        ):
            return "completed"
        if self._file_state(file_id) == FileState.Interrupted:
            return "interrupted"
        self._send_file_failed(
            conn, transfer_id, file_id, self._failure_reason(file_id)
        )
        return "failed"

    def _negotiate_resume(self, conn, transfer_id, f, offset):
        local = self._device_id or self._storage.get_device_id()
        sender = self._storage.get_transfer_session(transfer_id).transfer.peer_device_id
        self._send(
            conn,
            {
                "type": "RESUME",
                "protocol_version": PROTOCOL_VERSION,
                "sender_device_id": sender,
                "receiver_device_id": local,
                "transfer_id": transfer_id,
                "file_id": f.file_id,
                "receiver_offset": offset,
                "expected_sha256": f.sha256,
            },
        )
        conn.settimeout(RESUME_TIMEOUT)
        try:
            header, _ = recv_message(conn)
        except (ProtocolError, socket.timeout, ConnectionError, OSError):
            return None
        if header.get("type") not in ("RESUME_ACCEPT", "RESUME_REJECT") or (
            header.get("transfer_id") != transfer_id
            or header.get("file_id") != f.file_id
        ):
            raise ProtocolViolation("unexpected response to RESUME")
        if header["type"] == "RESUME_REJECT":
            return False
        return header["offset"]

    def _pause(self, conn, transfer_id, f, writer):
        file_id = f.file_id
        event = self._control.get("pause_event")
        if event is not None:
            event.clear()
        self._send(
            conn,
            {
                "type": "PAUSE",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
            },
        )
        conn.settimeout(RESUME_TIMEOUT)
        try:
            header, _ = recv_message(conn)
        except (ProtocolError, socket.timeout, ConnectionError, OSError):
            header = None
        checkpoint = self._storage.get_latest_checkpoint(file_id).offset_bytes
        confirmed = (
            header is not None
            and header.get("type") == "PAUSE_ACK"
            and header.get("transfer_id") == transfer_id
            and header.get("file_id") == file_id
            and header.get("offset") == writer.offset == checkpoint
        )
        now = self._now_ns()
        if not confirmed:
            self._interrupt(transfer_id, file_id)
            return "interrupted"
        self._storage.update_file_state(
            file_id,
            self._next_file_state(
                file_id,
                FileEvent.Pause,
                chunk_finished=True,
                pause_confirmed=True,
            ),
            updated_at_ns=now,
        )
        self._storage.update_session_state(
            transfer_id,
            self._next_session_state(transfer_id, SessionEvent.Pause),
            updated_at_ns=now,
        )

        decision = self._control["decision"]
        while True:
            if self._check_cancel():
                self._send_cancel(conn, transfer_id)
                self._cancel_session(transfer_id)
                return "cancel"
            if not decision["event"].wait(0.5):
                continue
            value = decision["value"]
            decision["value"] = None
            decision["event"].clear()
            if value == "cancel":
                self._send_cancel(conn, transfer_id)
                self._cancel_session(transfer_id)
                return "cancel"
            if value == "resume":
                break

        accepted = self._negotiate_resume(conn, transfer_id, f, writer.offset)
        if accepted is None or accepted is False:
            self._interrupt(transfer_id, file_id)
            return "interrupted"
        now = self._now_ns()
        self._storage.update_file_state(
            file_id,
            self._next_file_state(file_id, FileEvent.Resume, resume_negotiated=True),
            updated_at_ns=now,
        )
        self._storage.update_session_state(
            transfer_id,
            self._next_session_state(
                transfer_id, SessionEvent.Resume, resume_negotiated=True
            ),
            updated_at_ns=now,
        )
        return "resumed"

    def _verify_and_finalize(
        self, conn, transfer_id, f, part_path, session_dir, policies, root_name
    ):
        file_id = f.file_id
        try:
            actual_size = part_path.stat().st_size
        except OSError:
            self._fail(transfer_id, file_id)
            return False
        if actual_size != f.size:
            self._interrupt(transfer_id, file_id)
            return False

        try:
            self._storage.update_file_state(
                file_id,
                self._next_file_state(file_id, FileEvent.AllBytesReceived),
                updated_at_ns=self._now_ns(),
            )
        except (StateTransitionError, StorageError):
            self._fail(transfer_id, file_id)
            return False

        try:
            actual_sha = sha256_file(part_path)
        except Exception:
            self._fail_verifying(transfer_id, file_id)
            return False

        if actual_sha.lower() != f.sha256.lower():
            self._fail_verifying(transfer_id, file_id, code="HASH_MISMATCH")
            return False

        destination = self._resolve_destination(
            self._destination_path(session_dir, f, root_name),
            policies.get(file_id, "rename"),
        )
        if not _is_inside(destination, session_dir):
            self._fail_verifying(transfer_id, file_id, code="UNSAFE_PATH")
            return False

        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(part_path, destination)
        except OSError:
            self._fail_verifying(transfer_id, file_id)
            return False

        now = self._now_ns()
        try:
            self._next_file_state(file_id, FileEvent.VerifySuccess)
        except StateTransitionError:
            self._fail_verifying(transfer_id, file_id)
            return False
        try:
            self._storage.mark_file_completed(
                file_id,
                final_name=destination.name,
                destination_path=str(destination),
                sha256_verified=actual_sha.lower(),
                size_bytes=f.size,
                updated_at_ns=now,
                completed_at_ns=now,
            )
        except StorageError:
            self._fail_verifying(transfer_id, file_id)
            return False

        self._send_complete_ack(conn, transfer_id, file_id)
        return True

    def _destination_path(self, session_dir, f, root_name):
        base = session_dir / root_name if root_name is not None else session_dir
        return base.joinpath(*f.path.split("/"))

    def _resolve_destination(self, destination, policy):
        if policy == "overwrite" or not destination.exists():
            return destination
        directory = destination.parent
        stem, suffix = os.path.splitext(destination.name)
        counter = 1
        while True:
            candidate = directory / "{} ({}){}".format(stem, counter, suffix)
            if not candidate.exists():
                return candidate
            counter += 1

    # State writes follow the persisted state; an illegal edge writes nothing.

    def _fail(self, transfer_id, file_id):
        if self._file_state(file_id) == FileState.Verifying:
            return self._fail_verifying(transfer_id, file_id)
        now = self._now_ns()
        try:
            next_state = self._next_file_state(file_id, FileEvent.FileError)
        except StateTransitionError:
            pass
        else:
            self._storage.update_file_state(file_id, next_state, updated_at_ns=now)
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.FileFailed)
        except StateTransitionError:
            pass
        else:
            self._storage.update_session_state(
                transfer_id, next_state, updated_at_ns=now
            )

    def _fail_verifying(self, transfer_id, file_id, code=None, message=None):
        now = self._now_ns()
        try:
            next_state = self._next_file_state(file_id, FileEvent.VerifyFailed)
        except StateTransitionError:
            pass
        else:
            self._storage.update_file_state(
                file_id,
                next_state,
                updated_at_ns=now,
                error_code=code,
                error_message=message,
            )
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.FileFailed)
        except StateTransitionError:
            pass
        else:
            self._storage.update_session_state(
                transfer_id,
                next_state,
                updated_at_ns=now,
                error_code=code,
                error_message=message,
            )

    def _interrupt(self, transfer_id, file_id):
        now = self._now_ns()
        try:
            next_state = self._next_file_state(file_id, FileEvent.Interrupt)
        except StateTransitionError:
            pass
        else:
            self._storage.update_file_state(file_id, next_state, updated_at_ns=now)
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.Interrupt)
        except StateTransitionError:
            pass
        else:
            self._storage.update_session_state(
                transfer_id, next_state, updated_at_ns=now
            )

    def _cancel_session(self, transfer_id):
        now = self._now_ns()
        for record in self._storage.get_files_by_transfer(transfer_id):
            if record.file_state == FileState.Completed:
                continue
            if record.part_path:
                try:
                    os.remove(record.part_path)
                except FileNotFoundError:
                    pass
            try:
                next_state = file_transition(record.file_state, FileEvent.Cancel)
            except StateTransitionError:
                pass
            else:
                self._storage.update_file_state(
                    record.file_id, next_state, updated_at_ns=now
                )
                self._storage.discard_file_partial(record.file_id, updated_at_ns=now)
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.Cancel)
        except StateTransitionError:
            pass
        else:
            self._storage.update_session_state(
                transfer_id, next_state, updated_at_ns=now
            )

    def _failure_reason(self, file_id):
        code = self._storage.get_transfer_file(file_id).last_error_code
        if code == "HASH_MISMATCH":
            return "HASH_MISMATCH"
        if code in ("SOURCE_INVALID", "SOURCE_MISSING", "SOURCE_CHANGED"):
            return "SOURCE_INVALID"
        return "FILE_ERROR"

    def _fail_session_if_created(self, transfer_id):
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.FileFailed)
        except StateTransitionError:
            return
        self._storage.update_session_state(
            transfer_id, next_state, updated_at_ns=self._now_ns()
        )

    def _send(self, conn, header, payload=b""):
        try:
            send_message(conn, header, payload)
        except (ProtocolError, OSError):
            pass

    def _reject(self, conn, transfer_id, reason):
        self._send(
            conn,
            {
                "type": "REJECT",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "reason": reason,
            },
        )

    def _accept(self, conn, transfer_id, folder=False):
        header = {
            "type": "ACCEPT",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": transfer_id,
        }
        if folder:
            header["folder_layout"] = True
        self._send(conn, header)

    def _send_ack(self, conn, transfer_id, file_id, offset):
        if self._check_cancel():
            self._send_cancel(conn, transfer_id)
            return False
        self._send(
            conn,
            {
                "type": "ACK",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": file_id,
                "offset": offset,
            },
        )
        return True

    def _send_cancel(self, conn, transfer_id):
        self._send(
            conn,
            {
                "type": "CANCEL",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
            },
        )

    def _send_file_failed(self, conn, transfer_id, file_id, reason):
        self._send(
            conn,
            {
                "type": "FILE_FAILED",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": file_id,
                "reason": reason,
            },
        )

    def _send_complete_ack(self, conn, transfer_id, file_id):
        self._send(
            conn,
            {
                "type": "COMPLETE_ACK",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": file_id,
            },
        )

    def _close(self, conn):
        try:
            conn.close()
        except Exception:
            pass
