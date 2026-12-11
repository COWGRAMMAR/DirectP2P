import socket
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from src.file_integrity import (
    CHUNK_SIZE,
    FileIntegrityError,
    read_chunk,
    source_fingerprint,
    validate_source,
)
from src.network.protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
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
OFFER_TIMEOUT = 20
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


@dataclass(frozen=True)
class OutgoingFile:
    file_id: str
    path: Path
    name: str
    size: int
    sha256: str
    mtime_ns: int


@dataclass(frozen=True)
class SendResult:
    transfer_id: str
    completed_file_ids: tuple[str, ...]


def prepare_files(paths):
    paths = list(paths)
    if not paths:
        raise ValueError("no files to send")
    prepared = []
    for item in paths:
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

    def send(self, host, port, paths, *, receiver_device_id):
        files = prepare_files(paths)
        transfer_id = str(uuid.uuid4())
        sender_device_id = self._device_id or self._storage.get_device_id()
        self._create_session(transfer_id, sender_device_id, receiver_device_id, files)
        conn = None
        try:
            try:
                conn = self._connect((host, port), TCP_CONNECT_TIMEOUT)
            except OSError:
                self._mark_session_failed(transfer_id)
                raise

            send_message(
                conn,
                self._offer_header(
                    transfer_id, sender_device_id, receiver_device_id, files
                ),
            )
            conn.settimeout(OFFER_TIMEOUT)
            response, _ = recv_message(conn)
            self._handle_offer_response(transfer_id, response)

            completed = []
            for outgoing in files:
                self._send_file(conn, transfer_id, outgoing)
                completed.append(outgoing.file_id)
            self._complete_session(transfer_id)
            return SendResult(transfer_id, tuple(completed))
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass

    def _offer_header(self, transfer_id, sender_device_id, receiver_device_id, files):
        return {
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

    def _create_session(self, transfer_id, sender_device_id, receiver_device_id, files):
        now = self._now_ns()
        self._storage.create_transfer_session(
            TransferRecord(
                transfer_id=transfer_id,
                local_device_id=sender_device_id,
                peer_device_id=receiver_device_id,
                peer_device_name=receiver_device_id,
                direction="outgoing",
                session_state=SessionState.AwaitingApproval,
                created_at_ns=now,
                updated_at_ns=now,
            )
        )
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
        self._storage.add_transfer_files(transfer_id, records)

    def _handle_offer_response(self, transfer_id, header):
        kind = header.get("type")
        if kind == "REJECT":
            session_transition(SessionState.AwaitingApproval, SessionEvent.Reject)
            self._storage.update_session_state(
                transfer_id, SessionState.Rejected, updated_at_ns=self._now_ns()
            )
            raise OfferRejected(transfer_id, header.get("reason"))
        if kind != "ACCEPT" or header.get("transfer_id") != transfer_id:
            self._mark_session_failed(transfer_id)
            raise SenderProtocolViolation("unexpected OFFER response: " + str(kind))
        session_transition(SessionState.AwaitingApproval, SessionEvent.Accept)
        self._storage.update_session_state(
            transfer_id, SessionState.Transferring, updated_at_ns=self._now_ns()
        )

    def _send_file(self, conn, transfer_id, outgoing):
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
            file_transition(
                FileState.Pending,
                FileEvent.Start,
                session_active=True,
                source_valid=True,
            )
            self._storage.update_file_state(
                file_id, FileState.Transferring, updated_at_ns=self._now_ns()
            )

            offset = 0
            while offset < outgoing.size:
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
                conn.settimeout(ACK_TIMEOUT)
                ack, _ = recv_message(conn)
                self._require_ack(ack, transfer_id, file_id, offset)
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
            conn.settimeout(COMPLETE_TIMEOUT)
            done, _ = recv_message(conn)
            self._require_complete_ack(done, transfer_id, file_id)

            now = self._now_ns()
            self._storage.update_file_checkpoint(
                file_id, new_offset_bytes=outgoing.size, updated_at_ns=now
            )
            file_transition(FileState.Transferring, FileEvent.AllBytesReceived)
            self._storage.update_file_state(
                file_id, FileState.Verifying, updated_at_ns=now
            )
            file_transition(FileState.Verifying, FileEvent.VerifySuccess)
            self._storage.update_file_state(
                file_id, FileState.Completed, updated_at_ns=now, completed_at_ns=now
            )
        except SenderProtocolViolation:
            self._mark_interrupted(transfer_id, file_id)
            raise
        except (ProtocolError, OSError, StateTransitionError, StorageError):
            self._mark_interrupted(transfer_id, file_id)
            raise

    def _require_ack(self, header, transfer_id, file_id, offset):
        if (
            header.get("type") != "ACK"
            or header.get("transfer_id") != transfer_id
            or header.get("file_id") != file_id
            or header.get("offset") != offset
        ):
            raise SenderProtocolViolation("invalid ACK for offset " + str(offset))

    def _require_complete_ack(self, header, transfer_id, file_id):
        if (
            header.get("type") != "COMPLETE_ACK"
            or header.get("transfer_id") != transfer_id
            or header.get("file_id") != file_id
        ):
            raise SenderProtocolViolation("invalid COMPLETE_ACK")

    def _complete_session(self, transfer_id):
        now = self._now_ns()
        session_transition(SessionState.Transferring, SessionEvent.QueueComplete)
        self._storage.update_session_state(
            transfer_id,
            SessionState.Completed,
            updated_at_ns=now,
            completed_at_ns=now,
        )

    def _mark_session_failed(self, transfer_id):
        try:
            self._storage.update_session_state(
                transfer_id, SessionState.Failed, updated_at_ns=self._now_ns()
            )
        except StorageError:
            pass

    def _mark_file_failed(self, transfer_id, file_id):
        now = self._now_ns()
        try:
            self._storage.update_file_state(
                file_id, FileState.Failed, updated_at_ns=now
            )
        except StorageError:
            pass
        try:
            self._storage.update_session_state(
                transfer_id, SessionState.Failed, updated_at_ns=now
            )
        except StorageError:
            pass

    def _mark_interrupted(self, transfer_id, file_id):
        now = self._now_ns()
        try:
            self._storage.update_file_state(
                file_id, FileState.Interrupted, updated_at_ns=now
            )
        except StorageError:
            pass
        try:
            self._storage.update_session_state(
                transfer_id, SessionState.Interrupted, updated_at_ns=now
            )
        except StorageError:
            pass
