import os
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from src.file_integrity import sha256_file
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


@dataclass(frozen=True)
class Offer:
    transfer_id: str
    sender_device_id: str
    receiver_device_id: str
    files: tuple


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
    ):
        self._storage = storage
        self._device_id = device_id
        if base_dir is None:
            # shortcut: Linux Documents may differ; DIRECTP2P_RECEIVE_DIR overrides.
            base_dir = Path(
                os.environ.get(
                    "DIRECTP2P_RECEIVE_DIR", Path.home() / "Documents" / "DirectP2P"
                )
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
        self._lock = threading.Lock()
        self._active = False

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
        try:
            claimed = self._claim()
            if not claimed:
                self._reject(conn, _transfer_id(header), "BUSY")
                return
            self._serve(header, conn)
        except Exception:
            # Never raise into the listener thread; a broken session must not kill it.
            pass
        finally:
            if claimed:
                self._release()
            self._close(conn)

    def _serve(self, header, conn):
        local = self._device_id
        if local is None:
            local = self._storage.get_device_id()
        try:
            offer = self._parse_offer(header, local)
        except OfferValidationError:
            self._reject(conn, _transfer_id(header), "INVALID_OFFER")
            return

        session_dir = self._base_dir / offer.transfer_id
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
            self._reject(conn, offer.transfer_id, "REJECTED")
            return

        try:
            session_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return

        try:
            self._create_session(offer, local, session_dir)
        except (StorageError, OSError):
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return

        try:
            self._persist(offer, session_dir)
        except (StorageError, OSError):
            self._fail_session_if_created(offer.transfer_id)
            self._reject(conn, offer.transfer_id, "RECEIVER_ERROR")
            return

        self._accept(conn, offer.transfer_id)
        self._receive_files(conn, offer, session_dir, policies)

    def _parse_offer(self, header, local):
        if not isinstance(header, dict) or header.get("type") != "OFFER":
            raise OfferValidationError("not an OFFER")
        transfer_id = header.get("transfer_id")
        if not isinstance(transfer_id, str) or not transfer_id:
            raise OfferValidationError("invalid transfer_id")
        if header.get("receiver_device_id") != local:
            raise OfferValidationError("receiver does not match local device")
        sender = header.get("sender_device_id")
        if not isinstance(sender, str) or not sender or sender == local:
            raise OfferValidationError("sender is invalid or is the local device")
        items = header.get("files")
        if not isinstance(items, list) or not items:
            raise OfferValidationError("offer has no files")

        seen = set()
        files = []
        for item in items:
            if not isinstance(item, dict):
                raise OfferValidationError("invalid file entry")
            file_id = item.get("file_id")
            if not isinstance(file_id, str) or not file_id or file_id in seen:
                raise OfferValidationError("file_id missing or duplicated")
            name = item.get("name")
            size = item.get("size")
            sha = item.get("sha256")
            _validate_sha256(sha)
            _validate_name(name)
            if not _is_int(size) or size < 0:
                raise OfferValidationError("size must be a non-negative integer")
            seen.add(file_id)
            files.append(OfferFile(file_id, name, size, sha))

        return Offer(transfer_id, sender, local, tuple(files))

    def _resolve_conflicts(self, offer, session_dir):
        policies = {}
        for f in offer.files:
            destination = session_dir / f.name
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

    def _create_session(self, offer, local, session_dir):
        now = self._now_ns()
        self._storage.create_transfer_session(
            TransferRecord(
                transfer_id=offer.transfer_id,
                local_device_id=local,
                peer_device_id=offer.sender_device_id,
                peer_device_name=offer.sender_device_id,
                direction="incoming",
                session_state=SessionState.AwaitingApproval,
                created_at_ns=now,
                updated_at_ns=now,
                session_dir=str(session_dir),
            )
        )

    def _persist(self, offer, session_dir):
        now = self._now_ns()
        session_transition(SessionState.AwaitingApproval, SessionEvent.Accept)
        self._storage.update_session_state(
            offer.transfer_id, SessionState.Transferring, updated_at_ns=now
        )
        records = []
        for index, f in enumerate(offer.files):
            records.append(
                TransferFileRecord(
                    file_id=f.file_id,
                    transfer_id=offer.transfer_id,
                    file_index=index,
                    original_name=f.name,
                    final_name=None,
                    size_bytes=f.size,
                    sha256_expected=f.sha256,
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=None,
                    source_path=None,
                    destination_path=None,
                    part_path=str(session_dir / (f.file_id + ".part")),
                    created_at_ns=now,
                    updated_at_ns=now,
                )
            )
        self._storage.add_transfer_files(offer.transfer_id, records)

    def _receive_files(self, conn, offer, session_dir, policies):
        for f in offer.files:
            part_path = session_dir / (f.file_id + ".part")
            if not self._receive_one(
                conn, offer.transfer_id, f, part_path, session_dir, policies
            ):
                return
        try:
            session_transition(SessionState.Transferring, SessionEvent.QueueComplete)
            now = self._now_ns()
            self._storage.update_session_state(
                offer.transfer_id,
                SessionState.Completed,
                updated_at_ns=now,
                completed_at_ns=now,
            )
        except (StateTransitionError, StorageError):
            pass

    def _receive_one(self, conn, transfer_id, f, part_path, session_dir, policies):
        file_id = f.file_id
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
            writer = self._part_writer(part_path, f.size, file_id)
        except Exception:
            self._fail(transfer_id, file_id)
            return False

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

                if not payload:
                    if offset == writer.offset == f.size:
                        self._send_ack(conn, transfer_id, file_id, offset)
                        continue
                    raise ProtocolViolation("empty payload before end of file")

                if end <= writer.offset:
                    self._send_ack(conn, transfer_id, file_id, offset)
                    continue

                if offset != writer.offset:
                    raise ProtocolViolation("chunk offset leaves a gap or overlaps")

                try:
                    writer.write_chunk(offset, payload)
                except Exception:
                    writer.close()
                    self._fail(transfer_id, file_id)
                    return False
                self._send_ack(conn, transfer_id, file_id, offset)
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
            return False

        writer.close()
        return self._verify_and_finalize(
            conn, transfer_id, f, part_path, session_dir, policies
        )

    def _verify_and_finalize(self, conn, transfer_id, f, part_path, session_dir, policies):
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
            file_transition(FileState.Transferring, FileEvent.AllBytesReceived)
            self._storage.update_file_state(
                file_id, FileState.Verifying, updated_at_ns=self._now_ns()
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
            session_dir, f.name, policies.get(file_id, "rename")
        )
        if not _is_inside(destination, session_dir):
            self._fail_verifying(transfer_id, file_id, code="UNSAFE_PATH")
            return False

        try:
            os.replace(part_path, destination)
        except OSError:
            self._fail_verifying(transfer_id, file_id)
            return False

        now = self._now_ns()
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

    def _resolve_destination(self, session_dir, name, policy):
        destination = session_dir / name
        if policy == "overwrite" or not destination.exists():
            return destination
        stem, suffix = os.path.splitext(name)
        counter = 1
        while True:
            candidate = session_dir / "{} ({}){}".format(stem, counter, suffix)
            if not candidate.exists():
                return candidate
            counter += 1

    # State writes: failures here never raise to the caller.

    def _fail(self, transfer_id, file_id):
        now = self._now_ns()
        try:
            file_transition(FileState.Transferring, FileEvent.FileError)
            self._storage.update_file_state(
                file_id, FileState.Failed, updated_at_ns=now
            )
        except (StateTransitionError, StorageError):
            pass
        try:
            session_transition(SessionState.Transferring, SessionEvent.FileFailed)
            self._storage.update_session_state(
                transfer_id, SessionState.Failed, updated_at_ns=now
            )
        except (StateTransitionError, StorageError):
            pass

    def _fail_verifying(self, transfer_id, file_id, code=None, message=None):
        now = self._now_ns()
        try:
            file_transition(FileState.Verifying, FileEvent.VerifyFailed)
            self._storage.update_file_state(
                file_id,
                FileState.Failed,
                updated_at_ns=now,
                error_code=code,
                error_message=message,
            )
        except (StateTransitionError, StorageError):
            pass
        try:
            session_transition(SessionState.Transferring, SessionEvent.FileFailed)
            self._storage.update_session_state(
                transfer_id,
                SessionState.Failed,
                updated_at_ns=now,
                error_code=code,
                error_message=message,
            )
        except (StateTransitionError, StorageError):
            pass

    def _interrupt(self, transfer_id, file_id):
        now = self._now_ns()
        try:
            file_transition(FileState.Transferring, FileEvent.Interrupt)
            self._storage.update_file_state(
                file_id, FileState.Interrupted, updated_at_ns=now
            )
        except (StateTransitionError, StorageError):
            pass
        try:
            session_transition(SessionState.Transferring, SessionEvent.Interrupt)
            self._storage.update_session_state(
                transfer_id, SessionState.Interrupted, updated_at_ns=now
            )
        except (StateTransitionError, StorageError):
            pass

    def _fail_session_if_created(self, transfer_id):
        try:
            self._storage.update_session_state(
                transfer_id, SessionState.Failed, updated_at_ns=self._now_ns()
            )
        except StorageError:
            pass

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

    def _accept(self, conn, transfer_id):
        self._send(
            conn,
            {
                "type": "ACCEPT",
                "protocol_version": PROTOCOL_VERSION,
                "transfer_id": transfer_id,
            },
        )

    def _send_ack(self, conn, transfer_id, file_id, offset):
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
