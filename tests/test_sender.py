import hashlib
import select
import socket
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from src.file_integrity import (
    CHUNK_SIZE,
    ChunkReadError,
    FileIntegrityError,
    SourceNotFoundError,
)
from src.network.listener import TcpListener
from src.network.protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
    recv_message,
    send_message,
)
from src.storage import (
    StorageNotFoundError,
    TransferFileRecord,
    TransferRecord,
    open_storage,
)
from src.transfer.folder_scan import scan_folder
from src.transfer.part_file import PartFileWriter
from src.transfer.receiver import Receiver
from src.transfer.sender import (
    OfferRejected,
    OfferTooLargeError,
    Sender,
    SenderCancelled,
    SenderProtocolViolation,
    prepare_files,
)
from src.transfer.state import FileState, SessionState

SELF_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PEER_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def accept_offer(header, conn, log):
    send_message(
        conn,
        {
            "type": "ACCEPT",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": header["transfer_id"],
        },
    )
    return True


def ack_chunk(header, payload, conn, log):
    send_message(
        conn,
        {
            "type": "ACK",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": header["transfer_id"],
            "file_id": header["file_id"],
            "offset": header["offset"],
        },
    )
    return True


def ack_complete(header, conn, log):
    send_message(
        conn,
        {
            "type": "COMPLETE_ACK",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": header["transfer_id"],
            "file_id": header["file_id"],
        },
    )
    return True


def send_file_failed(conn, transfer_id, file_id, reason="HASH_MISMATCH"):
    send_message(
        conn,
        {
            "type": "FILE_FAILED",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": transfer_id,
            "file_id": file_id,
            "reason": reason,
        },
    )


def send_skip(conn, transfer_id, file_id):
    send_message(
        conn,
        {
            "type": "SKIP",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": transfer_id,
            "file_id": file_id,
        },
    )


def send_cancel(conn, transfer_id):
    send_message(
        conn,
        {
            "type": "CANCEL",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": transfer_id,
        },
    )


def send_resume(conn, transfer_id, file_id, receiver_offset, expected_sha256):
    send_message(
        conn,
        {
            "type": "RESUME",
            "protocol_version": PROTOCOL_VERSION,
            "sender_device_id": SELF_ID,
            "receiver_device_id": PEER_ID,
            "transfer_id": transfer_id,
            "file_id": file_id,
            "receiver_offset": receiver_offset,
            "expected_sha256": expected_sha256,
        },
    )


class ScriptedPeer(threading.Thread):
    def __init__(
        self, conn, on_offer=None, on_chunk=None, on_complete=None, on_other=None
    ):
        super().__init__(daemon=True)
        self._conn = conn
        self._on_offer = on_offer or accept_offer
        self._on_chunk = on_chunk or ack_chunk
        self._on_complete = on_complete or ack_complete
        self._on_other = on_other
        self.log = []
        self.error = None

    def run(self):
        try:
            while True:
                header, payload = recv_message(self._conn)
                self.log.append((header, payload))
                if header["type"] == "OFFER":
                    keep = self._on_offer(header, self._conn, self.log)
                elif header["type"] == "CHUNK":
                    keep = self._on_chunk(header, payload, self._conn, self.log)
                elif header["type"] == "COMPLETE":
                    keep = self._on_complete(header, self._conn, self.log)
                else:
                    keep = (
                        self._on_other(header, self._conn, self.log)
                        if self._on_other
                        else False
                    )
                if not keep:
                    return
        except (ProtocolError, OSError) as exc:
            self.error = exc
        finally:
            try:
                self._conn.close()
            except OSError:
                pass


class SenderTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.storage = open_storage(self.dir / "db.sqlite")
        self.addCleanup(self.storage.close)
        self.storage.initialize_device_id(SELF_ID)
        self.src = self.dir / "src"
        self.src.mkdir()

    def write_file(self, name, data):
        path = self.src / name
        path.write_bytes(data)
        return path

    def sender(self, **kwargs):
        kwargs.setdefault("device_id", SELF_ID)
        return Sender(self.storage, **kwargs)

    def run_send(
        self,
        paths,
        make_peer=None,
        receiver_device_id=PEER_ID,
        send_kwargs=None,
        **kwargs,
    ):
        sender_end, peer_end = socket.socketpair()
        peer = (make_peer or ScriptedPeer)(peer_end)
        peer.start()

        def connect(address, timeout):
            return sender_end

        kwargs.setdefault("connect", connect)
        try:
            result = self.sender(**kwargs).send(
                "127.0.0.1",
                1,
                paths,
                receiver_device_id=receiver_device_id,
                **(send_kwargs or {}),
            )
        finally:
            sender_end.close()
            peer.join(timeout=5)
        self.assertFalse(peer.is_alive())
        return result, peer

    def file_record(self, transfer_id, index=0):
        return self.storage.get_files_by_transfer(transfer_id)[index]

    def force_checkpoint(self, file_id, offset):
        probe = open_storage(self.dir / "db.sqlite")
        try:
            probe.update_file_checkpoint(
                file_id, new_offset_bytes=offset, updated_at_ns=time.time_ns()
            )
        finally:
            probe.close()

    def session_state(self, transfer_id):
        return self.storage.get_transfer_session(transfer_id).transfer.session_state

    def last_transfer_id(self):
        row = self.storage._query_one(
            "SELECT transfer_id FROM transfers ORDER BY created_at_ns DESC, rowid DESC"
        )
        return row["transfer_id"]

    def assert_interrupted(self, transfer_id):
        self.assertEqual(
            self.file_record(transfer_id).file_state, FileState.Interrupted
        )
        self.assertEqual(self.session_state(transfer_id), SessionState.Interrupted)

    def seed_session(
        self,
        paths,
        *,
        session_state=SessionState.Interrupted,
        file_states=None,
        offsets=None,
        part_paths=None,
    ):
        now = time.time_ns()
        transfer_id = str(uuid.uuid4())
        file_ids = [str(uuid.uuid4()) for _ in paths]
        self.storage.create_transfer_session(
            TransferRecord(
                transfer_id=transfer_id,
                local_device_id=SELF_ID,
                peer_device_id=PEER_ID,
                peer_device_name=PEER_ID,
                direction="outgoing",
                session_state=SessionState.Transferring,
                created_at_ns=now,
                updated_at_ns=now,
            )
        )
        records = []
        for index, path in enumerate(paths):
            data = path.read_bytes()
            records.append(
                TransferFileRecord(
                    file_id=file_ids[index],
                    transfer_id=transfer_id,
                    file_index=index,
                    original_name=path.name,
                    final_name=None,
                    size_bytes=len(data),
                    sha256_expected=hashlib.sha256(data).hexdigest(),
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=path.stat().st_mtime_ns,
                    source_path=str(path),
                    destination_path=None,
                    part_path=part_paths[index] if part_paths else None,
                    created_at_ns=now,
                    updated_at_ns=now,
                )
            )
        self.storage.add_transfer_files(transfer_id, records)
        file_states = file_states or [FileState.Interrupted] * len(paths)
        offsets = offsets or [0] * len(paths)
        for index, file_id in enumerate(file_ids):
            if offsets[index]:
                self.storage.update_file_checkpoint(
                    file_id, new_offset_bytes=offsets[index], updated_at_ns=now
                )
            self.storage.update_file_state(
                file_id, FileState.Transferring, updated_at_ns=now
            )
            if file_states[index] == FileState.Completed:
                self.storage.update_file_checkpoint(
                    file_id,
                    new_offset_bytes=records[index].size_bytes,
                    updated_at_ns=now,
                )
                self.storage.update_file_state(
                    file_id, FileState.Verifying, updated_at_ns=now
                )
                self.storage.update_file_state(
                    file_id,
                    FileState.Completed,
                    updated_at_ns=now,
                    completed_at_ns=now,
                )
            elif file_states[index] != FileState.Transferring:
                self.storage.update_file_state(
                    file_id, file_states[index], updated_at_ns=now
                )
        if session_state != SessionState.Transferring:
            self.storage.update_session_state(
                transfer_id, session_state, updated_at_ns=now
            )
        return transfer_id, file_ids

    def run_resume(self, transfer_id, make_peer):
        sender_end, peer_end = socket.socketpair()
        peer = make_peer(peer_end)
        peer.start()
        try:
            result = self.sender(connect=lambda address, timeout: sender_end).send(
                "127.0.0.1",
                1,
                [],
                receiver_device_id=PEER_ID,
                resume=self.storage.get_transfer_session(transfer_id),
            )
        finally:
            sender_end.close()
            peer.join(timeout=5)
        self.assertFalse(peer.is_alive())
        return result, peer


class PrepareFilesTests(unittest.TestCase):
    def test_prepare_files_cancel_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.bin"
            path.write_bytes(b"data")
            event = threading.Event()
            event.set()
            with self.assertRaises(SenderCancelled) as ctx:
                prepare_files([path], cancel_event=event, transfer_id="t1")
            self.assertEqual(ctx.exception.transfer_id, "t1")


class OfferTests(SenderTestBase):
    def test_offer_metadata_on_wire(self):
        path = self.write_file("meta.bin", b"metadata")
        expected = prepare_files([path])
        result, peer = self.run_send([path])

        offer = peer.log[0][0]
        self.assertEqual(offer["type"], "OFFER")
        self.assertEqual(offer["transfer_id"], result.transfer_id)
        self.assertEqual(offer["sender_device_id"], SELF_ID)
        self.assertEqual(offer["receiver_device_id"], PEER_ID)
        self.assertEqual(
            [(f["name"], f["size"]) for f in offer["files"]],
            [("meta.bin", 8)],
        )
        self.assertEqual(offer["files"][0]["sha256"], expected[0].sha256)

    def test_accept_completes_session(self):
        path = self.write_file("accept.bin", b"hello")
        result, peer = self.run_send([path])

        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)
        self.assertEqual(
            self.storage.get_transfer_session(result.transfer_id).transfer.direction,
            "outgoing",
        )

    def test_reject_raises_and_marks_session_rejected(self):
        path = self.write_file("reject.bin", b"hello")

        def reject_offer(header, conn, log):
            send_message(
                conn,
                {
                    "type": "REJECT",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                    "reason": "REJECTED",
                },
            )
            return False

        with self.assertRaises(OfferRejected) as caught:
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_offer=reject_offer),
            )
        self.assertEqual(caught.exception.reason, "REJECTED")
        self.assertEqual(
            self.session_state(caught.exception.transfer_id), SessionState.Rejected
        )

    def test_receiver_device_name_is_persisted(self):
        path = self.write_file("named.bin", b"hello")
        result, _ = self.run_send(
            [path], send_kwargs={"receiver_device_name": "Peer Laptop"}
        )
        self.assertEqual(
            self.storage.get_transfer_session(
                result.transfer_id
            ).transfer.peer_device_name,
            "Peer Laptop",
        )

    def test_receiver_device_name_falls_back_to_id(self):
        path = self.write_file("fallback.bin", b"hello")
        result, _ = self.run_send([path])
        self.assertEqual(
            self.storage.get_transfer_session(
                result.transfer_id
            ).transfer.peer_device_name,
            PEER_ID,
        )

    def test_on_session_started_receives_transfer_id(self):
        path = self.write_file("started.bin", b"hello")
        seen = []
        result, _ = self.run_send(
            [path], send_kwargs={"on_session_started": seen.append}
        )
        self.assertEqual(seen, [result.transfer_id])

    def test_wrong_offer_response_type_is_violation(self):
        path = self.write_file("wrong.bin", b"hello")

        def ack_offer(header, conn, log):
            send_message(
                conn,
                {
                    "type": "ACK",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                    "file_id": header["files"][0]["file_id"],
                    "offset": 0,
                },
            )
            return False

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_offer=ack_offer),
            )
        self.assertEqual(
            self.session_state(self.last_transfer_id()),
            SessionState.Failed,
        )

    def test_offer_timeout_marks_interrupted(self):
        path = self.write_file("offer-timeout.bin", b"hello")

        def stay_silent(header, conn, log):
            return True

        with mock.patch("src.transfer.sender.OFFER_TIMEOUT", 0.05):
            with self.assertRaises(socket.timeout):
                self.run_send(
                    [path],
                    make_peer=lambda conn: ScriptedPeer(conn, on_offer=stay_silent),
                )
        self.assert_interrupted(self.last_transfer_id())
        self.assertEqual(list(self.dir.rglob("*.part")), [])

    def test_connect_timeout_marks_session_failed(self):
        path = self.write_file("connect-timeout.bin", b"hello")

        def refuse(address, timeout):
            raise socket.timeout("timed out")

        with self.assertRaises(socket.timeout):
            self.sender(connect=refuse).send(
                "127.0.0.1", 1, [path], receiver_device_id=PEER_ID
            )
        transfer_id = self.last_transfer_id()
        self.assertEqual(self.session_state(transfer_id), SessionState.Failed)
        self.assertEqual(self.file_record(transfer_id).file_state, FileState.Pending)


