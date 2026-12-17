import hashlib
import os
import socket
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from src.file_integrity import CHUNK_SIZE
from src.network.listener import TcpListener
from src.network.protocol import recv_message, send_message
from src.storage import (
    StorageError,
    StorageNotFoundError,
    StorageTransactionError,
    TransferFileRecord,
    TransferRecord,
    open_storage,
)
from src.transfer.part_file import PartFileWriter
from src.transfer.receiver import Receiver
from src.transfer.state import FileState, SessionState

SELF_ID = "22222222-2222-4222-8222-222222222222"
PEER_ID = "33333333-3333-4333-8333-333333333333"
TRANSFER_ID = "11111111-1111-4111-8111-111111111111"
FILE_ID = "44444444-4444-4444-8444-444444444444"
FILE_ID2 = "55555555-5555-4555-8555-555555555555"
OTHER_ID = "66666666-6666-4666-8666-666666666666"

DATA = b"hello world"


class FakeConnection:
    def __init__(self, data=b""):
        self.incoming = bytearray(data)
        self.outgoing = bytearray()
        self.closed = 0

    def recv(self, n):
        part = bytes(self.incoming[:n])
        del self.incoming[:n]
        return part

    def sendall(self, data):
        self.outgoing.extend(data)

    def settimeout(self, value):
        self.timeout = value

    def close(self):
        self.closed += 1


class RecordingWriter:
    def __init__(self, inner):
        self.inner = inner
        self.calls = []

    @property
    def offset(self):
        return self.inner.offset

    def write_chunk(self, offset, payload):
        self.calls.append(offset)
        return self.inner.write_chunk(offset, payload)

    def close(self):
        self.inner.close()


class FailingWriter:
    def __init__(self):
        self.offset = 0
        self.closed = False

    def write_chunk(self, offset, payload):
        raise RuntimeError("simulated durability failure")

    def close(self):
        self.closed = True


class FailAfterWriter:
    def __init__(self, inner, fail_after=1):
        self.inner = inner
        self.fail_after = fail_after
        self.calls = 0

    @property
    def offset(self):
        return self.inner.offset

    def write_chunk(self, offset, payload):
        if self.calls >= self.fail_after:
            raise RuntimeError("simulated write failure")
        self.calls += 1
        return self.inner.write_chunk(offset, payload)

    def close(self):
        self.inner.close()


class ScriptedEvent:
    """Decision event that hands out a fixed list of values, one per wait()."""

    def __init__(self, decision, values):
        self.decision = decision
        self.values = list(values)

    def wait(self, timeout):
        if not self.values:
            return False
        self.decision["value"] = self.values.pop(0)
        return True

    def clear(self):
        pass


class CancelOnWait:
    """Decision event that raises the cancel flag instead of returning a value."""

    def __init__(self, control):
        self.control = control

    def wait(self, timeout):
        self.control["cancel_event"].set()
        return False

    def clear(self):
        pass


class StateRecordingEvent:
    """Decision event that records the file and session state, then resumes."""

    def __init__(self, decision, storage, file_id, transfer_id):
        self.decision = decision
        self.storage = storage
        self.file_id = file_id
        self.transfer_id = transfer_id
        self.observed = None

    def wait(self, timeout):
        record = self.storage.get_transfer_file(self.file_id)
        session = self.storage.get_transfer_session(self.transfer_id).transfer
        self.observed = (record.file_state, session.session_state)
        self.decision["value"] = "resume"
        return True

    def clear(self):
        pass


def sha(data=DATA):
    return hashlib.sha256(data).hexdigest()


def offer_file(
    file_id=FILE_ID, name="a.txt", size=None, digest=None, relative_path=None
):
    entry = {
        "file_id": file_id,
        "name": name,
        "size": len(DATA) if size is None else size,
        "sha256": sha() if digest is None else digest,
    }
    if relative_path is not None:
        entry["relative_path"] = relative_path
    return entry


def offer_header(
    files=None,
    transfer_id=TRANSFER_ID,
    sender=PEER_ID,
    receiver=SELF_ID,
    root_name=None,
    directories=None,
):
    header = {
        "type": "OFFER",
        "protocol_version": 1,
        "transfer_id": transfer_id,
        "sender_device_id": sender,
        "receiver_device_id": receiver,
        "files": [offer_file()] if files is None else files,
    }
    if root_name is not None:
        header["root_name"] = root_name
    if directories is not None:
        header["directories"] = directories
    return header


def chunk_frame(offset, payload, transfer_id=TRANSFER_ID, file_id=FILE_ID):
    return (
        {
            "type": "CHUNK",
            "protocol_version": 1,
            "transfer_id": transfer_id,
            "file_id": file_id,
            "offset": offset,
            "payload_size": len(payload),
        },
        payload,
    )


def complete_frame(transfer_id=TRANSFER_ID, file_id=FILE_ID):
    return (
        {
            "type": "COMPLETE",
            "protocol_version": 1,
            "transfer_id": transfer_id,
            "file_id": file_id,
        },
        b"",
    )


def resume_accept_frame(offset, transfer_id=TRANSFER_ID, file_id=FILE_ID):
    return (
        {
            "type": "RESUME_ACCEPT",
            "protocol_version": 1,
            "transfer_id": transfer_id,
            "file_id": file_id,
            "offset": offset,
        },
        b"",
    )


def resume_reject_frame(
    reason="SOURCE_CHANGED", transfer_id=TRANSFER_ID, file_id=FILE_ID
):
    return (
        {
            "type": "RESUME_REJECT",
            "protocol_version": 1,
            "transfer_id": transfer_id,
            "file_id": file_id,
            "reason": reason,
        },
        b"",
    )


def pause_ack_frame(offset, transfer_id=TRANSFER_ID, file_id=FILE_ID):
    return (
        {
            "type": "PAUSE_ACK",
            "protocol_version": 1,
            "transfer_id": transfer_id,
            "file_id": file_id,
            "offset": offset,
        },
        b"",
    )


def encode(frames):
    buffer = FakeConnection()
    for header, payload in frames:
        send_message(buffer, header, payload)
    return bytes(buffer.outgoing)


def connection(*frames):
    return FakeConnection(encode(frames))


def read_all(conn):
    reader = FakeConnection(bytes(conn.outgoing))
    messages = []
    while reader.incoming:
        messages.append(recv_message(reader))
    return messages


class ReceiverTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.storage = open_storage(self.dir / "db.sqlite")
        self.addCleanup(self.storage.close)
        self.storage.initialize_device_id(SELF_ID)
        self.base_dir = self.dir / "recv"

    def receiver(self, **kwargs):
        kwargs.setdefault("device_id", SELF_ID)
        kwargs.setdefault("base_dir", self.base_dir)
        return Receiver(self.storage, **kwargs)

    def session_dir(self, transfer_id=TRANSFER_ID):
        return Path(self.storage.get_transfer_session(transfer_id).transfer.session_dir)

    def received_entries(self):
        if not self.base_dir.exists():
            return []
        return list(self.base_dir.iterdir())

    def control(self, *decisions, cancelled=False, paused=False):
        cancel = threading.Event()
        if cancelled:
            cancel.set()
        pause = threading.Event()
        if paused:
            pause.set()
        decision = {"event": None, "value": None}
        decision["event"] = ScriptedEvent(decision, decisions)
        return {
            "cancel_event": cancel,
            "pause_event": pause,
            "decision": decision,
        }

    def assert_no_session(self, transfer_id=TRANSFER_ID):
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(transfer_id)

    def seed_incoming(
        self,
        *,
        checkpoint=0,
        part_bytes=None,
        file_state=FileState.Interrupted,
        session_state=SessionState.Interrupted,
        original_name="a.txt",
    ):
        now = 123
        session_dir = self.base_dir / TRANSFER_ID
        session_dir.mkdir(parents=True)
        self.storage.create_transfer_session(
            TransferRecord(
                transfer_id=TRANSFER_ID,
                local_device_id=SELF_ID,
                peer_device_id=PEER_ID,
                peer_device_name=PEER_ID,
                direction="incoming",
                session_state=SessionState.Transferring,
                created_at_ns=now,
                updated_at_ns=now,
                session_dir=str(session_dir),
            )
        )
        part_path = session_dir / (FILE_ID + ".part")
        self.storage.add_transfer_files(
            TRANSFER_ID,
            [
                TransferFileRecord(
                    file_id=FILE_ID,
                    transfer_id=TRANSFER_ID,
                    file_index=0,
                    original_name=original_name,
                    final_name=None,
                    size_bytes=len(DATA),
                    sha256_expected=sha(),
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=None,
                    source_path=None,
                    destination_path=None,
                    part_path=str(part_path),
                    created_at_ns=now,
                    updated_at_ns=now,
                )
            ],
        )
        if file_state == FileState.Completed:
            checkpoint = len(DATA)
        if checkpoint:
            self.storage.update_file_checkpoint(
                FILE_ID, new_offset_bytes=checkpoint, updated_at_ns=now
            )
        self.storage.update_file_state(
            FILE_ID, FileState.Transferring, updated_at_ns=now
        )
        if file_state == FileState.Completed:
            self.storage.update_file_state(
                FILE_ID, FileState.Verifying, updated_at_ns=now
            )
            self.storage.update_file_state(
                FILE_ID, FileState.Completed, updated_at_ns=now, completed_at_ns=now
            )
        elif file_state != FileState.Transferring:
            self.storage.update_file_state(FILE_ID, file_state, updated_at_ns=now)
        if session_state != SessionState.Transferring:
            self.storage.update_session_state(
                TRANSFER_ID, session_state, updated_at_ns=now
            )
        if part_bytes is not None:
            part_path.write_bytes(part_bytes)
        return part_path

    def assert_rejected(self, conn, reason):
        messages = read_all(conn)
        self.assertEqual(len(messages), 1)
        header = messages[0][0]
        self.assertEqual(header["type"], "REJECT")
        self.assertEqual(header["reason"], reason)
        self.assertTrue(conn.closed)


class SessionDirTests(ReceiverTestBase):
    def test_default_base_dir_is_downloads(self):
        with mock.patch.dict(os.environ, {"DIRECTP2P_RECEIVE_DIR": ""}), mock.patch(
            "src.transfer.receiver.default_receive_dir",
            return_value=Path.home() / "Downloads" / "DirectP2P",
        ):
            receiver = Receiver(self.storage, device_id=SELF_ID)
        self.assertEqual(receiver._base_dir, Path.home() / "Downloads" / "DirectP2P")

    def test_session_dir_collision_gets_suffix(self):
        ns = 1_700_000_000_000_000_000
        stamp = datetime.fromtimestamp(ns / 1_000_000_000).strftime("%d-%m-%Y")
        (self.base_dir / stamp).mkdir(parents=True)
        receiver = self.receiver(now_ns=lambda: ns)
        self.assertEqual(receiver._next_session_dir().name, stamp + "-2")


