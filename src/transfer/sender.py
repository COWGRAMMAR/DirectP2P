import select
import socket
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from src.file_integrity import (
    CHUNK_SIZE,
    FileIntegrityError,
    SourceNotFoundError,
    read_chunk,
    source_fingerprint,
    validate_source,
)
from src.network.protocol import (
    MAX_HEADER,
    PROTOCOL_VERSION,
    RESUME_TIMEOUT,
    ProtocolError,
    header_size,
    recv_message,
    send_message,
)
from src.storage.errors import StorageError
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

TCP_CONNECT_TIMEOUT = 20
OFFER_TIMEOUT = 330
# Must exceed worst-case fsync plus checkpoint commit on the receiver; the ACK
# is sent only after both finish.
ACK_TIMEOUT = 20
COMPLETE_TIMEOUT = 20


class SenderError(Exception):
    pass


class OfferRejected(SenderError):
    def __init__(self, transfer_id, reason):
        super().__init__(reason)
        self.transfer_id = transfer_id
        self.reason = reason


class SenderProtocolViolation(SenderError):
    pass


class SenderCancelled(SenderError):
    def __init__(self, transfer_id):
        super().__init__("transfer cancelled: " + str(transfer_id))
        self.transfer_id = transfer_id


class OfferTooLargeError(SenderError):
    def __init__(self, actual_bytes, limit_bytes, file_count, directory_count):
        super().__init__(
            "offer header is {} bytes, limit is {} bytes ({} files, {} directories)".format(
                actual_bytes, limit_bytes, file_count, directory_count
            )
        )
        self.actual_bytes = actual_bytes
        self.limit_bytes = limit_bytes
        self.file_count = file_count
        self.directory_count = directory_count


@dataclass(frozen=True)
class OutgoingFile:
    file_id: str
    path: Path
    name: str
    size: int
    sha256: str
    mtime_ns: int
    relative_path: str = None


@dataclass(frozen=True)
class SendResult:
    transfer_id: str
    completed_file_ids: tuple[str, ...]


def prepare_files(paths, cancel_event=None, transfer_id=None):
    paths = list(paths)
    if not paths:
        raise ValueError("no files to send")
    prepared = []
    for item in paths:
        if cancel_event is not None and cancel_event.is_set():
            raise SenderCancelled(transfer_id)
        path = Path(item)
        fingerprint = source_fingerprint(path)
        prepared.append(
            OutgoingFile(
                file_id=str(uuid.uuid4()),
                path=path,
                name=path.name,
                size=fingerprint.file_size,
                sha256=fingerprint.sha256,
                mtime_ns=fingerprint.mtime_ns,
            )
        )
    return prepared