class ChunkTests(SenderTestBase):
    def test_small_file(self):
        path = self.write_file("small.bin", b"hello world")
        result, peer = self.run_send([path])

        self.assertEqual(len(result.completed_file_ids), 1)
        record = self.file_record(result.transfer_id)
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(record.offset_bytes, 11)
        self.assertEqual(
            [h["type"] for h, _ in peer.log], ["OFFER", "CHUNK", "COMPLETE"]
        )

    def test_ack_timeout_marks_interrupted(self):
        path = self.write_file("ack-timeout.bin", b"hello")

        def slow_ack(header, payload, conn, log):
            # As if fsync plus checkpoint commit on the receiver outlasted ACK_TIMEOUT.
            time.sleep(0.2)
            return ack_chunk(header, payload, conn, log)

        with mock.patch("src.transfer.sender.ACK_TIMEOUT", 0.05):
            with self.assertRaises(socket.timeout):
                self.run_send(
                    [path],
                    make_peer=lambda conn: ScriptedPeer(conn, on_chunk=slow_ack),
                )
        self.assert_interrupted(self.last_transfer_id())

    def test_file_larger_than_one_chunk(self):
        data = b"x" * (CHUNK_SIZE + 5)
        path = self.write_file("big.bin", data)
        result, peer = self.run_send([path])

        chunks = [(h, p) for h, p in peer.log if h["type"] == "CHUNK"]
        self.assertEqual([h["offset"] for h, _ in chunks], [0, CHUNK_SIZE])
        self.assertEqual(len(chunks[0][1]), CHUNK_SIZE)
        self.assertEqual(len(chunks[1][1]), 5)
        self.assertEqual(self.file_record(result.transfer_id).offset_bytes, len(data))

    def test_last_chunk_smaller(self):
        data = b"y" * (2 * CHUNK_SIZE + 3)
        path = self.write_file("tail.bin", data)
        result, peer = self.run_send([path])

        chunks = [p for h, p in peer.log if h["type"] == "CHUNK"]
        self.assertEqual([len(p) for p in chunks], [CHUNK_SIZE, CHUNK_SIZE, 3])
        self.assertEqual(
            self.file_record(result.transfer_id).file_state, FileState.Completed
        )

    def test_multiple_files_sequential(self):
        first = self.write_file("one.bin", b"a" * (CHUNK_SIZE + 1))
        second = self.write_file("two.bin", b"b")
        result, peer = self.run_send([first, second])

        self.assertEqual(
            [h["type"] for h, _ in peer.log],
            ["OFFER", "CHUNK", "CHUNK", "COMPLETE", "CHUNK", "COMPLETE"],
        )
        records = self.storage.get_files_by_transfer(result.transfer_id)
        self.assertEqual([r.original_name for r in records], ["one.bin", "two.bin"])
        self.assertTrue(all(r.file_state == FileState.Completed for r in records))
        self.assertEqual(len(result.completed_file_ids), 2)

    def test_stop_and_wait_no_second_chunk_before_ack(self):
        data = b"z" * (CHUNK_SIZE + 1)
        path = self.write_file("wait.bin", data)
        observed = {}

        def check_chunk(header, payload, conn, log):
            if "readable_before_ack" not in observed:
                ready, _, _ = select.select([conn], [], [], 0.15)
                observed["readable_before_ack"] = bool(ready)
            return ack_chunk(header, payload, conn, log)

        self.run_send(
            [path],
            make_peer=lambda conn: ScriptedPeer(conn, on_chunk=check_chunk),
        )
        self.assertFalse(observed["readable_before_ack"])

    def test_ack_with_wrong_offset_interrupts(self):
        path = self.write_file("offset.bin", b"hello")

        def bad_ack(header, payload, conn, log):
            send_message(
                conn,
                {
                    "type": "ACK",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                    "file_id": header["file_id"],
                    "offset": header["offset"] + 1,
                },
            )
            return True

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path], make_peer=lambda conn: ScriptedPeer(conn, on_chunk=bad_ack)
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_ack_with_wrong_transfer_id_interrupts(self):
        path = self.write_file("tid.bin", b"hello")
        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(
                    conn, on_chunk=bad_ack_field("transfer_id")
                ),
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_ack_with_wrong_file_id_interrupts(self):
        path = self.write_file("fid.bin", b"hello")
        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(
                    conn, on_chunk=bad_ack_field("file_id")
                ),
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_skip_while_waiting_ack_interrupts(self):
        path = self.write_file("type.bin", b"hello")

        def skip(header, payload, conn, log):
            send_message(
                conn,
                {
                    "type": "SKIP",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                    "file_id": header["file_id"],
                },
            )
            return True

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path], make_peer=lambda conn: ScriptedPeer(conn, on_chunk=skip)
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_read_chunk_failure_interrupts(self):
        path = self.write_file("readfail.bin", b"x" * (CHUNK_SIZE + 1))
        with mock.patch(
            "src.transfer.sender.read_chunk",
            side_effect=ChunkReadError("simulated read failure"),
        ):
            with self.assertRaises(ChunkReadError):
                self.run_send([path])
        self.assert_interrupted(self.last_transfer_id())

    def test_source_changed_after_fingerprint_fails(self):
        path = self.write_file("change.bin", b"original")
        stale = prepare_files([path])
        path.write_bytes(b"changed-content")

        with mock.patch("src.transfer.sender.prepare_files", return_value=stale):
            with self.assertRaises(FileIntegrityError):
                self.run_send([path])

        transfer_id = self.last_transfer_id()
        record = self.storage.get_transfer_file(stale[0].file_id)
        self.assertEqual(record.file_state, FileState.Pending)
        self.assertEqual(self.session_state(transfer_id), SessionState.Failed)

    def test_connection_closed_during_send_interrupts(self):
        path = self.write_file("drop.bin", b"hello")

        def close_after_accept(header, conn, log):
            accept_offer(header, conn, log)
            return False

        with self.assertRaises((ProtocolError, OSError)):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_offer=close_after_accept),
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_mark_interrupted_keeps_terminal_state(self):
        path = self.write_file("done.bin", b"payload")
        result, _peer = self.run_send([path])

        self.sender()._mark_interrupted(
            result.transfer_id, result.completed_file_ids[0]
        )

        record = self.storage.get_transfer_file(result.completed_file_ids[0])
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)