class OfferTests(ReceiverTestBase):
    def test_valid_offer_accepts_and_persists(self):
        captured = {}

        def factory(path, size, file_id):
            captured["session"] = self.storage.get_transfer_session(
                TRANSFER_ID
            ).transfer.session_state
            captured["file"] = self.storage.get_transfer_file(FILE_ID).file_state
            return FailingWriter()

        receiver = self.receiver(approve=lambda offer: True, part_writer=factory)
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)

        messages = read_all(conn)
        self.assertEqual(messages[0][0]["type"], "ACCEPT")
        self.assertTrue(conn.closed)

        detail = self.storage.get_transfer_session(TRANSFER_ID)
        self.assertEqual(detail.transfer.peer_device_id, PEER_ID)
        self.assertEqual(detail.transfer.peer_device_name, PEER_ID)
        self.assertEqual(detail.transfer.direction, "incoming")
        session_dir = Path(detail.transfer.session_dir)
        self.assertEqual(session_dir.parent, self.base_dir)
        metadata = session_dir / (TRANSFER_ID + ".txt")
        self.assertTrue(metadata.exists())
        self.assertIn(TRANSFER_ID, metadata.read_text(encoding="utf-8"))

        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.original_name, "a.txt")
        self.assertEqual(record.size_bytes, len(DATA))
        self.assertEqual(record.file_index, 0)
        self.assertEqual(
            record.part_path,
            str(self.session_dir() / (FILE_ID + ".part")),
        )
        self.assertEqual(captured["session"], SessionState.Transferring)
        self.assertEqual(captured["file"], FileState.Transferring)

    def test_device_id_resolved_from_storage(self):
        receiver = self.receiver(
            device_id=None,
            approve=lambda offer: True,
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        self.assertEqual(read_all(conn)[0][0]["type"], "ACCEPT")

    def test_peer_name_resolver_used(self):
        receiver = self.receiver(
            approve=lambda offer: True,
            part_writer=lambda path, size, file_id: FailingWriter(),
            peer_name=lambda sender_id: "Named Peer",
        )
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        detail = self.storage.get_transfer_session(TRANSFER_ID)
        self.assertEqual(detail.transfer.peer_device_name, "Named Peer")

    def test_peer_name_resolver_error_falls_back_to_id(self):
        def boom(sender_id):
            raise RuntimeError("resolver failed")

        receiver = self.receiver(
            approve=lambda offer: True,
            part_writer=lambda path, size, file_id: FailingWriter(),
            peer_name=boom,
        )
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        detail = self.storage.get_transfer_session(TRANSFER_ID)
        self.assertEqual(detail.transfer.peer_device_name, PEER_ID)

    def test_wrong_receiver_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header(receiver=OTHER_ID), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()
        self.assertEqual(self.received_entries(), [])

    def test_sender_equals_local_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header(sender=SELF_ID), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_non_hex_hash_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header([offer_file(digest="z" * 64)]), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_unsafe_names_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        for name in ["../x", "a/b", "a\\b", "", ".", "..", "a\x00b"]:
            with self.subTest(name=name):
                conn = FakeConnection()
                receiver.on_offer(offer_header([offer_file(name=name)]), conn)
                self.assert_rejected(conn, "INVALID_OFFER")
                self.assert_no_session()

    def test_non_uuid_transfer_id_rejected_before_mkdir(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        # protocol.validate refuses to put a non-UUID transfer_id on the wire,
        # so the REJECT is asserted at the receiver, not in conn.outgoing.
        with mock.patch.object(receiver, "_reject") as reject:
            receiver.on_offer(offer_header(transfer_id="../outside"), conn)
        reject.assert_called_once()
        self.assertEqual(reject.call_args[0][2], "INVALID_OFFER")
        self.assertEqual(read_all(conn), [])
        self.assertFalse(self.base_dir.exists())
        self.assertFalse((self.dir / "outside").exists())

    def test_non_uuid_file_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header([offer_file(file_id="../../evil")]), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()
        self.assertEqual(list(self.dir.rglob("*.part")), [])

    def test_duplicate_file_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header([offer_file(), offer_file()]), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_approval_rejected(self):
        receiver = self.receiver()
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        self.assert_rejected(conn, "REJECTED")
        detail = self.storage.get_transfer_session(TRANSFER_ID)
        self.assertEqual(detail.transfer.session_state, SessionState.Rejected)
        self.assertTrue(all(f.file_state == FileState.Pending for f in detail.files))
        self.assertEqual(self.received_entries(), [])

    def test_busy_rejects_second_offer(self):
        receiver = self.receiver(approve=lambda offer: True)
        self.assertTrue(receiver._claim())
        self.assertTrue(receiver.is_busy())
        try:
            conn = FakeConnection()
            receiver.on_offer(offer_header(), conn)
        finally:
            receiver._release()
        self.assert_rejected(conn, "BUSY")
        self.assert_no_session()
        self.assertFalse(receiver.is_busy())

    def test_storage_failure_while_persisting(self):
        receiver = self.receiver(
            approve=lambda offer: True,
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = FakeConnection()
        with mock.patch.object(
            self.storage,
            "create_transfer_with_files",
            side_effect=StorageError("boom"),
        ):
            receiver.on_offer(offer_header(), conn)
        self.assert_rejected(conn, "RECEIVER_ERROR")
        self.assert_no_session()

    def test_existing_transfer_id_is_not_flipped_to_failed(self):
        now = 123
        digest = hashlib.sha256(b"abc").hexdigest()
        session_dir = str(self.base_dir / TRANSFER_ID)
        self.storage.create_transfer_session(
            TransferRecord(
                transfer_id=TRANSFER_ID,
                local_device_id=SELF_ID,
                peer_device_id=PEER_ID,
                peer_device_name=PEER_ID,
                direction="incoming",
                session_state=SessionState.Completed,
                created_at_ns=now,
                updated_at_ns=now,
                completed_at_ns=now,
                session_dir=session_dir,
            )
        )
        self.storage.add_transfer_files(
            TRANSFER_ID,
            [
                TransferFileRecord(
                    file_id=FILE_ID,
                    transfer_id=TRANSFER_ID,
                    file_index=0,
                    original_name="seed.txt",
                    final_name="seed.txt",
                    size_bytes=3,
                    sha256_expected=digest,
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=None,
                    source_path=None,
                    destination_path=None,
                    part_path=None,
                    created_at_ns=now,
                    updated_at_ns=now,
                )
            ],
        )
        self.storage.update_file_checkpoint(
            FILE_ID, new_offset_bytes=3, updated_at_ns=now
        )
        self.storage.update_file_state(
            FILE_ID, FileState.Transferring, updated_at_ns=now
        )
        self.storage.update_file_state(FILE_ID, FileState.Verifying, updated_at_ns=now)
        self.storage.mark_file_completed(
            FILE_ID,
            final_name="seed.txt",
            destination_path=session_dir + "/seed.txt",
            sha256_verified=digest,
            size_bytes=3,
            updated_at_ns=now,
            completed_at_ns=now,
        )

        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)

        self.assert_rejected(conn, "SESSION_MISMATCH")
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )


class FolderOfferTests(ReceiverTestBase):
    def test_folder_layout_creates_root_nested_and_empty_dirs(self):
        files = [offer_file(name="logo.png", relative_path="assets/logo.png")]
        header = offer_header(
            files,
            root_name="Project",
            directories=["assets/empty", "src/nested/empty"],
        )
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(header, conn)

        messages = read_all(conn)
        self.assertEqual(messages[0][0]["type"], "ACCEPT")
        self.assertTrue(messages[0][0]["folder_layout"])
        session_dir = self.session_dir()
        self.assertEqual(
            (session_dir / "Project" / "assets" / "logo.png").read_bytes(), DATA
        )
        self.assertTrue((session_dir / "Project" / "assets" / "empty").is_dir())
        self.assertTrue((session_dir / "Project" / "src" / "nested" / "empty").is_dir())
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )

    def test_folder_with_only_empty_directories_completes(self):
        header = offer_header([], root_name="Root", directories=["a", "a/b"])
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(header, conn)

        self.assertEqual(read_all(conn)[0][0]["type"], "ACCEPT")
        session_dir = self.session_dir()
        self.assertTrue((session_dir / "Root" / "a" / "b").is_dir())
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )

    def test_root_without_files_creates_root(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header([], root_name="Only"), conn)

        self.assertEqual(read_all(conn)[0][0]["type"], "ACCEPT")
        self.assertTrue((self.session_dir() / "Only").is_dir())

    def test_same_basename_in_different_subdirectories(self):
        files = [
            offer_file(file_id=FILE_ID, name="a.txt", relative_path="one/a.txt"),
            offer_file(file_id=FILE_ID2, name="a.txt", relative_path="two/a.txt"),
        ]
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(
            chunk_frame(0, DATA),
            complete_frame(),
            chunk_frame(0, DATA, file_id=FILE_ID2),
            complete_frame(file_id=FILE_ID2),
        )
        receiver.on_offer(offer_header(files, root_name="Root"), conn)

        session_dir = self.session_dir()
        self.assertEqual((session_dir / "Root" / "one" / "a.txt").read_bytes(), DATA)
        self.assertEqual((session_dir / "Root" / "two" / "a.txt").read_bytes(), DATA)

    def test_unicode_and_space_names(self):
        name = "na me #1 & 50%.txt"
        files = [offer_file(name=name, relative_path=f"sub dir/{name}")]
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(files, root_name="Rööt"), conn)

        self.assertEqual(
            (self.session_dir() / "Rööt" / "sub dir" / name).read_bytes(), DATA
        )

    def test_root_without_relative_path_places_name_under_root(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(root_name="Root"), conn)

        self.assertEqual((self.session_dir() / "Root" / "a.txt").read_bytes(), DATA)

    def test_relative_path_without_root(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header([offer_file(relative_path="sub/a.txt")]), conn)

        self.assertEqual((self.session_dir() / "sub" / "a.txt").read_bytes(), DATA)

    def test_plain_accept_has_no_folder_signal(self):
        receiver = self.receiver(
            approve=lambda offer: True,
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)

        header = read_all(conn)[0][0]
        self.assertEqual(header["type"], "ACCEPT")
        self.assertNotIn("folder_layout", header)

    def test_empty_files_without_root_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header([]), conn)

        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_invalid_paths_rejected_without_session(self):
        long_segment = "a" * 256
        long_total = "/".join(["a" * 205] * 5)
        cases = [
            ("parent", "../a.txt", "a.txt"),
            ("nested parent", "a/../../a.txt", "a.txt"),
            ("absolute", "/a.txt", "a.txt"),
            ("drive absolute", "C:/a.txt", "a.txt"),
            ("drive relative", "C:a.txt", "a.txt"),
            ("unc", "\\\\server\\share\\a.txt", "a.txt"),
            ("backslash", "a\\b.txt", "b.txt"),
            ("double slash", "a//b.txt", "b.txt"),
            ("leading dot", "./a.txt", "a.txt"),
            ("middle dot", "a/./b.txt", "b.txt"),
            ("trailing slash", "a/", "a"),
            ("nul", "a/\x00b.txt", "b.txt"),
            ("empty", "", "a.txt"),
            ("lone surrogate", "\ud800.txt", "a.txt"),
            ("name mismatch", "sub/b.txt", "a.txt"),
            ("trailing dot", "a./b.txt", "b.txt"),
            ("trailing space", "a /b.txt", "b.txt"),
            ("forbidden char", "a?.txt", "a?.txt"),
            ("reserved name", "CON.txt", "CON.txt"),
            ("reserved with extension", "aux.log", "aux.log"),
            ("reserved com", "COM1", "COM1"),
            ("segment too long", long_segment, long_segment),
            ("path too long", long_total, "a" * 205),
        ]
        for label, relative, name in cases:
            with self.subTest(label=label):
                receiver = self.receiver(approve=lambda offer: True)
                conn = FakeConnection()
                receiver.on_offer(
                    offer_header([offer_file(name=name, relative_path=relative)]),
                    conn,
                )
                self.assert_rejected(conn, "INVALID_OFFER")
                self.assert_no_session()
                self.assertEqual(self.received_entries(), [])

    def test_invalid_root_names_rejected(self):
        cases = [
            ("parent", "../x"),
            ("separator", "a/b"),
            ("drive", "C:"),
            ("empty", ""),
            ("lone surrogate", "\ud800"),
            ("reserved", "CON"),
            ("trailing dot", "x."),
        ]
        for label, root in cases:
            with self.subTest(label=label):
                receiver = self.receiver(approve=lambda offer: True)
                conn = FakeConnection()
                receiver.on_offer(offer_header([offer_file()], root_name=root), conn)
                self.assert_rejected(conn, "INVALID_OFFER")
                self.assert_no_session()

    def test_cross_entry_conflicts_rejected(self):
        cases = [
            (
                "duplicate relative path",
                [
                    offer_file(relative_path="a.txt"),
                    offer_file(file_id=FILE_ID2, relative_path="a.txt"),
                ],
                None,
                None,
            ),
            (
                "file equals directory",
                [offer_file(relative_path="a.txt")],
                None,
                ["a.txt"],
            ),
            (
                "file is parent of file",
                [
                    offer_file(name="a", relative_path="a"),
                    offer_file(file_id=FILE_ID2, name="b.txt", relative_path="a/b.txt"),
                ],
                None,
                None,
            ),
            ("duplicate directory", [], "Root", ["x", "x"]),
            (
                "case conflict between files",
                [
                    offer_file(relative_path="A.txt"),
                    offer_file(file_id=FILE_ID2, relative_path="a.txt"),
                ],
                None,
                None,
            ),
            ("case conflict between directories", [], "Root", ["A", "a"]),
            (
                "case conflict file and directory",
                [offer_file(relative_path="A.txt")],
                None,
                ["a.txt"],
            ),
        ]
        for label, files, root, directories in cases:
            with self.subTest(label=label):
                receiver = self.receiver(approve=lambda offer: True)
                conn = FakeConnection()
                receiver.on_offer(
                    offer_header(files, root_name=root, directories=directories), conn
                )
                self.assert_rejected(conn, "INVALID_OFFER")
                self.assert_no_session()

    def test_path_length_boundaries_accepted(self):
        receiver = self.receiver()
        segment = "a" * 255
        parsed = receiver._parse_offer(
            offer_header([offer_file(name=segment, relative_path=segment)]), SELF_ID
        )
        self.assertEqual(parsed.files[0].relative_path, segment)

        total = "/".join(["a" * 204] * 5)
        self.assertEqual(len(total), 1024)
        receiver._parse_offer(
            offer_header([offer_file(name="a" * 204, relative_path=total)]), SELF_ID
        )

    def test_mkdir_failure_rejects_without_session(self):
        forced = self.base_dir / "forced"
        forced.mkdir(parents=True)
        (forced / "Root").mkdir()
        (forced / "Root" / "blocker").write_text("x", encoding="utf-8")
        receiver = self.receiver(approve=lambda offer: True)
        patcher = mock.patch.object(receiver, "_next_session_dir", return_value=forced)
        patcher.start()
        self.addCleanup(patcher.stop)
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([], root_name="Root", directories=["blocker/sub"]), conn
        )

        self.assert_rejected(conn, "RECEIVER_ERROR")
        self.assert_no_session()

    def test_metadata_write_failure_rejects_without_session(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        with mock.patch.object(
            receiver, "_write_metadata", side_effect=OSError("boom")
        ):
            receiver.on_offer(offer_header([], root_name="Root"), conn)

        self.assert_rejected(conn, "RECEIVER_ERROR")
        self.assert_no_session()

    def test_parent_directory_failure_keeps_old_file(self):
        forced = self.base_dir / "forced"
        forced.mkdir(parents=True)
        (forced / "sub").write_bytes(b"old")
        receiver = self.receiver(
            approve=lambda offer: True, control=self.control("retry")
        )
        patcher = mock.patch.object(receiver, "_next_session_dir", return_value=forced)
        patcher.start()
        self.addCleanup(patcher.stop)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header([offer_file(relative_path="sub/a.txt")]), conn)

        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("FILE_FAILED", types)
        self.assertEqual((forced / "sub").read_bytes(), b"old")
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )

    def test_metadata_contains_root_and_relative_path(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(
            offer_header([offer_file(relative_path="sub/a.txt")], root_name="Project"),
            conn,
        )

        text = (self.session_dir() / (TRANSFER_ID + ".txt")).read_text(encoding="utf-8")
        self.assertIn("root: Project", text)
        self.assertIn("sub/a.txt", text)

    def test_approval_receives_folder_fields(self):
        captured = {}

        def approve(offer):
            captured["offer"] = offer
            return True

        receiver = self.receiver(
            approve=approve,
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([offer_file(relative_path="sub/a.txt")], root_name="Root"),
            conn,
        )

        self.assertEqual(captured["offer"].root_name, "Root")
        self.assertEqual(captured["offer"].files[0].relative_path, "sub/a.txt")


class ChunkTests(ReceiverTestBase):
    def test_full_and_last_chunk_written(self):
        data = b"a" * CHUNK_SIZE + b"tail"
        files = [offer_file(size=len(data), digest=sha(data))]
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(
            chunk_frame(0, data[:CHUNK_SIZE]),
            chunk_frame(CHUNK_SIZE, data[CHUNK_SIZE:]),
            complete_frame(),
        )
        receiver.on_offer(offer_header(files), conn)

        messages = read_all(conn)
        self.assertEqual(
            [m[0]["type"] for m in messages],
            ["ACCEPT", "ACK", "ACK", "COMPLETE_ACK"],
        )
        self.assertEqual(messages[1][0]["offset"], 0)
        self.assertEqual(messages[2][0]["offset"], CHUNK_SIZE)

        destination = self.session_dir() / "a.txt"
        self.assertEqual(destination.read_bytes(), data)
        self.assertFalse((self.session_dir() / (FILE_ID + ".part")).exists())
        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(record.sha256_verified, sha(data))
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )

    def test_empty_payload_at_end_accepted(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(
            chunk_frame(0, DATA),
            chunk_frame(len(DATA), b""),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)
        messages = read_all(conn)
        self.assertEqual(
            [m[0]["type"] for m in messages],
            ["ACCEPT", "ACK", "ACK", "COMPLETE_ACK"],
        )
        self.assertEqual(messages[2][0]["offset"], len(DATA))
        self.assertTrue((self.session_dir() / "a.txt").exists())

    def test_empty_payload_mid_file_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, b""))
        receiver.on_offer(offer_header(), conn)
        messages = read_all(conn)
        self.assertEqual([m[0]["type"] for m in messages], ["ACCEPT"])
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state,
            FileState.Interrupted,
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )

    def test_offset_gap_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(5, b"xyz"))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT"])
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )

    def test_offset_overlap_rejected(self):
        files = [offer_file(size=11)]
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(
            chunk_frame(0, b"abcdef"),
            chunk_frame(3, b"wxyz"),
        )
        receiver.on_offer(offer_header(files), conn)
        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT", "ACK"])
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )

    def test_wrong_transfer_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA, transfer_id=OTHER_ID))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT"])
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )

    def test_wrong_file_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA, file_id=OTHER_ID))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT"])
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )

    def test_duplicate_chunk_not_written_twice(self):
        part1, part2 = DATA[:5], DATA[5:]
        captured = {}

        def factory(path, size, file_id):
            writer = RecordingWriter(
                PartFileWriter.open(
                    path, expected_size=size, storage=self.storage, file_id=file_id
                )
            )
            captured["writer"] = writer
            return writer

        receiver = self.receiver(approve=lambda offer: True, part_writer=factory)
        conn = connection(
            chunk_frame(0, part1),
            chunk_frame(0, part1),
            chunk_frame(len(part1), part2),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        messages = read_all(conn)
        self.assertEqual(
            [m[0]["type"] for m in messages],
            ["ACCEPT", "ACK", "ACK", "ACK", "COMPLETE_ACK"],
        )
        self.assertEqual(captured["writer"].calls, [0, len(part1)])
        self.assertEqual((self.session_dir() / "a.txt").read_bytes(), DATA)

    def test_write_failure_marks_failed_without_ack(self):
        receiver = self.receiver(
            approve=lambda offer: True,
            control=self.control("retry"),
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = connection(chunk_frame(0, DATA))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual(
            [m[0]["type"] for m in read_all(conn)],
            ["ACCEPT", "FILE_FAILED", "RESUME"],
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Failed,
        )
        self.assertTrue(conn.closed)

    def test_interrupt_keeps_terminal_state(self):
        receiver = self.receiver(
            approve=lambda offer: True,
            control=self.control("retry"),
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = connection(chunk_frame(0, DATA))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )

        receiver._interrupt(TRANSFER_ID, FILE_ID)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )

    def test_checkpoint_failure_sends_no_ack(self):
        receiver = self.receiver(
            approve=lambda offer: True, control=self.control("retry")
        )
        conn = connection(chunk_frame(0, DATA))
        with mock.patch.object(
            self.storage,
            "update_file_checkpoint",
            side_effect=StorageTransactionError("boom"),
        ):
            receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            [m[0]["type"] for m in read_all(conn)],
            ["ACCEPT", "FILE_FAILED", "RESUME"],
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Failed,
        )
        self.assertTrue(conn.closed)

    def test_connection_drop_preserves_part(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA[:5]))
        receiver.on_offer(offer_header(), conn)
        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.file_state, FileState.Interrupted)
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )
        part = self.session_dir() / (FILE_ID + ".part")
        self.assertEqual(part.read_bytes(), DATA[:5])
        self.assertEqual(record.offset_bytes, 5)