class Sender:
    def __init__(
        self,
        storage,
        *,
        device_id=None,
        now_ns=time.time_ns,
        connect=None,
        chunk_size=CHUNK_SIZE,
        cancel_event=None,
    ):
        if (
            not isinstance(chunk_size, int)
            or isinstance(chunk_size, bool)
            or not 0 < chunk_size <= CHUNK_SIZE
        ):
            raise ValueError("chunk_size must be between 1 and CHUNK_SIZE")
        self._storage = storage
        self._device_id = device_id
        self._now_ns = now_ns
        self._connect = connect or socket.create_connection
        self._chunk_size = chunk_size
        self._cancel_event = cancel_event

    def _is_cancelled(self):
        return self._cancel_event is not None and self._cancel_event.is_set()

    def _check_cancel(self, transfer_id, conn=None):
        if not self._is_cancelled():
            return
        if conn is not None:
            try:
                send_message(
                    conn,
                    {
                        "type": "CANCEL",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": transfer_id,
                    },
                )
            except Exception:
                pass
        self._cancel_session(transfer_id)
        raise SenderCancelled(transfer_id)

    def _recv_with_cancel(self, conn, transfer_id, timeout):
        if self._cancel_event is None:
            conn.settimeout(timeout)
            return recv_message(conn)
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            self._check_cancel(transfer_id, conn)
            if deadline is None:
                wait = 0.1
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise socket.timeout("timed out")
                wait = min(0.1, remaining)
            try:
                readable, _, _ = select.select([conn], [], [], wait)
            except (OSError, ValueError):
                conn.settimeout(deadline - time.monotonic() if deadline else None)
                return recv_message(conn)
            if not readable:
                continue
            if deadline is None:
                conn.settimeout(None)
            else:
                conn.settimeout(max(deadline - time.monotonic(), 0.001))
            return recv_message(conn)

    def _file_state(self, file_id):
        return self._storage.get_transfer_file(file_id).file_state

    def _session_state(self, transfer_id):
        return self._storage.get_transfer_session(transfer_id).transfer.session_state

    def _next_file_state(self, file_id, event, **conditions):
        return file_transition(self._file_state(file_id), event, **conditions)

    def _next_session_state(self, transfer_id, event, **conditions):
        return session_transition(self._session_state(transfer_id), event, **conditions)

    def send(
        self,
        host,
        port,
        paths,
        *,
        receiver_device_id,
        resume=None,
        receiver_device_name=None,
        on_session_started=None,
        folder=None,
    ):
        if resume is None:
            transfer_id = str(uuid.uuid4())
            if folder is None:
                files = prepare_files(
                    paths, cancel_event=self._cancel_event, transfer_id=transfer_id
                )
            else:
                # An empty folder still produces a valid OFFER from root_name and directories.
                scanned = (
                    prepare_files(
                        [entry.path for entry in folder.files],
                        cancel_event=self._cancel_event,
                        transfer_id=transfer_id,
                    )
                    if folder.files
                    else []
                )
                files = [
                    replace(outgoing, relative_path=entry.relative_path)
                    for outgoing, entry in zip(scanned, folder.files)
                ]
            sender_device_id = self._device_id or self._storage.get_device_id()
            offer = self._offer_header(
                transfer_id,
                sender_device_id,
                receiver_device_id,
                files,
                folder,
            )
            size = header_size(offer)
            if size > MAX_HEADER:
                raise OfferTooLargeError(
                    size,
                    MAX_HEADER,
                    len(files),
                    folder.directory_count if folder is not None else 0,
                )
            self._create_session(
                transfer_id,
                sender_device_id,
                receiver_device_id,
                files,
                receiver_device_name,
            )
            if on_session_started is not None:
                on_session_started(transfer_id)
        else:
            files = self._resume_files(resume)
            transfer_id = resume.transfer.transfer_id
            sender_device_id = resume.transfer.local_device_id
            offer = self._offer_header(
                transfer_id, sender_device_id, receiver_device_id, files
            )
            if on_session_started is not None:
                on_session_started(transfer_id)
            if not files:
                completed = tuple(
                    record.file_id
                    for record in resume.files
                    if record.file_state == FileState.Completed
                )
                return SendResult(transfer_id, completed)
        self._check_cancel(transfer_id)
        conn = None
        try:
            try:
                conn = self._connect((host, port), TCP_CONNECT_TIMEOUT)
            except OSError:
                if self._is_cancelled():
                    self._cancel_session(transfer_id)
                    raise SenderCancelled(transfer_id)
                self._mark_session_failed(transfer_id)
                raise

            self._check_cancel(transfer_id, conn)
            send_message(conn, offer)
            try:
                response, _ = self._recv_with_cancel(conn, transfer_id, OFFER_TIMEOUT)
            except OSError:
                if self._is_cancelled():
                    self._cancel_session(transfer_id)
                    raise SenderCancelled(transfer_id)
                self._mark_offer_interrupted(transfer_id, files)
                raise
            self._handle_offer_response(
                transfer_id, response, resume=resume is not None
            )

            completed = []
            for outgoing in files:
                if self._file_state(outgoing.file_id) == FileState.Completed:
                    completed.append(outgoing.file_id)
                    continue
                self._check_cancel(transfer_id, conn)
                outcome = self._send_file(
                    conn, transfer_id, outgoing, resume=resume is not None
                )
                if outcome == "cancel":
                    raise SenderCancelled(transfer_id)
                if outcome == "completed":
                    completed.append(outgoing.file_id)
            self._complete_session(transfer_id)
            return SendResult(transfer_id, tuple(completed))
        except SenderCancelled:
            raise
        except Exception:
            if self._is_cancelled():
                self._cancel_session(transfer_id)
                raise SenderCancelled(transfer_id)
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass

    def _resume_files(self, resume):
        files = []
        for record in resume.files:
            if record.file_state == FileState.Completed or not record.source_path:
                continue
            files.append(
                OutgoingFile(
                    file_id=record.file_id,
                    path=Path(record.source_path),
                    name=record.original_name,
                    size=record.size_bytes,
                    sha256=record.sha256_expected,
                    mtime_ns=record.mtime_ns,
                )
            )
        return files

    def _offer_header(
        self, transfer_id, sender_device_id, receiver_device_id, files, folder=None
    ):
        header = {
            "type": "OFFER",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": transfer_id,
            "sender_device_id": sender_device_id,
            "receiver_device_id": receiver_device_id,
            "files": [
                {
                    "file_id": f.file_id,
                    "name": f.name,
                    "size": f.size,
                    "sha256": f.sha256,
                }
                for f in files
            ],
        }
        if folder is not None:
            header["root_name"] = folder.root_name
            header["directories"] = list(folder.directories)
            for entry, outgoing in zip(header["files"], files):
                entry["relative_path"] = outgoing.relative_path
        return header

    def _create_session(
        self,
        transfer_id,
        sender_device_id,
        receiver_device_id,
        files,
        receiver_device_name=None,
    ):
        now = self._now_ns()
        records = []
        for index, f in enumerate(files):
            records.append(
                TransferFileRecord(
                    file_id=f.file_id,
                    transfer_id=transfer_id,
                    file_index=index,
                    original_name=f.name,
                    final_name=None,
                    size_bytes=f.size,
                    sha256_expected=f.sha256,
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=f.mtime_ns,
                    source_path=str(f.path),
                    destination_path=None,
                    part_path=None,
                    created_at_ns=now,
                    updated_at_ns=now,
                )
            )
        self._storage.create_transfer_with_files(
            TransferRecord(
                transfer_id=transfer_id,
                local_device_id=sender_device_id,
                peer_device_id=receiver_device_id,
                peer_device_name=receiver_device_name or receiver_device_id,
                direction="outgoing",
                session_state=SessionState.AwaitingApproval,
                created_at_ns=now,
                updated_at_ns=now,
            ),
            records,
        )

    def _handle_offer_response(self, transfer_id, header, resume=False):
        kind = header.get("type")
        if kind == "CANCEL":
            if header.get("transfer_id") != transfer_id:
                raise SenderProtocolViolation("CANCEL for unknown transfer")
            self._cancel_session(transfer_id)
            raise SenderCancelled(transfer_id)
        if kind == "REJECT":
            self._storage.update_session_state(
                transfer_id,
                self._next_session_state(transfer_id, SessionEvent.Reject),
                updated_at_ns=self._now_ns(),
            )
            raise OfferRejected(transfer_id, header.get("reason"))
        if kind != "ACCEPT" or header.get("transfer_id") != transfer_id:
            self._mark_session_failed(transfer_id)
            raise SenderProtocolViolation("unexpected OFFER response: " + str(kind))
        if resume:
            # The old session keeps its state until a file's RESUME is accepted.
            return
        self._storage.update_session_state(
            transfer_id,
            self._next_session_state(transfer_id, SessionEvent.Accept),
            updated_at_ns=self._now_ns(),
        )

    def _send_file(self, conn, transfer_id, outgoing, resume=False):
        if resume:
            return self._resume_file(conn, transfer_id, outgoing)
        file_id = outgoing.file_id
        try:
            validate_source(
                outgoing.path,
                expected_size=outgoing.size,
                expected_mtime_ns=outgoing.mtime_ns,
                expected_sha256=outgoing.sha256,
            )
        except FileIntegrityError:
            self._mark_file_failed(transfer_id, file_id)
            raise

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
            outcome, reason = self._send_chunks(conn, transfer_id, outgoing, 0)
            while outcome == "failed":
                outcome, reason = self._await_file_decision(
                    conn, transfer_id, outgoing, reason
                )
            return outcome
        except SenderProtocolViolation:
            self._mark_interrupted(transfer_id, file_id)
            raise
        except (
            FileIntegrityError,
            ProtocolError,
            OSError,
            StateTransitionError,
            StorageError,
        ):
            self._mark_interrupted(transfer_id, file_id)
            raise

    def _resume_file(self, conn, transfer_id, outgoing):
        file_id = outgoing.file_id
        try:
            conn.settimeout(RESUME_TIMEOUT)
            header, _ = recv_message(conn)
            if header.get("type") != "RESUME":
                raise SenderProtocolViolation(
                    "expected RESUME on reconnect: " + str(header.get("type"))
                )
            if (
                header.get("transfer_id") != transfer_id
                or header.get("file_id") != file_id
            ):
                send_message(
                    conn,
                    {
                        "type": "RESUME_REJECT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": transfer_id,
                        "file_id": file_id,
                        "reason": "SESSION_MISMATCH",
                    },
                )
                return "rejected", "SESSION_MISMATCH"
            receiver_offset = self._answer_resume(conn, transfer_id, outgoing, header)
            if receiver_offset is None:
                return "rejected", None
            self._accept_resume_state(transfer_id, file_id, receiver_offset)
            outcome, reason = self._send_chunks(
                conn, transfer_id, outgoing, receiver_offset
            )
            if outcome == "failed":
                self._mark_file_failed(transfer_id, file_id, reason)
            return outcome, reason
        except SenderProtocolViolation:
            self._mark_interrupted(transfer_id, file_id)
            raise
        except (
            ProtocolError,
            OSError,
            StateTransitionError,
            StorageError,
        ):
            self._mark_interrupted(transfer_id, file_id)
            raise

    def _accept_resume_state(self, transfer_id, file_id, offset):
        now = self._now_ns()
        self._resume_session_state(transfer_id)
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
        self._storage.update_file_state(file_id, next_state, updated_at_ns=now)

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

    def _send_chunks(self, conn, transfer_id, outgoing, start_offset):
        file_id = outgoing.file_id
        offset = start_offset
        while offset < outgoing.size:
            self._check_cancel(transfer_id, conn)
            payload = read_chunk(outgoing.path, offset, self._chunk_size)
            send_message(
                conn,
                {
                    "type": "CHUNK",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": transfer_id,
                    "file_id": file_id,
                    "offset": offset,
                    "payload_size": len(payload),
                },
                payload,
            )
            ack, _ = self._recv_with_cancel(conn, transfer_id, ACK_TIMEOUT)
            if self._require_ack(ack, transfer_id, file_id, offset) == "pause":
                offset = self._pause_ack(
                    conn, transfer_id, outgoing, offset + len(payload)
                )
                continue
            offset += len(payload)

        send_message(
            conn,
            {
                "type": "COMPLETE",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": file_id,
            },
        )
        reply, _ = self._recv_with_cancel(conn, transfer_id, COMPLETE_TIMEOUT)
        kind = reply.get("type")
        if kind == "CANCEL":
            if reply.get("transfer_id") != transfer_id:
                raise SenderProtocolViolation("CANCEL for unknown transfer")
            self._cancel_session(transfer_id)
            return "cancel", None
        if reply.get("transfer_id") != transfer_id or reply.get("file_id") != file_id:
            raise SenderProtocolViolation("invalid COMPLETE response: " + str(kind))
        if kind == "COMPLETE_ACK":
            now = self._now_ns()
            self._storage.update_file_checkpoint(
                file_id, new_offset_bytes=outgoing.size, updated_at_ns=now
            )
            self._storage.update_file_state(
                file_id,
                self._next_file_state(file_id, FileEvent.AllBytesReceived),
                updated_at_ns=now,
            )
            self._storage.update_file_state(
                file_id,
                self._next_file_state(file_id, FileEvent.VerifySuccess),
                updated_at_ns=now,
                completed_at_ns=now,
            )
            return "completed", None
        if kind == "FILE_FAILED":
            return "failed", reply.get("reason")
        if kind == "SKIP":
            self._mark_file_failed(transfer_id, file_id)
            self._mark_skipped(transfer_id, file_id)
            return "skip", None
        raise SenderProtocolViolation("invalid COMPLETE response: " + str(kind))

    def _await_file_decision(self, conn, transfer_id, outgoing, reason):
        file_id = outgoing.file_id
        self._mark_file_failed(transfer_id, file_id, reason)
        conn.settimeout(None)
        while True:
            self._check_cancel(transfer_id, conn)
            header, _ = self._recv_with_cancel(conn, transfer_id, None)
            kind = header.get("type")
            if kind == "CANCEL":
                if header.get("transfer_id") != transfer_id:
                    raise SenderProtocolViolation("CANCEL for unknown transfer")
                self._cancel_session(transfer_id)
                return "cancel", None
            if (
                header.get("transfer_id") != transfer_id
                or header.get("file_id") != file_id
            ):
                raise SenderProtocolViolation(
                    "unexpected message while awaiting decision: " + str(kind)
                )
            if kind == "SKIP":
                self._mark_skipped(transfer_id, file_id)
                return "skip", None
            if kind == "RESUME":
                receiver_offset = self._answer_resume(
                    conn, transfer_id, outgoing, header
                )
                if receiver_offset is None:
                    continue
                conditions = {
                    "source_valid": True,
                    "checkpoint_valid": True,
                    "resume_negotiated": True,
                    "offset": receiver_offset,
                }
                if receiver_offset > 0:
                    conditions["sha256_mismatch"] = False
                now = self._now_ns()
                self._storage.update_file_state(
                    file_id,
                    self._next_file_state(file_id, FileEvent.Retry, **conditions),
                    updated_at_ns=now,
                )
                self._storage.update_session_state(
                    transfer_id,
                    self._next_session_state(transfer_id, SessionEvent.Retry),
                    updated_at_ns=now,
                )
                return self._send_chunks(conn, transfer_id, outgoing, receiver_offset)
            raise SenderProtocolViolation(
                "unexpected message while awaiting decision: " + str(kind)
            )

    def _require_ack(self, header, transfer_id, file_id, offset):
        if header.get("type") == "CANCEL":
            if header.get("transfer_id") != transfer_id:
                raise SenderProtocolViolation("CANCEL for unknown transfer")
            self._cancel_session(transfer_id)
            raise SenderCancelled(transfer_id)
        if header.get("type") == "PAUSE":
            if header.get("transfer_id") != transfer_id:
                raise SenderProtocolViolation("PAUSE for unknown transfer")
            return "pause"
        if (
            header.get("type") != "ACK"
            or header.get("transfer_id") != transfer_id
            or header.get("file_id") != file_id
            or header.get("offset") != offset
        ):
            raise SenderProtocolViolation("invalid ACK for offset " + str(offset))
        return "ack"

    def _pause_ack(self, conn, transfer_id, outgoing, checkpoint_offset):
        file_id = outgoing.file_id
        now = self._now_ns()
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
        send_message(
            conn,
            {
                "type": "PAUSE_ACK",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": file_id,
                "offset": checkpoint_offset,
            },
        )
        conn.settimeout(RESUME_TIMEOUT)
        header, _ = recv_message(conn)
        if (
            header.get("type") != "RESUME"
            or header.get("transfer_id") != transfer_id
            or header.get("file_id") != file_id
        ):
            raise SenderProtocolViolation("unexpected response to PAUSE_ACK")
        receiver_offset = self._answer_resume(conn, transfer_id, outgoing, header)
        if receiver_offset is None:
            self._mark_interrupted(transfer_id, file_id)
            raise SenderProtocolViolation("RESUME rejected after PAUSE")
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
        return receiver_offset

    def _answer_resume(self, conn, transfer_id, outgoing, header):
        receiver_offset = header["receiver_offset"]
        try:
            validate_source(
                outgoing.path,
                expected_size=outgoing.size,
                expected_mtime_ns=outgoing.mtime_ns,
                expected_sha256=outgoing.sha256,
            )
        except FileIntegrityError as exc:
            send_message(
                conn,
                {
                    "type": "RESUME_REJECT",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": transfer_id,
                    "file_id": outgoing.file_id,
                    "reason": "SOURCE_MISSING"
                    if isinstance(exc, SourceNotFoundError)
                    else "SOURCE_CHANGED",
                },
            )
            return None
        conn.settimeout(RESUME_TIMEOUT)
        send_message(
            conn,
            {
                "type": "RESUME_ACCEPT",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
                "file_id": outgoing.file_id,
                "offset": receiver_offset,
            },
        )
        return receiver_offset

    def _complete_session(self, transfer_id):
        now = self._now_ns()
        try:
            next_state = self._next_session_state(
                transfer_id, SessionEvent.QueueComplete
            )
        except StateTransitionError:
            return
        self._storage.update_session_state(
            transfer_id,
            next_state,
            updated_at_ns=now,
            completed_at_ns=now,
        )

    def _mark_session_failed(self, transfer_id):
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.FileFailed)
        except StateTransitionError:
            return
        self._storage.update_session_state(
            transfer_id, next_state, updated_at_ns=self._now_ns()
        )

    def _mark_file_failed(self, transfer_id, file_id, reason=None):
        now = self._now_ns()
        try:
            next_state = self._next_file_state(file_id, FileEvent.FileError)
        except StateTransitionError:
            pass
        else:
            self._storage.update_file_state(
                file_id, next_state, updated_at_ns=now, error_code=reason
            )
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.FileFailed)
        except StateTransitionError:
            pass
        else:
            self._storage.update_session_state(
                transfer_id, next_state, updated_at_ns=now
            )

    def _mark_skipped(self, transfer_id, file_id):
        now = self._now_ns()
        try:
            next_state = self._next_file_state(file_id, FileEvent.Skip)
        except StateTransitionError:
            pass
        else:
            self._storage.update_file_state(file_id, next_state, updated_at_ns=now)
            try:
                self._storage.discard_file_partial(file_id, updated_at_ns=now)
            except StorageError:
                pass
        if self._session_state(transfer_id) != SessionState.Failed:
            return
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.Skip)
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
            try:
                next_state = self._next_file_state(record.file_id, FileEvent.Cancel)
            except StateTransitionError:
                continue
            self._storage.update_file_state(
                record.file_id, next_state, updated_at_ns=now
            )
            try:
                self._storage.discard_file_partial(record.file_id, updated_at_ns=now)
            except StorageError:
                pass
        try:
            next_state = self._next_session_state(transfer_id, SessionEvent.Cancel)
        except StateTransitionError:
            return
        self._storage.update_session_state(transfer_id, next_state, updated_at_ns=now)

    def _mark_offer_interrupted(self, transfer_id, files):
        for outgoing in files:
            if self._file_state(outgoing.file_id) != FileState.Completed:
                self._mark_interrupted(transfer_id, outgoing.file_id)

    def _mark_interrupted(self, transfer_id, file_id):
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