def bad_ack_field(field):
    def respond(header, payload, conn, log):
        reply = {
            "type": "ACK",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": header["transfer_id"],
            "file_id": header["file_id"],
            "offset": header["offset"],
        }
        reply[field] = PEER_ID
        send_message(conn, reply)
        return True

    return respond


class CompleteTests(SenderTestBase):
    def test_complete_sent_only_after_all_acks(self):
        data = b"c" * (CHUNK_SIZE + 2)
        path = self.write_file("order.bin", data)
        result, peer = self.run_send([path])

        types = [h["type"] for h, _ in peer.log]
        self.assertEqual(types, ["OFFER", "CHUNK", "CHUNK", "COMPLETE"])

    def test_valid_complete_ack_marks_file_completed(self):
        path = self.write_file("done.bin", b"payload")
        result, peer = self.run_send([path])

        record = self.file_record(result.transfer_id)
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertIsNotNone(record.completed_at_ns)
        self.assertEqual(record.offset_bytes, record.size_bytes)
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)
        transfer = self.storage.get_transfer_session(result.transfer_id).transfer
        self.assertIsNotNone(transfer.completed_at_ns)

    def test_invalid_complete_ack_interrupts(self):
        path = self.write_file("badack.bin", b"payload")

        def wrong_complete(header, conn, log):
            send_message(
                conn,
                {
                    "type": "COMPLETE_ACK",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                    "file_id": PEER_ID,
                },
            )
            return True

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_complete=wrong_complete),
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_missing_complete_ack_interrupts(self):
        path = self.write_file("nocomplete.bin", b"payload")

        def close_on_complete(header, conn, log):
            return False

        with self.assertRaises((ProtocolError, OSError)):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(
                    conn, on_complete=close_on_complete
                ),
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_zero_byte_file(self):
        path = self.write_file("empty.bin", b"")
        result, peer = self.run_send([path])

        self.assertEqual([h["type"] for h, _ in peer.log], ["OFFER", "COMPLETE"])
        record = self.file_record(result.transfer_id)
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(record.offset_bytes, 0)
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)