class CompleteTests(ReceiverTestBase):
    def test_complete_before_all_bytes(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(complete_frame())
        receiver.on_offer(offer_header(), conn)
        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT"])
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state,
            FileState.Interrupted,
        )
        self.assertFalse((self.session_dir() / "a.txt").exists())

    def test_sha_mismatch_fails_file(self):
        files = [offer_file(digest="0" * 64)]
        receiver = self.receiver(
            approve=lambda offer: True, control=self.control("retry")
        )
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(files), conn)

        messages = [m[0] for m in read_all(conn)]
        self.assertEqual(
            [m["type"] for m in messages], ["ACCEPT", "ACK", "FILE_FAILED", "RESUME"]
        )
        self.assertEqual(messages[2]["reason"], "HASH_MISMATCH")
        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.file_state, FileState.Failed)
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Failed,
        )
        self.assertFalse((self.session_dir() / "a.txt").exists())
        self.assertTrue((self.session_dir() / (FILE_ID + ".part")).exists())

    def test_finalize_oserror_keeps_old_file(self):
        session_dir = self.base_dir / "forced-session"
        session_dir.mkdir(parents=True)
        destination = session_dir / "a.txt"
        destination.write_bytes(b"old")

        receiver = self.receiver(
            approve=lambda offer: True,
            control=self.control("retry"),
            on_name_conflict=lambda file, dest: "overwrite",
        )
        patcher = mock.patch.object(
            receiver, "_next_session_dir", return_value=session_dir
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        with mock.patch(
            "src.transfer.receiver.os.replace", side_effect=OSError("boom")
        ):
            receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            [m[0]["type"] for m in read_all(conn)],
            ["ACCEPT", "ACK", "FILE_FAILED", "RESUME"],
        )
        self.assertEqual(destination.read_bytes(), b"old")
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Failed,
        )


