import select
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from src.file_integrity import CHUNK_SIZE, FileIntegrityError
from src.network.listener import TcpListener
from src.network.protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
    recv_message,
    send_message,
)
from src.storage import StorageNotFoundError, open_storage
from src.transfer.receiver import Receiver
from src.transfer.sender import (
    OfferRejected,
    Sender,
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


class ScriptedPeer(threading.Thread):
    def __init__(self, conn, on_offer=None, on_chunk=None, on_complete=None):
        super().__init__(daemon=True)
        self._conn = conn
        self._on_offer = on_offer or accept_offer
        self._on_chunk = on_chunk or ack_chunk
        self._on_complete = on_complete or ack_complete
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
                    keep = False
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

    def run_send(self, paths, make_peer=None, receiver_device_id=PEER_ID, **kwargs):
        sender_end, peer_end = socket.socketpair()
        peer = (make_peer or ScriptedPeer)(peer_end)
        peer.start()

        def connect(address, timeout):
            return sender_end

        kwargs.setdefault("connect", connect)
        try:
            result = self.sender(**kwargs).send(
                "127.0.0.1", 1, paths, receiver_device_id=receiver_device_id
            )
        finally:
            sender_end.close()
            peer.join(timeout=5)
        self.assertFalse(peer.is_alive())
        return result, peer

    def file_record(self, transfer_id, index=0):
        return self.storage.get_files_by_transfer(transfer_id)[index]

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

    def test_wrong_offer_response_type_is_violation(self):
        path = self.write_file("wrong.bin", b"hello")

        def pause_offer(header, conn, log):
            send_message(
                conn,
                {
                    "type": "PAUSE",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            return False

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path],
                make_peer=lambda conn: ScriptedPeer(conn, on_offer=pause_offer),
            )
        self.assertEqual(
            self.session_state(self.last_transfer_id()), SessionState.Failed
        )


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

    def test_wrong_response_type_interrupts(self):
        path = self.write_file("type.bin", b"hello")

        def pause(header, payload, conn, log):
            send_message(
                conn,
                {
                    "type": "PAUSE",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": header["transfer_id"],
                },
            )
            return True

        with self.assertRaises(SenderProtocolViolation):
            self.run_send(
                [path], make_peer=lambda conn: ScriptedPeer(conn, on_chunk=pause)
            )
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
        self.assertEqual(record.file_state, FileState.Failed)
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
        destination = recv_dir / result.transfer_id / "integ.bin"
        self.assertEqual(destination.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