class LifecycleTests(SenderTestBase):
    def test_sender_handles_cancel_while_waiting_ack(self):
        path = self.write_file("cancel.bin", b"hello")

        def cancel_chunk(header, payload, conn, log):
            send_cancel(conn, header["transfer_id"])
            return False

        with self.assertRaises(SenderCancelled) as caught:
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_chunk=cancel_chunk),
            )
        transfer_id = caught.exception.transfer_id
        self.assertEqual(self.session_state(transfer_id), SessionState.Cancelled)
        self.assertEqual(self.file_record(transfer_id).file_state, FileState.Cancelled)

    def test_sender_skip_continues_to_next_file(self):
        first = self.write_file("first.bin", b"one")
        second = self.write_file("second.bin", b"two")
        completes = []

        def on_complete(header, conn, log):
            completes.append(header["file_id"])
            if len(completes) == 1:
                send_file_failed(conn, header["transfer_id"], header["file_id"])
                send_skip(conn, header["transfer_id"], header["file_id"])
                return True
            return ack_complete(header, conn, log)

        result, _peer = self.run_send(
            [first, second],
            make_peer=lambda conn: ScriptedPeer(conn, on_complete=on_complete),
        )
        records = self.storage.get_files_by_transfer(result.transfer_id)
        self.assertEqual(records[0].file_state, FileState.Skipped)
        self.assertEqual(records[1].file_state, FileState.Completed)
        self.assertEqual(result.completed_file_ids, (records[1].file_id,))
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)

    def test_sender_file_failed_waits_for_decision(self):
        path = self.write_file("decision.bin", b"hello")
        observed = {}

        def on_complete(header, conn, log):
            send_file_failed(conn, header["transfer_id"], header["file_id"])
            probe = open_storage(self.dir / "db.sqlite")
            try:
                deadline = time.time() + 5
                record = None
                session = None
                while time.time() < deadline:
                    record = probe.get_transfer_file(header["file_id"])
                    session = probe.get_transfer_session(header["transfer_id"]).transfer
                    if (
                        record.file_state == FileState.Failed
                        and session.session_state == SessionState.Failed
                    ):
                        break
                    time.sleep(0.01)
                observed["file_state"] = record.file_state
                observed["session_state"] = session.session_state
            finally:
                probe.close()
            send_skip(conn, header["transfer_id"], header["file_id"])
            return True

        result, _peer = self.run_send(
            [path],
            make_peer=lambda conn: ScriptedPeer(conn, on_complete=on_complete),
        )
        self.assertEqual(observed["file_state"], FileState.Failed)
        self.assertEqual(observed["session_state"], SessionState.Failed)
        self.assertEqual(
            self.file_record(result.transfer_id).file_state, FileState.Skipped
        )
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)

    def test_sender_retry_resume_sends_from_offset(self):
        data = b"a" * (CHUNK_SIZE + 5)
        path = self.write_file("resume.bin", data)
        expected = prepare_files([path])[0]
        receiver_offset = CHUNK_SIZE
        completes = []
        accepted = {}

        def on_complete(header, conn, log):
            completes.append(header["file_id"])
            if len(completes) == 1:
                send_file_failed(conn, header["transfer_id"], header["file_id"])
                send_resume(
                    conn,
                    header["transfer_id"],
                    header["file_id"],
                    receiver_offset,
                    expected.sha256,
                )
                return True
            return ack_complete(header, conn, log)

        def on_other(header, conn, log):
            if header["type"] == "RESUME_ACCEPT":
                accepted["offset"] = header["offset"]
                return True
            return False

        result, peer = self.run_send(
            [path],
            make_peer=lambda conn: ScriptedPeer(
                conn, on_complete=on_complete, on_other=on_other
            ),
        )
        self.assertEqual(accepted["offset"], receiver_offset)
        offsets = [h["offset"] for h, _ in peer.log if h["type"] == "CHUNK"]
        self.assertEqual(offsets, [0, CHUNK_SIZE, CHUNK_SIZE])
        record = self.file_record(result.transfer_id)
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(record.offset_bytes, len(data))
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)

    def test_sender_retry_changed_source_rejects(self):
        data = b"b" * (CHUNK_SIZE + 5)
        path = self.write_file("changed.bin", data)
        expected = prepare_files([path])[0]
        rejected = {}

        def on_complete(header, conn, log):
            send_file_failed(conn, header["transfer_id"], header["file_id"])
            path.write_bytes(b"c" * (CHUNK_SIZE + 7))
            send_resume(
                conn,
                header["transfer_id"],
                header["file_id"],
                CHUNK_SIZE,
                expected.sha256,
            )
            return True

        def on_other(header, conn, log):
            if header["type"] == "RESUME_REJECT":
                rejected["reason"] = header["reason"]
            return False

        with self.assertRaises(ProtocolError):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(
                    conn, on_complete=on_complete, on_other=on_other
                ),
            )
        transfer_id = self.last_transfer_id()
        self.assertEqual(rejected["reason"], "SOURCE_CHANGED")
        self.assertEqual(self.file_record(transfer_id).file_state, FileState.Failed)
        self.assertEqual(self.session_state(transfer_id), SessionState.Failed)

    def test_sender_retry_missing_source_rejects(self):
        data = b"d" * (CHUNK_SIZE + 1)
        path = self.write_file("missing.bin", data)
        expected = prepare_files([path])[0]
        rejected = {}

        def on_complete(header, conn, log):
            send_file_failed(conn, header["transfer_id"], header["file_id"])
            path.unlink()
            send_resume(
                conn,
                header["transfer_id"],
                header["file_id"],
                CHUNK_SIZE,
                expected.sha256,
            )
            return True

        def on_other(header, conn, log):
            if header["type"] == "RESUME_REJECT":
                rejected["reason"] = header["reason"]
            return False

        with self.assertRaises(ProtocolError):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(
                    conn, on_complete=on_complete, on_other=on_other
                ),
            )
        transfer_id = self.last_transfer_id()
        self.assertEqual(rejected["reason"], "SOURCE_MISSING")
        self.assertEqual(self.file_record(transfer_id).file_state, FileState.Failed)
        self.assertEqual(self.session_state(transfer_id), SessionState.Failed)

    def test_sender_sends_pause_ack_with_last_acked_offset(self):
        data = b"p" * (CHUNK_SIZE + 3)
        path = self.write_file("pause.bin", data)
        expected = prepare_files([path])[0]
        observed = {}
        chunks = []

        def on_chunk(header, payload, conn, log):
            chunks.append(header["offset"])
            if len(chunks) == 1:
                send_message(
                    conn,
                    {
                        "type": "PAUSE",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": header["transfer_id"],
                    },
                )
                return True
            return ack_chunk(header, payload, conn, log)

        def on_other(header, conn, log):
            if header["type"] == "PAUSE_ACK":
                observed["pause_offset"] = header["offset"]
                send_resume(
                    conn,
                    header["transfer_id"],
                    header["file_id"],
                    header["offset"],
                    expected.sha256,
                )
                return True
            if header["type"] == "RESUME_ACCEPT":
                observed["resume_offset"] = header["offset"]
                return True
            return False

        result, _peer = self.run_send(
            [path],
            make_peer=lambda conn: ScriptedPeer(
                conn, on_chunk=on_chunk, on_other=on_other
            ),
        )
        self.assertEqual(observed["pause_offset"], CHUNK_SIZE)
        self.assertEqual(observed["resume_offset"], CHUNK_SIZE)
        self.assertEqual(chunks, [0, CHUNK_SIZE])
        record = self.file_record(result.transfer_id)
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(self.session_state(result.transfer_id), SessionState.Completed)

    def test_sender_pause_resume_rejected_interrupts(self):
        data = b"q" * (CHUNK_SIZE + 3)
        path = self.write_file("pause-reject.bin", data)
        expected = prepare_files([path])[0]

        def on_chunk(header, payload, conn, log):
            send_message(
                conn,
                {
                    "type": "PAUSE",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            return True

        def on_other(header, conn, log):
            if header["type"] == "PAUSE_ACK":
                path.write_bytes(b"changed")
                send_resume(
                    conn,
                    header["transfer_id"],
                    header["file_id"],
                    header["offset"],
                    expected.sha256,
                )
                return True
            return header["type"] == "RESUME_REJECT"

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(
                    conn, on_chunk=on_chunk, on_other=on_other
                ),
            )
        self.assert_interrupted(self.last_transfer_id())

    def test_sender_cancel_marks_session_cancelled(self):
        path = self.write_file("cancel-decision.bin", b"hello")

        def on_complete(header, conn, log):
            send_file_failed(conn, header["transfer_id"], header["file_id"])
            send_cancel(conn, header["transfer_id"])
            return False

        with self.assertRaises(SenderCancelled) as caught:
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_complete=on_complete),
            )
        transfer_id = caught.exception.transfer_id
        self.assertEqual(self.session_state(transfer_id), SessionState.Cancelled)
        self.assertEqual(self.file_record(transfer_id).file_state, FileState.Cancelled)

    def test_sender_skip_clears_partial_metadata(self):
        path = self.write_file("skip-meta.bin", b"hello")

        def on_complete(header, conn, log):
            send_file_failed(conn, header["transfer_id"], header["file_id"])
            self.force_checkpoint(header["file_id"], 3)
            send_skip(conn, header["transfer_id"], header["file_id"])
            return True

        result, _peer = self.run_send(
            [path],
            make_peer=lambda conn: ScriptedPeer(conn, on_complete=on_complete),
        )
        record = self.file_record(result.transfer_id)
        self.assertEqual(record.file_state, FileState.Skipped)
        self.assertEqual(record.offset_bytes, 0)
        self.assertIsNone(record.part_path)

    def test_sender_cancel_clears_partial_metadata(self):
        path = self.write_file("cancel-meta.bin", b"hello")

        def on_complete(header, conn, log):
            send_file_failed(conn, header["transfer_id"], header["file_id"])
            self.force_checkpoint(header["file_id"], 3)
            send_cancel(conn, header["transfer_id"])
            return False

        with self.assertRaises(SenderCancelled) as caught:
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_complete=on_complete),
            )
        record = self.file_record(caught.exception.transfer_id)
        self.assertEqual(record.file_state, FileState.Cancelled)
        self.assertEqual(record.offset_bytes, 0)