class ConflictTests(ReceiverTestBase):
    def _seed_destination(self):
        self.forced_dir = self.base_dir / "conflict-session"
        self.forced_dir.mkdir(parents=True)
        destination = self.forced_dir / "a.txt"
        destination.write_bytes(b"old")
        return self.forced_dir, destination

    def _receiver(self, **kwargs):
        receiver = self.receiver(**kwargs)
        patcher = mock.patch.object(
            receiver, "_next_session_dir", return_value=self.forced_dir
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return receiver

    def test_overwrite_keeps_old_until_verified(self):
        session_dir, destination = self._seed_destination()
        receiver = self._receiver(
            approve=lambda offer: True,
            on_name_conflict=lambda file, dest: "overwrite",
        )
        conn = connection(chunk_frame(0, DATA[:5]))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual(destination.read_bytes(), b"old")
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )

    def test_overwrite_replaces_on_success(self):
        session_dir, destination = self._seed_destination()
        receiver = self._receiver(
            approve=lambda offer: True,
            on_name_conflict=lambda file, dest: "overwrite",
        )
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(), conn)
        self.assertEqual(destination.read_bytes(), DATA)
        self.assertFalse((session_dir / (FILE_ID + ".part")).exists())
        self.assertEqual(self.storage.get_transfer_file(FILE_ID).final_name, "a.txt")

    def test_rename_creates_unique_name(self):
        session_dir, destination = self._seed_destination()
        receiver = self._receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(), conn)

        renamed = session_dir / "a (1).txt"
        self.assertEqual(renamed.read_bytes(), DATA)
        self.assertEqual(destination.read_bytes(), b"old")
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).final_name, "a (1).txt"
        )

    def test_skip_rejects_whole_offer(self):
        self._seed_destination()
        receiver = self._receiver(
            approve=lambda offer: True,
            on_name_conflict=lambda file, dest: "skip",
        )
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        self.assert_rejected(conn, "NAME_CONFLICT_SKIP")
        self.assert_no_session()

    def test_folder_conflict_renames_in_destination_directory(self):
        self.forced_dir = self.base_dir / "conflict-session"
        (self.forced_dir / "Root" / "sub").mkdir(parents=True)
        destination = self.forced_dir / "Root" / "sub" / "a.txt"
        destination.write_bytes(b"old")
        receiver = self._receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(
            offer_header([offer_file(relative_path="sub/a.txt")], root_name="Root"),
            conn,
        )

        self.assertEqual(
            (self.forced_dir / "Root" / "sub" / "a (1).txt").read_bytes(), DATA
        )
        self.assertEqual(destination.read_bytes(), b"old")

    def test_plain_duplicate_basenames_still_rename(self):
        self.forced_dir = self.base_dir / "conflict-session"
        self.forced_dir.mkdir(parents=True)
        receiver = self._receiver(approve=lambda offer: True)
        files = [
            offer_file(file_id=FILE_ID, name="a.txt"),
            offer_file(file_id=FILE_ID2, name="a.txt"),
        ]
        conn = connection(
            chunk_frame(0, DATA),
            complete_frame(),
            chunk_frame(0, DATA, file_id=FILE_ID2),
            complete_frame(file_id=FILE_ID2),
        )
        receiver.on_offer(offer_header(files), conn)

        self.assertEqual((self.forced_dir / "a.txt").read_bytes(), DATA)
        self.assertEqual((self.forced_dir / "a (1).txt").read_bytes(), DATA)


