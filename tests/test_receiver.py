import hashlib
import socket
import tempfile
import threading
import unittest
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


def sha(data=DATA):
    return hashlib.sha256(data).hexdigest()


def offer_file(file_id=FILE_ID, name="a.txt", size=None, digest=None):
    return {
        "file_id": file_id,
        "name": name,
        "size": len(DATA) if size is None else size,
        "sha256": sha() if digest is None else digest,
    }


def offer_header(files=None, transfer_id=TRANSFER_ID, sender=PEER_ID, receiver=SELF_ID):
    return {
        "type": "OFFER",
        "protocol_version": 1,
        "transfer_id": transfer_id,
        "sender_device_id": sender,
        "receiver_device_id": receiver,
        "files": [offer_file()] if files is None else files,
    }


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

    def assert_no_session(self, transfer_id=TRANSFER_ID):
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(transfer_id)

    def assert_rejected(self, conn, reason):
        messages = read_all(conn)
        self.assertEqual(len(messages), 1)
        header = messages[0][0]
        self.assertEqual(header["type"], "REJECT")
        self.assertEqual(header["reason"], reason)
        self.assertTrue(conn.closed)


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
        self.assertEqual(detail.transfer.session_dir, str(self.base_dir / TRANSFER_ID))

        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.original_name, "a.txt")
        self.assertEqual(record.size_bytes, len(DATA))
        self.assertEqual(record.file_index, 0)
        self.assertEqual(
            record.part_path,
            str(self.base_dir / TRANSFER_ID / (FILE_ID + ".part")),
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

    def test_wrong_receiver_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header(receiver=OTHER_ID), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()
        self.assertFalse((self.base_dir / TRANSFER_ID).exists())

    def test_sender_equals_local_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(offer_header(sender=SELF_ID), conn)
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_non_hex_hash_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([offer_file(digest="z" * 64)]), conn
        )
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_unsafe_names_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        for name in ["../x", "a/b", "a\\b", "", ".", "..", "a\x00b"]:
            with self.subTest(name=name):
                conn = FakeConnection()
                receiver.on_offer(
                    offer_header([offer_file(name=name)]), conn
                )
                self.assert_rejected(conn, "INVALID_OFFER")
                self.assert_no_session()

    def test_duplicate_file_id_rejected(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = FakeConnection()
        receiver.on_offer(
            offer_header([offer_file(), offer_file()]), conn
        )
        self.assert_rejected(conn, "INVALID_OFFER")
        self.assert_no_session()

    def test_approval_rejected(self):
        receiver = self.receiver()
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        self.assert_rejected(conn, "REJECTED")
        self.assert_no_session()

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
            self.storage, "create_transfer_session", side_effect=StorageError("boom")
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

        self.assert_rejected(conn, "RECEIVER_ERROR")
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Completed,
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Completed
        )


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

        destination = self.base_dir / TRANSFER_ID / "a.txt"
        self.assertEqual(destination.read_bytes(), data)
        self.assertFalse(
            (self.base_dir / TRANSFER_ID / (FILE_ID + ".part")).exists()
        )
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
        self.assertTrue((self.base_dir / TRANSFER_ID / "a.txt").exists())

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
        self.assertEqual(
            (self.base_dir / TRANSFER_ID / "a.txt").read_bytes(), DATA
        )

    def test_write_failure_marks_failed_without_ack(self):
        receiver = self.receiver(
            approve=lambda offer: True,
            part_writer=lambda path, size, file_id: FailingWriter(),
        )
        conn = connection(chunk_frame(0, DATA))
        receiver.on_offer(offer_header(), conn)
        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT"])
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state, FileState.Failed
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Failed,
        )
        self.assertTrue(conn.closed)

    def test_checkpoint_failure_sends_no_ack(self):
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA))
        with mock.patch.object(
            self.storage,
            "update_file_checkpoint",
            side_effect=StorageTransactionError("boom"),
        ):
            receiver.on_offer(offer_header(), conn)

        self.assertEqual([m[0]["type"] for m in read_all(conn)], ["ACCEPT"])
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
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).file_state,
            FileState.Interrupted,
        )
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Interrupted,
        )
        part = self.base_dir / TRANSFER_ID / (FILE_ID + ".part")
        self.assertEqual(part.read_bytes(), DATA[:5])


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
        self.assertFalse((self.base_dir / TRANSFER_ID / "a.txt").exists())

    def test_sha_mismatch_fails_file(self):
        files = [offer_file(digest="0" * 64)]
        receiver = self.receiver(approve=lambda offer: True)
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(files), conn)

        self.assertEqual(
            [m[0]["type"] for m in read_all(conn)], ["ACCEPT", "ACK"]
        )
        record = self.storage.get_transfer_file(FILE_ID)
        self.assertEqual(record.file_state, FileState.Failed)
        self.assertEqual(record.last_error_code, "HASH_MISMATCH")
        self.assertEqual(
            self.storage.get_transfer_session(TRANSFER_ID).transfer.session_state,
            SessionState.Failed,
        )
        self.assertFalse((self.base_dir / TRANSFER_ID / "a.txt").exists())
        self.assertTrue(
            (self.base_dir / TRANSFER_ID / (FILE_ID + ".part")).exists()
        )

    def test_finalize_oserror_keeps_old_file(self):
        session_dir = self.base_dir / TRANSFER_ID
        session_dir.mkdir(parents=True)
        destination = session_dir / "a.txt"
        destination.write_bytes(b"old")

        receiver = self.receiver(
            approve=lambda offer: True,
            on_name_conflict=lambda file, dest: "overwrite",
        )
        conn = connection(chunk_frame(0, DATA), complete_frame())
        with mock.patch(
            "src.transfer.receiver.os.replace", side_effect=OSError("boom")
        ):
            receiver.on_offer(offer_header(), conn)

        self.assertEqual(
            [m[0]["type"] for m in read_all(conn)], ["ACCEPT", "ACK"]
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
        session_dir = self.base_dir / TRANSFER_ID
        session_dir.mkdir(parents=True)
        destination = session_dir / "a.txt"
        destination.write_bytes(b"old")
        return session_dir, destination

    def test_overwrite_keeps_old_until_verified(self):
        session_dir, destination = self._seed_destination()
        receiver = self.receiver(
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
        receiver = self.receiver(
            approve=lambda offer: True,
            on_name_conflict=lambda file, dest: "overwrite",
        )
        conn = connection(chunk_frame(0, DATA), complete_frame())
        receiver.on_offer(offer_header(), conn)
        self.assertEqual(destination.read_bytes(), DATA)
        self.assertFalse(
            (session_dir / (FILE_ID + ".part")).exists()
        )
        self.assertEqual(
            self.storage.get_transfer_file(FILE_ID).final_name, "a.txt"
        )

    def test_rename_creates_unique_name(self):
        session_dir, destination = self._seed_destination()
        receiver = self.receiver(approve=lambda offer: True)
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
        receiver = self.receiver(
            approve=lambda offer: True,
            on_name_conflict=lambda file, dest: "skip",
        )
        conn = FakeConnection()
        receiver.on_offer(offer_header(), conn)
        self.assert_rejected(conn, "NAME_CONFLICT_SKIP")
        self.assert_no_session()


class IntegrationTests(ReceiverTestBase):
    def test_listener_socketpair_end_to_end(self):
        # The client drives from a thread and _handle runs here: Storage's SQLite
        # connection is thread-bound, so the receiver must run on the test thread.
        data = b"integration payload"
        files = [offer_file(size=len(data), digest=sha(data))]
        receiver = self.receiver(approve=lambda offer: True)
        listener = TcpListener(
            on_offer=receiver.on_offer, is_busy=receiver.is_busy
        )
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
        self.assertEqual(
            (self.base_dir / TRANSFER_ID / "a.txt").read_bytes(), data
        )


if __name__ == "__main__":
    unittest.main()