class ResumeTests(SenderTestBase):
    def test_sender_reuses_transfer_and_file_id_on_resume(self):
        data = b"r" * (CHUNK_SIZE + 7)
        path = self.write_file("resume-id.bin", data)
        transfer_id, file_ids = self.seed_session([path], offsets=[CHUNK_SIZE])
        expected_sha = hashlib.sha256(data).hexdigest()
        seen = {}

        def on_offer(header, conn, log):
            seen["transfer_id"] = header["transfer_id"]
            seen["file_id"] = header["files"][0]["file_id"]
            send_message(
                conn,
                {
                    "type": "ACCEPT",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            send_resume(
                conn,
                header["transfer_id"],
                header["files"][0]["file_id"],
                CHUNK_SIZE,
                expected_sha,
            )
            return True

        result, peer = self.run_resume(
            transfer_id,
            lambda conn: ScriptedPeer(
                conn,
                on_offer=on_offer,
                on_other=lambda header, conn, log: header["type"] == "RESUME_ACCEPT",
            ),
        )
        self.assertEqual(seen["transfer_id"], transfer_id)
        self.assertEqual(seen["file_id"], file_ids[0])
        self.assertEqual(result.transfer_id, transfer_id)
        offsets = [h["offset"] for h, _ in peer.log if h["type"] == "CHUNK"]
        self.assertEqual(offsets[0], CHUNK_SIZE)
        record = self.storage.get_transfer_file(file_ids[0])
        self.assertEqual(record.file_state, FileState.Completed)
        self.assertEqual(self.session_state(transfer_id), SessionState.Completed)

    def test_sender_resume_skips_completed_file(self):
        done = self.write_file("done.bin", b"done-data")
        todo = self.write_file("todo.bin", b"todo-data")
        transfer_id, file_ids = self.seed_session(
            [done, todo],
            file_states=[FileState.Completed, FileState.Interrupted],
        )
        offered = {}

        def on_offer(header, conn, log):
            offered["files"] = [f["file_id"] for f in header["files"]]
            send_message(
                conn,
                {
                    "type": "ACCEPT",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            send_resume(
                conn,
                header["transfer_id"],
                header["files"][0]["file_id"],
                0,
                hashlib.sha256(b"todo-data").hexdigest(),
            )
            return True

        self.run_resume(
            transfer_id,
            lambda conn: ScriptedPeer(
                conn,
                on_offer=on_offer,
                on_other=lambda header, conn, log: header["type"] == "RESUME_ACCEPT",
            ),
        )
        self.assertEqual(offered["files"], [file_ids[1]])
        self.assertEqual(
            self.storage.get_transfer_file(file_ids[0]).file_state,
            FileState.Completed,
        )
        self.assertEqual(
            self.storage.get_transfer_file(file_ids[1]).file_state,
            FileState.Completed,
        )

    def test_resume_timeout_marks_interrupted(self):
        path = self.write_file("resume-timeout.bin", b"hello")
        part = self.dir / "resume-timeout.part"
        part.write_bytes(b"he")
        transfer_id, file_ids = self.seed_session(
            [path],
            session_state=SessionState.Paused,
            file_states=[FileState.Transferring],
            offsets=[2],
            part_paths=[str(part)],
        )

        def accept_then_silent(header, conn, log):
            send_message(
                conn,
                {
                    "type": "ACCEPT",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            return True

        with mock.patch("src.transfer.sender.RESUME_TIMEOUT", 0.05):
            with self.assertRaises(socket.timeout):
                self.run_resume(
                    transfer_id,
                    lambda conn: ScriptedPeer(conn, on_offer=accept_then_silent),
                )
        self.assert_interrupted(transfer_id)
        record = self.storage.get_transfer_file(file_ids[0])
        self.assertEqual(record.offset_bytes, 2)
        self.assertEqual(record.part_path, str(part))
        self.assertEqual(part.read_bytes(), b"he")

    def test_sender_resume_rejects_session_mismatch(self):
        data = b"s" * (CHUNK_SIZE + 1)
        path = self.write_file("mismatch.bin", data)
        transfer_id, file_ids = self.seed_session([path])
        rejected = {}

        def on_offer(header, conn, log):
            send_message(
                conn,
                {
                    "type": "ACCEPT",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            send_resume(
                conn,
                header["transfer_id"],
                str(uuid.uuid4()),
                0,
                hashlib.sha256(data).hexdigest(),
            )
            return True

        def on_other(header, conn, log):
            if header["type"] == "RESUME_REJECT":
                rejected["reason"] = header["reason"]
            return False

        self.run_resume(
            transfer_id,
            lambda conn: ScriptedPeer(conn, on_offer=on_offer, on_other=on_other),
        )
        self.assertEqual(rejected["reason"], "SESSION_MISMATCH")
        self.assertEqual(
            self.storage.get_transfer_file(file_ids[0]).file_state,
            FileState.Interrupted,
        )
        self.assertEqual(self.session_state(transfer_id), SessionState.Interrupted)


class FolderSendTests(SenderTestBase):
    def make_folder(self):
        folder = self.dir / "project"
        folder.mkdir()
        return folder

    def transfer_count(self):
        return self.storage._query_one("SELECT COUNT(*) AS n FROM transfers")["n"]

    def test_folder_offer_contains_metadata(self):
        folder = self.make_folder()
        (folder / "README.md").write_bytes(b"readme")
        (folder / "assets").mkdir()
        (folder / "assets" / "logo.png").write_bytes(b"logo")
        (folder / "empty").mkdir()
        scan = scan_folder(folder)

        _result, peer = self.run_send([], send_kwargs={"folder": scan})
        offer = peer.log[0][0]

        self.assertEqual(offer["root_name"], "project")
        self.assertEqual(offer["directories"], ["empty"])
        self.assertEqual(
            [entry["relative_path"] for entry in offer["files"]],
            ["README.md", "assets/logo.png"],
        )
        self.assertEqual(
            [entry["name"] for entry in offer["files"]], ["README.md", "logo.png"]
        )

    def test_empty_folder_offer_has_root_and_directories(self):
        folder = self.make_folder()
        (folder / "empty").mkdir()
        scan = scan_folder(folder)

        _result, peer = self.run_send([], send_kwargs={"folder": scan})
        offer = peer.log[0][0]

        self.assertEqual(offer["root_name"], "project")
        self.assertEqual(offer["directories"], ["empty"])
        self.assertEqual(offer["files"], [])

    def test_plain_offer_has_no_folder_keys(self):
        first = self.write_file("one.txt", b"one")
        second = self.write_file("two.txt", b"two")

        _result, peer = self.run_send([first, second])
        offer = peer.log[0][0]

        self.assertNotIn("root_name", offer)
        self.assertNotIn("directories", offer)
        self.assertTrue(all("relative_path" not in f for f in offer["files"]))

    def test_offer_too_large_fails_before_session(self):
        folder = self.make_folder()
        (folder / "empty").mkdir()
        for index in range(250):
            (folder / "file-{:03d}.txt".format(index)).write_bytes(b"")
        scan = scan_folder(folder)
        before = self.transfer_count()

        def refuse(address, timeout):
            raise AssertionError("connect must not run")

        with self.assertRaises(OfferTooLargeError) as caught:
            self.sender(connect=refuse).send(
                "127.0.0.1", 1, [], receiver_device_id=PEER_ID, folder=scan
            )
        error = caught.exception
        self.assertEqual(error.limit_bytes, 32 * 1024)
        self.assertGreater(error.actual_bytes, error.limit_bytes)
        self.assertEqual(error.file_count, 250)
        self.assertEqual(error.directory_count, 1)
        self.assertEqual(self.transfer_count(), before)

    def test_folder_send_order_matches_offer_and_skips_directories(self):
        folder = self.make_folder()
        (folder / "b").mkdir()
        (folder / "a.txt").write_bytes(b"a")
        (folder / "b" / "c.txt").write_bytes(b"c")
        scan = scan_folder(folder)

        result, peer = self.run_send([], send_kwargs={"folder": scan})
        offer = peer.log[0][0]
        offered_ids = [entry["file_id"] for entry in offer["files"]]
        self.assertEqual(len(set(offered_ids)), len(offered_ids))
        chunk_ids = [
            header["file_id"] for header, _ in peer.log if header["type"] == "CHUNK"
        ]
        self.assertEqual(chunk_ids, offered_ids)
        self.assertEqual(
            [
                record.file_id
                for record in self.storage.get_files_by_transfer(result.transfer_id)
            ],
            offered_ids,
        )

    def test_folder_one_file_failure_keeps_other_records(self):
        folder = self.make_folder()
        (folder / "first.txt").write_bytes(b"1")
        (folder / "second.txt").write_bytes(b"2")
        scan = scan_folder(folder)
        completes = []

        def on_complete(header, conn, log):
            completes.append(header["file_id"])
            if len(completes) == 1:
                send_file_failed(conn, header["transfer_id"], header["file_id"])
                send_skip(conn, header["transfer_id"], header["file_id"])
                return True
            return ack_complete(header, conn, log)

        result, _peer = self.run_send(
            [],
            send_kwargs={"folder": scan},
            make_peer=lambda conn: ScriptedPeer(conn, on_complete=on_complete),
        )
        records = self.storage.get_files_by_transfer(result.transfer_id)
        self.assertEqual(records[0].file_state, FileState.Skipped)
        self.assertEqual(records[1].file_state, FileState.Completed)

    def test_folder_file_deleted_after_scan_fails_before_session(self):
        folder = self.make_folder()
        path = folder / "gone.txt"
        path.write_bytes(b"x")
        scan = scan_folder(folder)
        path.unlink()
        before = self.transfer_count()

        with self.assertRaises(SourceNotFoundError):
            self.sender().send(
                "127.0.0.1", 1, [], receiver_device_id=PEER_ID, folder=scan
            )
        self.assertEqual(self.transfer_count(), before)

    def test_folder_file_changed_after_scan_fails_session(self):
        folder = self.make_folder()
        path = folder / "change.txt"
        path.write_bytes(b"original")
        scan = scan_folder(folder)
        stale = prepare_files([entry.path for entry in scan.files])
        path.write_bytes(b"changed content")

        with mock.patch("src.transfer.sender.prepare_files", return_value=stale):
            with self.assertRaises(FileIntegrityError):
                self.run_send([], send_kwargs={"folder": scan})
        self.assertEqual(
            self.session_state(self.last_transfer_id()), SessionState.Failed
        )


class IntegrationTests(SenderTestBase):
    def test_sender_to_real_receiver_over_tcp(self):
        recv_db = self.dir / "recv.sqlite"
        recv_dir = self.dir / "recv"

        def on_offer(header, conn):
            storage = open_storage(recv_db)
            try:
                storage.initialize_device_id(PEER_ID)
                Receiver(
                    storage,
                    device_id=PEER_ID,
                    base_dir=recv_dir,
                    approve=lambda offer: True,
                ).on_offer(header, conn)
            finally:
                storage.close()

        listener = TcpListener(port=0, host="127.0.0.1", on_offer=on_offer)
        listener.start()
        self.addCleanup(listener.stop)
        port = listener._sock.getsockname()[1]

        data = b"integration payload" * 1000
        path = self.write_file("integ.bin", data)
        result = self.sender().send(
            "127.0.0.1", port, [path], receiver_device_id=PEER_ID
        )

        detail = None
        deadline = time.time() + 10
        while time.time() < deadline:
            probe = open_storage(recv_db)
            try:
                detail = probe.get_transfer_session(result.transfer_id)
            except StorageNotFoundError:
                detail = None
            finally:
                probe.close()
            if (
                detail is not None
                and detail.transfer.session_state == SessionState.Completed
            ):
                break
            time.sleep(0.02)

        self.assertIsNotNone(detail)
        self.assertEqual(detail.transfer.session_state, SessionState.Completed)
        self.assertEqual(detail.files[0].file_state, FileState.Completed)
        destination = Path(detail.transfer.session_dir) / "integ.bin"
        self.assertEqual(destination.read_bytes(), data)

    def test_ack_timeout_both_peers_end_interrupted(self):
        recv_db = self.dir / "recv-ack.sqlite"
        recv_dir = self.dir / "recv-ack"
        finished = threading.Event()

        class SlowWriter:
            def __init__(self, inner):
                self._inner = inner

            @property
            def offset(self):
                return self._inner.offset

            def write_chunk(self, offset, payload):
                record = self._inner.write_chunk(offset, payload)
                # Outlast the sender's ACK timeout while the checkpoint is durable.
                time.sleep(0.3)
                return record

            def close(self):
                self._inner.close()

        def on_offer(header, conn):
            storage = open_storage(recv_db)
            try:
                storage.initialize_device_id(PEER_ID)

                def slow_part_writer(path, size_bytes, file_id):
                    return SlowWriter(
                        PartFileWriter.open(
                            path,
                            expected_size=size_bytes,
                            storage=storage,
                            file_id=file_id,
                        )
                    )

                Receiver(
                    storage,
                    device_id=PEER_ID,
                    base_dir=recv_dir,
                    approve=lambda offer: True,
                    part_writer=slow_part_writer,
                ).on_offer(header, conn)
            finally:
                storage.close()
                finished.set()

        listener = TcpListener(port=0, host="127.0.0.1", on_offer=on_offer)
        listener.start()
        self.addCleanup(listener.stop)
        port = listener._sock.getsockname()[1]

        data = b"ack timeout payload"
        path = self.write_file("ack-both.bin", data)
        with mock.patch("src.transfer.sender.ACK_TIMEOUT", 0.05):
            with self.assertRaises(socket.timeout):
                self.sender().send(
                    "127.0.0.1", port, [path], receiver_device_id=PEER_ID
                )

        transfer_id = self.last_transfer_id()
        self.assertTrue(finished.wait(10))
        self.assertEqual(self.session_state(transfer_id), SessionState.Interrupted)

        probe = open_storage(recv_db)
        try:
            detail = probe.get_transfer_session(transfer_id)
        finally:
            probe.close()
        self.assertEqual(detail.transfer.session_state, SessionState.Interrupted)
        self.assertEqual(detail.files[0].file_state, FileState.Interrupted)
        self.assertEqual(detail.files[0].offset_bytes, len(data))
        part = Path(detail.transfer.session_dir) / (detail.files[0].file_id + ".part")
        self.assertEqual(part.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