class LifecycleTests(ReceiverTestBase):
    def test_receiver_cancel_sends_cancel_instead_of_ack(self):
        control = self.control(cancelled=True)
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(chunk_frame(0, DATA))
        receiver.on_offer(offer_header(), conn)

        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT", "CANCEL"])
        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.file_state, FileState.Cancelled)
        self.assertEqual(record.offset_bytes, 0)
        self.assertIsNone(record.part_path)
        self.assertFalse((self.session_dir() / (FILE_ID + ".part")).exists())
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Cancelled,
        )

    def test_receiver_cancel_preserves_completed_file(self):
        control = self.control()
        files = [
            offer_file(file_id=FILE_ID, name="a.txt"),
            offer_file(file_id=FILE_ID2, name="b.txt"),
        ]

        def factory(path, size, file_id):
            if file_id == FILE_ID2:
                control["cancel_event"].set()
            return PartFileWriter.open(
                path, expected_size=size, storage=self.storage, file_id=file_id
            )

        receiver = self.receiver(
            approve=lambda offer: True, control=control, part_writer=factory
        )
        conn = connection(
            chunk_frame(0, DATA),
            complete_frame(),
            chunk_frame(0, DATA, file_id=FILE_ID2),
        )
        receiver.on_offer(offer_header(files), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )
        self.assertTrue((self.session_dir() / "a.txt").exists())
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID2).file_state, FileState.Cancelled
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Cancelled,
        )

    def test_receiver_cancel_multi_file_marks_pending(self):
        control = self.control()
        files = [
            offer_file(file_id=FILE_ID, name="a.txt"),
            offer_file(file_id=FILE_ID2, name="b.txt"),
        ]

        def factory(path, size, file_id):
            control["cancel_event"].set()
            return PartFileWriter.open(
                path, expected_size=size, storage=self.storage, file_id=file_id
            )

        receiver = self.receiver(
            approve=lambda offer: True, control=control, part_writer=factory
        )
        conn = connection(chunk_frame(0, DATA))
        receiver.on_offer(offer_header(files), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Cancelled
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID2).file_state, FileState.Cancelled
        )

    def test_receiver_skip_advances_queue(self):
        control = self.control("skip")
        files = [
            offer_file(file_id=FILE_ID, name="a.txt", digest="0" * 64),
            offer_file(file_id=FILE_ID2, name="b.txt"),
        ]
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(
            chunk_frame(0, DATA),
            complete_frame(),
            chunk_frame(0, DATA, file_id=FILE_ID2),
            complete_frame(file_id=FILE_ID2),
        )
        receiver.on_offer(offer_header(files), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Skipped
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID2).file_state, FileState.Completed
        )
        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("FILE_FAILED", types)
        self.assertIn("SKIP", types)

    def test_receiver_cancel_while_awaiting_decision_sends_cancel(self):
        control = {
            "cancel_event": threading.Event(),
            "decision": {"event": None, "value": None},
        }
        control["decision"]["event"] = CancelOnWait(control)
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(chunk_frame(0, b"hello worlx"), complete_frame())
        receiver.on_offer(offer_header(), conn)

        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("FILE_FAILED", types)
        self.assertIn("CANCEL", types)
        self.assertNotIn("ACK", types[types.index("FILE_FAILED") :])
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Cancelled
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Cancelled,
        )

    def test_receiver_retry_after_hash_mismatch_starts_at_zero(self):
        control = self.control("retry")
        receiver = self.receiver(approve=lambda offer: True, control=control)
        wrong = b"hello worlx"
        conn = connection(
            chunk_frame(0, wrong),
            complete_frame(),
            resume_accept_frame(0),
            chunk_frame(0, DATA),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )
        self.assertTrue((self.session_dir() / "a.txt").exists())
        resumes = [m[0] for m in read_all(conn) if m[0]["type"] == "RESUME"]
        self.assertEqual(len(resumes), 1)
        self.assertEqual(resumes[0]["receiver_offset"], 0)

    def test_receiver_retry_continues_from_checkpoint(self):
        control = self.control("retry")
        calls = {"n": 0}

        def factory(path, size, file_id):
            calls["n"] += 1
            inner = PartFileWriter.open(
                path, expected_size=size, storage=self.storage, file_id=file_id
            )
            if calls["n"] == 1:
                return FailAfterWriter(inner)
            return inner

        receiver = self.receiver(
            approve=lambda offer: True, control=control, part_writer=factory
        )
        conn = connection(
            chunk_frame(0, DATA[:5]),
            chunk_frame(5, DATA[5:]),
            resume_accept_frame(5),
            chunk_frame(5, DATA[5:]),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )
        resumes = [m[0] for m in read_all(conn) if m[0]["type"] == "RESUME"]
        self.assertEqual(len(resumes), 1)
        self.assertEqual(resumes[0]["receiver_offset"], 5)

    def test_receiver_retry_reject_stays_failed(self):
        control = self.control("retry", "cancel")
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(
            chunk_frame(0, b"hello worlx"),
            complete_frame(),
            resume_reject_frame("SOURCE_CHANGED"),
        )
        with mock.patch.object(receiver, "_cancel_session") as cancel:
            receiver.on_offer(offer_header(), conn)
        cancel.assert_called_once()
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )
        resumes = [m[0] for m in read_all(conn) if m[0]["type"] == "RESUME"]
        self.assertEqual(len(resumes), 1)

    def test_receiver_pause_sends_pause_at_chunk_boundary(self):
        control = self.control("resume", paused=True)
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(
            chunk_frame(0, DATA),
            pause_ack_frame(len(DATA)),
            resume_accept_frame(len(DATA)),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("PAUSE", types)
        self.assertIn("RESUME", types)
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )

    def test_receiver_transitions_paused_when_offset_matches(self):
        control = self.control(paused=True)
        recorder = StateRecordingEvent(
            control["decision"], self.storage, FILE_ID, TRANSFER_ID
        )
        control["decision"]["event"] = recorder
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(
            chunk_frame(0, DATA),
            pause_ack_frame(len(DATA)),
            resume_accept_frame(len(DATA)),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        self.assertEqual(recorder.observed, (FileState.Paused, SessionState.Paused))
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )

    def test_receiver_stays_interrupted_when_offset_differs(self):
        control = self.control(paused=True)
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(chunk_frame(0, DATA), pause_ack_frame(len(DATA) + 1))
        receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Interrupted
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )
        self.assertEqual(
            self.storage.get_latest_checkpoint(FILE_ID).offset_bytes, len(DATA)
        )
        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("PAUSE", types)
        self.assertNotIn("RESUME", types)
        self.assertNotIn("ACK", types)

    def test_receiver_session_completed_with_skipped_file(self):
        control = self.control("skip")
        files = [offer_file(digest="0" * 64)]
        receiver = self.receiver(approve=lambda offer: True, control=control)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(files), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Skipped
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )

    def test_cancel_folder_keeps_completed_file_and_directories(self):
        control = self.control()
        files = [
            offer_file(file_id=FILE_ID, name="a.txt", relative_path="one/a.txt"),
            offer_file(file_id=FILE_ID2, name="b.txt", relative_path="two/b.txt"),
        ]

        def factory(path, size, file_id):
            if file_id == FILE_ID2:
                control["cancel_event"].set()
            return PartFileWriter.open(
                path, expected_size=size, storage=self.storage, file_id=file_id
            )

        receiver = self.receiver(
            approve=lambda offer: True, control=control, part_writer=factory
        )
        conn = connection(
            chunk_frame(0, DATA),
            complete_frame(),
            chunk_frame(0, DATA, file_id=FILE_ID2),
        )
        receiver.on_offer(
            offer_header(files, root_name="Root", directories=["empty"]), conn
        )

        session_dir = self.session_dir()
        self.assertEqual((session_dir / "Root" / "one" / "a.txt").read_bytes(), DATA)
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID2).file_state, FileState.Cancelled
        )
        self.assertTrue((session_dir / "Root" / "empty").is_dir())
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Cancelled,
        )

    def test_connection_drop_in_folder_preserves_part_and_directories(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA[:5]))
        receiver.on_offer(
            offer_header(
                [offer_file(relative_path="sub/a.txt")],
                root_name="Root",
                directories=["empty"],
            ),
            conn,
        )

        session_dir = self.session_dir()
        self.assertEqual((session_dir / (FILE_ID + ".part")).read_bytes(), DATA[:5])
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Interrupted
        )
        self.assertTrue((session_dir / "Root" / "empty").is_dir())
        self.assertFalse((session_dir / "Root" / "sub" / "a.txt").exists())


class ResumeReconnectTests(ReceiverTestBase):
    def test_resume_matches_existing_session(self):
        self.seed_incoming(checkpoint=5, part_bytes=DATA[:5])
        receiver = self.receiver(approve=lambda offer: False)
        conn = connection(
            resume_accept_frame(5),
            chunk_frame(5, DATA[5:]),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        messages = read_all(conn)
        types = [m[0]["type"] for m in messages]
        self.assertIn("ACCEPT", types)
        resume = next(m[0] for m in messages if m[0]["type"] == "RESUME")
        self.assertEqual(resume["receiver_offset"], 5)
        self.assertEqual(len(self.storage.get_files_by_transfer(TRANSFER_ID)), 1)
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )
        self.assertEqual((self.session_dir() / "a.txt").read_bytes(), DATA)

    def test_resume_skips_completed_file(self):
        self.seed_incoming(file_state=FileState.Completed)
        receiver = self.receiver(approve=lambda offer: False)
        conn = connection()
        receiver.on_offer(offer_header(), conn)

        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("ACCEPT", types)
        self.assertNotIn("RESUME", types)
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )

    def test_resume_truncates_part_larger_than_checkpoint(self):
        part_path = self.seed_incoming(checkpoint=5, part_bytes=DATA[:5] + b"garbage")
        receiver = self.receiver(approve=lambda offer: False)
        conn = connection(
            resume_accept_frame(5),
            chunk_frame(5, DATA[5:]),
            complete_frame(),
        )
        receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )
        self.assertEqual((self.session_dir() / "a.txt").read_bytes(), DATA)
        self.assertFalse(part_path.exists())

    def test_resume_rejects_part_smaller_than_checkpoint(self):
        part_path = self.seed_incoming(checkpoint=10, part_bytes=DATA[:5])
        receiver = self.receiver(approve=lambda offer: False)
        conn = connection(resume_accept_frame(10))
        receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )
        types = [m[0]["type"] for m in read_all(conn)]
        self.assertIn("FILE_FAILED", types)
        self.assertEqual(part_path.read_bytes(), DATA[:5])

    def test_resume_folder_recreates_directories_and_continues(self):
        self.seed_incoming(checkpoint=5, part_bytes=DATA[:5], original_name="sub/a.txt")
        receiver = self.receiver(approve=lambda offer: False)
        conn = connection(
            resume_accept_frame(5),
            chunk_frame(5, DATA[5:]),
            complete_frame(),
        )
        receiver.on_offer(
            offer_header(
                [offer_file(relative_path="sub/a.txt")],
                root_name="Root",
                directories=["empty", "nested/empty"],
            ),
            conn,
        )

        session_dir = self.session_dir()
        self.assertTrue((session_dir / "Root" / "empty").is_dir())
        self.assertTrue((session_dir / "Root" / "nested" / "empty").is_dir())
        self.assertEqual((session_dir / "Root" / "sub" / "a.txt").read_bytes(), DATA)
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )

    def test_resume_rejects_relative_path_mismatch(self):
        self.seed_incoming(original_name="a.txt")
        receiver = self.receiver(approve=lambda offer: False)
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([offer_file(relative_path="sub/a.txt")], root_name="Root"),
            conn,
        )

        self.assert_rejected(conn, "SESSION_MISMATCH")

    def test_resume_rejects_symlinked_root(self):
        self.seed_incoming(original_name="a.txt")
        session_dir = self.session_dir()
        outside = self.dir / "outside"
        outside.mkdir()
        try:
            os.symlink(outside, session_dir / "Root", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink not available")
        receiver = self.receiver(approve=lambda offer: False)
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([offer_file(relative_path="a.txt")], root_name="Root"),
            conn,
        )

        self.assert_rejected(conn, "RECEIVER_ERROR")

    def test_resume_rejects_file_component(self):
        self.seed_incoming(original_name="a.txt")
        (self.session_dir() / "Root").write_bytes(b"not a directory")
        receiver = self.receiver(approve=lambda offer: False)
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([offer_file(relative_path="a.txt")], root_name="Root"),
            conn,
        )

        self.assert_rejected(conn, "RECEIVER_ERROR")


class IntegrationTests(ReceiverTestBase):
    def test_listener_socketpair_end_to_end(self):
        # The client drives from a thread and _handle runs here: Storage's SQLite
        # connection is thread-bound, so the receiver must run on the test thread.
        data = b"integration payload"
        files = [offer_file(size=len(data), digest=sha(data))]
        receiver = self.receiver(approve=lambda offer: True)
        listener = TcpListener(on_offer=receiver.on_offer, is_busy=receiver.is_busy)
        server, client = socket.socketpair()
        client.settimeout(5)
        observed = {}

        def drive():
            send_message(client, offer_header(files))
            header, _ = recv_message(client)
            observed["accept"] = header["type"]
            observed["busy"] = receiver.is_busy()

            first, second = data[:5], data[5:]
            send_message(client, *chunk_frame(0, first))
            ack, _ = recv_message(client)
            observed["ack0"] = ack["offset"]

            send_message(client, *chunk_frame(len(first), second))
            ack, _ = recv_message(client)
            observed["ack1"] = ack["offset"]

            send_message(client, *complete_frame())
            done, _ = recv_message(client)
            observed["complete"] = done["type"]

        thread = threading.Thread(target=drive)
        thread.start()
        try:
            listener._handle(server)
        finally:
            thread.join(timeout=5)
            client.close()

        self.assertFalse(thread.is_alive())
        self.assertEqual(observed["accept"], "ACCEPT")
        self.assertTrue(observed["busy"])
        self.assertEqual(observed["ack0"], 0)
        self.assertEqual(observed["ack1"], 5)
        self.assertEqual(observed["complete"], "COMPLETE_ACK")
        self.assertFalse(receiver.is_busy())
        self.assertEqual((self.session_dir() / "a.txt").read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
