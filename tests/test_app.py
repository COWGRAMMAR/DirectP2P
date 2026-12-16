import hashlib
import os
import socket
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.app import (
    Application,
    ApplicationError,
    BusyError,
    NotRunningError,
    PeerUnavailableError,
)
from src.network.listener import PortUnavailable
from src.network.protocol import PROTOCOL_VERSION, recv_message, send_message
from src.storage import Storage, StorageError, open_storage
from src.storage.models import TransferFileRecord, TransferRecord
from src.transfer import sender
from src.transfer.state import FileState, SessionState


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def make_offer(transfer_id, sender_id, receiver_id, files):
    return {
        "type": "OFFER",
        "protocol_version": PROTOCOL_VERSION,
        "transfer_id": transfer_id,
        "sender_device_id": sender_id,
        "receiver_device_id": receiver_id,
        "files": files,
    }


def file_entry(name, data):
    return {
        "file_id": str(uuid.uuid4()),
        "name": name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


class FakeDiscovery:
    def __init__(self):
        self.peers = {}
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False


class FakeConnection:
    def __init__(self):
        self.sent = []
        self.closed = 0

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = 1


class ApplicationTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.db_path = root / "history.db"
        self.receive_dir = root / "received"
        self.discovery = FakeDiscovery()
        self.port = free_port()
        self.app = Application(
            self.db_path,
            receive_dir=self.receive_dir,
            tcp_port=self.port,
            discovery=self.discovery,
        )
        self.addCleanup(self._safe_shutdown)

    def _safe_shutdown(self):
        try:
            self.app.shutdown()
        except Exception:
            pass

    def _device_id(self):
        storage = open_storage(self.db_path)
        try:
            return storage.get_device_id()
        finally:
            storage.close()

    def _session_dir(self, transfer_id):
        storage = open_storage(self.db_path)
        try:
            return Path(storage.get_transfer_session(transfer_id).transfer.session_dir)
        finally:
            storage.close()

    def _received_entries(self):
        if not self.receive_dir.exists():
            return []
        return list(self.receive_dir.iterdir())

    def test_set_receive_dir_creates_and_returns_absolute(self):
        target = Path(self._tmp.name) / "chosen"
        resolved = self.app.set_receive_dir(str(target))
        self.assertEqual(Path(resolved), target)
        self.assertTrue(target.is_dir())
        self.assertEqual(self.app.get_receive_dir(), str(target))

    def test_set_receive_dir_rejects_empty(self):
        with self.assertRaises(ApplicationError):
            self.app.set_receive_dir("")

    def test_get_receive_dir_uses_env_override(self):
        app = Application(self.db_path)
        with mock.patch.dict(os.environ, {"DIRECTP2P_RECEIVE_DIR": "D:/chosen"}):
            self.assertEqual(app.get_receive_dir(), "D:/chosen")

    def _events(self):
        events = []
        self.app.subscribe_events(events.append)
        return events

    def _add_peer(self, device_id, port, online=True, name="peer"):
        self.discovery.peers[device_id] = {
            "device_name": name,
            "ip": "127.0.0.1",
            "tcp_port": port,
            "online": online,
            "last_seen": 0,
        }

    def _seed_transfer(
        self,
        *,
        session_state,
        direction="outgoing",
        local_device_id=None,
        peer_device_id=None,
        file_count=1,
        part_path=None,
    ):
        storage = open_storage(self.db_path)
        try:
            local = local_device_id or storage.initialize_device_id()
            peer = peer_device_id or str(uuid.uuid4())
            transfer_id = str(uuid.uuid4())
            storage.create_transfer_session(
                TransferRecord(
                    transfer_id=transfer_id,
                    local_device_id=local,
                    peer_device_id=peer,
                    peer_device_name="peer",
                    direction=direction,
                    session_state=session_state,
                    created_at_ns=1,
                    updated_at_ns=1,
                )
            )
            records = [
                TransferFileRecord(
                    file_id=str(uuid.uuid4()),
                    transfer_id=transfer_id,
                    file_index=index,
                    original_name="file-{}.bin".format(index),
                    final_name=None,
                    size_bytes=100,
                    sha256_expected="a" * 64,
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=None,
                    source_path="/src/file-{}.bin".format(index),
                    destination_path=None,
                    part_path=part_path,
                    created_at_ns=1,
                    updated_at_ns=1,
                )
                for index in range(file_count)
            ]
            stored = storage.add_transfer_files(transfer_id, records)
        finally:
            storage.close()
        return transfer_id, local, peer, stored

    def _client_send_offer(self, port, offer, results, timeout=5):
        conn = None
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=timeout)
            conn.settimeout(timeout)
            send_message(conn, offer)
            header, _ = recv_message(conn)
            results["response"] = header
        except Exception as exc:
            results["error"] = repr(exc)
        finally:
            if conn is not None:
                conn.close()

    def _client_transfer(self, port, offer, payloads, results):
        conn = None
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
            conn.settimeout(5)
            send_message(conn, offer)
            accept, _ = recv_message(conn)
            results["accept"] = accept
            if accept.get("type") != "ACCEPT":
                return
            for entry in offer["files"]:
                data = payloads[entry["file_id"]]
                send_message(
                    conn,
                    {
                        "type": "CHUNK",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": offer["transfer_id"],
                        "file_id": entry["file_id"],
                        "offset": 0,
                        "payload_size": len(data),
                    },
                    data,
                )
                ack, _ = recv_message(conn)
                results.setdefault("acks", []).append(ack)
                send_message(
                    conn,
                    {
                        "type": "COMPLETE",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": offer["transfer_id"],
                        "file_id": entry["file_id"],
                    },
                )
                done, _ = recv_message(conn)
                results.setdefault("done", []).append(done)
        except Exception as exc:
            results["error"] = repr(exc)
        finally:
            if conn is not None:
                conn.close()

    def _client_pausable_transfer(self, port, offer, payloads, results, go):
        conn = None
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
            conn.settimeout(10)
            send_message(conn, offer)
            accept, _ = recv_message(conn)
            results["accept"] = accept
            if accept.get("type") != "ACCEPT":
                return
            if not go.wait(5):
                results["error"] = "go timeout"
                return
            for entry in offer["files"]:
                data = payloads[entry["file_id"]]
                send_message(
                    conn,
                    {
                        "type": "CHUNK",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": offer["transfer_id"],
                        "file_id": entry["file_id"],
                        "offset": 0,
                        "payload_size": len(data),
                    },
                    data,
                )
                header, _ = recv_message(conn)
                results.setdefault("responses", []).append(header.get("type"))
                if header.get("type") == "PAUSE":
                    send_message(
                        conn,
                        {
                            "type": "PAUSE_ACK",
                            "protocol_version": PROTOCOL_VERSION,
                            "transfer_id": offer["transfer_id"],
                            "file_id": entry["file_id"],
                            "offset": len(data),
                        },
                    )
                    resume, _ = recv_message(conn)
                    results["resume"] = resume
                    if resume.get("type") != "RESUME":
                        return
                    send_message(
                        conn,
                        {
                            "type": "RESUME_ACCEPT",
                            "protocol_version": PROTOCOL_VERSION,
                            "transfer_id": offer["transfer_id"],
                            "file_id": entry["file_id"],
                            "offset": len(data),
                        },
                    )
                send_message(
                    conn,
                    {
                        "type": "COMPLETE",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": offer["transfer_id"],
                        "file_id": entry["file_id"],
                    },
                )
                done, _ = recv_message(conn)
                results.setdefault("done", []).append(done)
        except Exception as exc:
            results["error"] = repr(exc)
        finally:
            if conn is not None:
                conn.close()

    def _client_drop_after_accept(self, port, offer, results):
        conn = None
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
            conn.settimeout(5)
            send_message(conn, offer)
            accept, _ = recv_message(conn)
            results["accept"] = accept
        except Exception as exc:
            results["error"] = repr(exc)
        finally:
            if conn is not None:
                conn.close()

    def _blocking_peer(self, *, ack_files=0):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, server.getsockname()[1])
        release = threading.Event()
        results = {}

        def serve():
            conn, _ = server.accept()
            conn.settimeout(5)
            try:
                header, _ = recv_message(conn)
                transfer_id = header["transfer_id"]
                results["transfer_id"] = transfer_id
                send_message(
                    conn,
                    {
                        "type": "ACCEPT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": transfer_id,
                    },
                )
                remaining = ack_files
                while remaining > 0:
                    message, _payload = recv_message(conn)
                    if message["type"] == "CHUNK":
                        send_message(
                            conn,
                            {
                                "type": "ACK",
                                "protocol_version": PROTOCOL_VERSION,
                                "transfer_id": transfer_id,
                                "file_id": message["file_id"],
                                "offset": message["offset"],
                            },
                        )
                    elif message["type"] == "COMPLETE":
                        send_message(
                            conn,
                            {
                                "type": "COMPLETE_ACK",
                                "protocol_version": PROTOCOL_VERSION,
                                "transfer_id": transfer_id,
                                "file_id": message["file_id"],
                            },
                        )
                        remaining -= 1
                release.wait(10)
            finally:
                conn.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        return peer_id, results, release, thread

    # Stage 1

    def test_start_and_shutdown_clean(self):
        self.app.start()
        self.assertFalse(self.app.is_busy())
        self.app.shutdown()
        self.app.shutdown()
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("0.0.0.0", self.port))
        finally:
            probe.close()

    def test_persistent_device_identity(self):
        self.app.start()
        first = self._device_id()
        self.app.shutdown()

        second_app = Application(
            self.db_path,
            receive_dir=self.receive_dir,
            tcp_port=free_port(),
            discovery=FakeDiscovery(),
        )
        try:
            second_app.start()
            second = self._device_id()
        finally:
            second_app.shutdown()
        self.assertEqual(first, second)

    def test_tcp_port_conflict_is_startup_error(self):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.bind(("0.0.0.0", self.port))
        holder.listen()
        try:
            with self.assertRaises(PortUnavailable):
                self.app.start()
            self.assertIsNone(self.app._listener)
            self.assertIsNone(self.app._storage)
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                with self.assertRaises(OSError):
                    probe.bind(("0.0.0.0", self.port))
            finally:
                probe.close()
            self.app.shutdown()
        finally:
            holder.close()

    def test_get_devices_returns_copy(self):
        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, 5000, name="alpha")
        self.app.start()
        devices = self.app.get_devices()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["device_id"], peer_id)
        for key in ("device_name", "ip", "tcp_port", "online"):
            self.assertIn(key, devices[0])

        devices[0]["device_name"] = "mutated"
        devices.append({"device_id": "extra"})
        again = self.app.get_devices()
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0]["device_name"], "alpha")

    def test_peers_changed_event(self):
        self.app.POLL_INTERVAL = 0.05
        events = self._events()
        self.app.start()
        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, 5001, name="beta")
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "peers_changed"
                    and any(d.get("device_id") == peer_id for d in e.data["devices"])
                    for e in events
                )
            )
        )

    # Stage 2

    def test_incoming_accept_completes_transfer(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        data = b"hello world"
        transfer_id = str(uuid.uuid4())
        entry = file_entry("hello.txt", data)
        offer = make_offer(transfer_id, str(uuid.uuid4()), receiver_id, [entry])
        results = {}
        client = threading.Thread(
            target=self._client_transfer,
            args=(self.port, offer, {entry["file_id"]: data}, results),
            daemon=True,
        )
        client.start()
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in events))
        )
        self.assertTrue(self.app.accept_transfer())
        client.join(5)
        self.assertFalse(client.is_alive())
        self.assertEqual(results.get("accept", {}).get("type"), "ACCEPT")
        self.assertEqual(results["acks"][0]["offset"], 0)
        self.assertEqual(results["done"][0]["type"], "COMPLETE_ACK")

        self.assertTrue(
            wait_until(lambda: any(e.kind == "transfer_finished" for e in events))
        )
        destination = self._session_dir(transfer_id) / "hello.txt"
        self.assertEqual(destination.read_bytes(), data)

        storage = open_storage(self.db_path)
        try:
            detail = storage.get_transfer_session(transfer_id)
        finally:
            storage.close()
        self.assertEqual(detail.transfer.session_state, SessionState.Completed)

    def test_incoming_reject(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        transfer_id = str(uuid.uuid4())
        entry = file_entry("nope.txt", b"data")
        offer = make_offer(transfer_id, str(uuid.uuid4()), receiver_id, [entry])
        results = {}
        client = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, offer, results),
            daemon=True,
        )
        client.start()
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in events))
        )
        self.assertTrue(self.app.reject_transfer())
        client.join(5)
        response = results.get("response", {})
        self.assertEqual(response.get("type"), "REJECT")
        self.assertEqual(response.get("reason"), "REJECTED")
        self.assertEqual(self._received_entries(), [])
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_incoming_rejected_recorded(self):
        self.app.start()
        receiver_id = self._device_id()
        sender_id = str(uuid.uuid4())
        self._add_peer(sender_id, self.port, name="Sender Name")
        events = self._events()
        transfer_id = str(uuid.uuid4())
        entry = file_entry("nope.txt", b"data")
        offer = make_offer(transfer_id, sender_id, receiver_id, [entry])
        results = {}
        client = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, offer, results),
            daemon=True,
        )
        client.start()
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in events))
        )
        self.assertTrue(self.app.reject_transfer())
        client.join(5)
        self.assertEqual(results.get("response", {}).get("reason"), "REJECTED")
        self.assertEqual(self._received_entries(), [])

        storage = open_storage(self.db_path)
        try:
            detail = storage.get_transfer_session(transfer_id)
        finally:
            storage.close()
        self.assertEqual(detail.transfer.session_state, SessionState.Rejected)
        self.assertEqual(detail.transfer.peer_device_name, "Sender Name")
        self.assertTrue(all(f.file_state == FileState.Pending for f in detail.files))

    def test_approval_timeout_rejects(self):
        self.app.APPROVAL_TIMEOUT = 0.2
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        transfer_id = str(uuid.uuid4())
        entry = file_entry("late.txt", b"data")
        offer = make_offer(transfer_id, str(uuid.uuid4()), receiver_id, [entry])
        results = {}
        client = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, offer, results),
            daemon=True,
        )
        client.start()
        client.join(5)
        response = results.get("response", {})
        self.assertEqual(response.get("type"), "REJECT")
        self.assertEqual(response.get("reason"), "REJECTED")
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_approval_timeout_below_offer_timeout(self):
        self.assertLess(Application.APPROVAL_TIMEOUT, sender.OFFER_TIMEOUT)

    def test_offer_timeout_after_slow_approval_sends_reject(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        transfer_id = str(uuid.uuid4())
        entry = file_entry("slow.txt", b"data")
        offer = make_offer(transfer_id, str(uuid.uuid4()), receiver_id, [entry])
        results = {}
        with (
            mock.patch.object(Application, "APPROVAL_TIMEOUT", 0.2),
            mock.patch("src.transfer.sender.OFFER_TIMEOUT", 1.0),
        ):
            client = threading.Thread(
                target=self._client_send_offer,
                args=(self.port, offer, results, sender.OFFER_TIMEOUT),
                daemon=True,
            )
            client.start()
            self.assertTrue(
                wait_until(lambda: any(e.kind == "offer_received" for e in events))
            )
            # Approval lands after APPROVAL_TIMEOUT but well before OFFER_TIMEOUT.
            time.sleep(0.35)
            self.app.accept_transfer()
            client.join(5)
        self.assertNotIn("error", results)
        self.assertEqual(results.get("response", {}).get("type"), "REJECT")

    def test_busy_while_offer_pending(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        sender_id = str(uuid.uuid4())
        first_id = str(uuid.uuid4())
        first_offer = make_offer(
            first_id, sender_id, receiver_id, [file_entry("a.txt", b"a")]
        )
        first_results = {}
        first = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, first_offer, first_results),
            daemon=True,
        )
        first.start()
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in events))
        )

        second_id = str(uuid.uuid4())
        second_offer = make_offer(
            second_id, sender_id, receiver_id, [file_entry("b.txt", b"b")]
        )
        second_results = {}
        second = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, second_offer, second_results),
            daemon=True,
        )
        second.start()
        second.join(5)
        self.assertEqual(second_results["response"].get("type"), "REJECT")
        self.assertEqual(second_results["response"].get("reason"), "BUSY")

        self.assertTrue(self.app.reject_transfer())
        first.join(5)
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_pause_transfer_requires_active_incoming(self):
        self.app.start()
        self.assertFalse(self.app.pause_transfer())

    def test_pause_and_resume_incoming_transfer(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        sender_id = str(uuid.uuid4())
        transfer_id = str(uuid.uuid4())
        data = b"pause and resume me"
        entry = file_entry("p.txt", data)
        offer = make_offer(transfer_id, sender_id, receiver_id, [entry])
        go = threading.Event()
        results = {}
        client = threading.Thread(
            target=self._client_pausable_transfer,
            args=(self.port, offer, {entry["file_id"]: data}, results, go),
            daemon=True,
        )
        client.start()
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "offer_received" and e.data["transfer_id"] == transfer_id
                    for e in events
                )
            )
        )
        self.assertTrue(self.app.accept_transfer())
        self.assertTrue(wait_until(lambda: results.get("accept")))
        self.assertEqual(results["accept"].get("type"), "ACCEPT")
        self.assertTrue(self.app.pause_transfer())
        go.set()
        self.assertTrue(
            wait_until(
                lambda: (self.app.get_transfer_status().get("session") or {}).get(
                    "session_state"
                )
                == "Paused"
            )
        )
        self.assertTrue(self.app.resume_transfer(transfer_id))
        client.join(10)
        self.assertNotIn("error", results)
        self.assertEqual(results.get("resume", {}).get("type"), "RESUME")
        destination = self._session_dir(transfer_id) / "p.txt"
        self.assertTrue(
            wait_until(
                lambda: destination.exists() and destination.read_bytes() == data
            )
        )
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_connection_drop_does_not_kill_app(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        sender_id = str(uuid.uuid4())

        drop_id = str(uuid.uuid4())
        drop_offer = make_offer(
            drop_id, sender_id, receiver_id, [file_entry("drop.txt", b"drop")]
        )
        drop_results = {}
        drop = threading.Thread(
            target=self._client_drop_after_accept,
            args=(self.port, drop_offer, drop_results),
            daemon=True,
        )
        drop.start()
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "offer_received" and e.data["transfer_id"] == drop_id
                    for e in events
                )
            )
        )
        self.assertTrue(self.app.accept_transfer())
        drop.join(5)
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

        data = b"second try"
        good_id = str(uuid.uuid4())
        entry = file_entry("good.txt", data)
        good_offer = make_offer(good_id, sender_id, receiver_id, [entry])
        good_results = {}
        good = threading.Thread(
            target=self._client_transfer,
            args=(self.port, good_offer, {entry["file_id"]: data}, good_results),
            daemon=True,
        )
        good.start()
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "offer_received" and e.data["transfer_id"] == good_id
                    for e in events
                )
            )
        )
        self.assertTrue(self.app.accept_transfer())
        good.join(5)
        self.assertEqual(good_results.get("accept", {}).get("type"), "ACCEPT")
        destination = self._session_dir(good_id) / "good.txt"
        self.assertTrue(
            wait_until(
                lambda: destination.exists() and destination.read_bytes() == data
            )
        )
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_decisions_false_when_nothing_pending(self):
        self.app.start()
        self.assertFalse(self.app.accept_transfer())
        self.assertFalse(self.app.reject_transfer())

    def test_on_offer_after_shutdown_closes_without_claim(self):
        self.app.shutdown()
        header = make_offer(
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            [file_entry("x.txt", b"x")],
        )
        conn = FakeConnection()
        self.app._on_offer(header, conn)
        self.assertEqual(conn.closed, 1)
        self.assertFalse(self.app.is_busy())
        self.assertIsNone(self.app._storage)

    # Stage 3

    def test_send_files_unknown_and_offline_peer(self):
        self.app.start()
        path = Path(self._tmp.name) / "payload.txt"
        path.write_bytes(b"data")

        with self.assertRaises(PeerUnavailableError):
            self.app.send_files(str(uuid.uuid4()), [str(path)])

        offline_id = str(uuid.uuid4())
        self._add_peer(offline_id, 5002, online=False)
        with self.assertRaises(PeerUnavailableError):
            self.app.send_files(offline_id, [str(path)])

    def test_send_files_not_running(self):
        path = Path(self._tmp.name) / "payload.txt"
        path.write_bytes(b"data")
        with self.assertRaises(NotRunningError):
            self.app.send_files(str(uuid.uuid4()), [str(path)])

    def test_send_files_busy_during_pending_offer(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, 5003)
        path = Path(self._tmp.name) / "payload.txt"
        path.write_bytes(b"data")

        offer = make_offer(
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            receiver_id,
            [file_entry("a.txt", b"a")],
        )
        results = {}
        client = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, offer, results),
            daemon=True,
        )
        client.start()
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in events))
        )
        with self.assertRaises(BusyError):
            self.app.send_files(peer_id, [str(path)])
        self.assertTrue(self.app.reject_transfer())
        client.join(5)

    def test_send_files_missing_path(self):
        self.app.start()
        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, 5004)
        with self.assertRaises(ApplicationError):
            self.app.send_files(peer_id, [str(Path(self._tmp.name) / "missing.txt")])
        self.assertFalse(self.app.is_busy())
        self.app.reject_transfer()

    def test_outgoing_success(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server_port = server.getsockname()[1]
        self.addCleanup(server.close)

        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, server_port)
        self.app.start()
        events = self._events()
        payload = b"outgoing payload"
        path = Path(self._tmp.name) / "out.txt"
        path.write_bytes(payload)
        results = {}

        def serve():
            conn, _ = server.accept()
            conn.settimeout(5)
            try:
                header, _ = recv_message(conn)
                transfer_id = header["transfer_id"]
                results["transfer_id"] = transfer_id
                send_message(
                    conn,
                    {
                        "type": "ACCEPT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": transfer_id,
                    },
                )
                remaining = len(header["files"])
                while remaining > 0:
                    message, _payload = recv_message(conn)
                    if message["type"] == "CHUNK":
                        send_message(
                            conn,
                            {
                                "type": "ACK",
                                "protocol_version": PROTOCOL_VERSION,
                                "transfer_id": transfer_id,
                                "file_id": message["file_id"],
                                "offset": message["offset"],
                            },
                        )
                    elif message["type"] == "COMPLETE":
                        send_message(
                            conn,
                            {
                                "type": "COMPLETE_ACK",
                                "protocol_version": PROTOCOL_VERSION,
                                "transfer_id": transfer_id,
                                "file_id": message["file_id"],
                            },
                        )
                        remaining -= 1
            finally:
                conn.close()

        server_thread = threading.Thread(target=serve, daemon=True)
        server_thread.start()

        self.app.send_files(peer_id, [str(path)])
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "transfer_finished" and e.data["error"] is None
                    for e in events
                )
            )
        )
        server_thread.join(5)
        transfer_id = results["transfer_id"]

        storage = open_storage(self.db_path)
        try:
            detail = storage.get_transfer_session(transfer_id)
        finally:
            storage.close()
        self.assertEqual(detail.transfer.session_state, SessionState.Completed)

    def test_transfer_id_available_at_start(self):
        peer_id, results, release, thread = self._blocking_peer()
        self.app.start()
        path = Path(self._tmp.name) / "start.bin"
        path.write_bytes(b"payload")
        try:
            self.app.send_files(peer_id, [str(path)])
            self.assertTrue(wait_until(lambda: "transfer_id" in results))
            status = self.app.get_transfer_status()
            self.assertTrue(status["busy"])
            self.assertEqual(status["transfer_id"], results["transfer_id"])
        finally:
            release.set()
            thread.join(5)
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_outgoing_progress_visible_during_send(self):
        peer_id, results, release, thread = self._blocking_peer(ack_files=1)
        self.app.start()
        root = Path(self._tmp.name)
        first = root / "first.bin"
        first.write_bytes(b"aaaa")
        second = root / "second.bin"
        second.write_bytes(b"bbbb")

        def first_offset():
            status = self.app.get_transfer_status()
            session = status.get("session") or {}
            files = session.get("files") or []
            return files[0]["offset_bytes"] if files else 0

        try:
            self.app.send_files(peer_id, [str(first), str(second)])
            self.assertTrue(wait_until(lambda: first_offset() == 4))
            status = self.app.get_transfer_status()
            self.assertTrue(status["busy"])
            self.assertEqual(status["transfer_id"], results["transfer_id"])
            offsets = [f["offset_bytes"] for f in status["session"]["files"]]
            self.assertEqual(offsets, [4, 0])
        finally:
            release.set()
            thread.join(5)
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_new_session_clears_last_error(self):
        peer_id, results, release, thread = self._blocking_peer()
        self.app.start()
        with self.app._lock:
            self.app._last_error = "stale error"
        path = Path(self._tmp.name) / "clear.bin"
        path.write_bytes(b"payload")
        try:
            self.app.send_files(peer_id, [str(path)])
            self.assertIsNone(self.app.get_transfer_status()["last_error"])
        finally:
            release.set()
            thread.join(5)
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_outgoing_sender_failure_keeps_app_alive(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server_port = server.getsockname()[1]
        self.addCleanup(server.close)

        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, server_port)
        self.app.start()
        events = self._events()
        path = Path(self._tmp.name) / "fail.txt"
        path.write_bytes(b"data")

        def serve():
            conn, _ = server.accept()
            conn.settimeout(5)
            try:
                header, _ = recv_message(conn)
                send_message(
                    conn,
                    {
                        "type": "ACCEPT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": header["transfer_id"],
                    },
                )
            finally:
                conn.close()

        server_thread = threading.Thread(target=serve, daemon=True)
        server_thread.start()

        self.app.send_files(peer_id, [str(path)])
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "transfer_finished" and e.data["error"] for e in events
                )
            )
        )
        server_thread.join(5)
        self.assertIsInstance(self.app.get_devices(), list)
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def test_failed_send_clears_stale_transfer_id(self):
        good_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        good_server.bind(("127.0.0.1", 0))
        good_server.listen(1)
        self.addCleanup(good_server.close)
        good_peer = str(uuid.uuid4())
        self._add_peer(good_peer, good_server.getsockname()[1])

        fail_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        fail_server.bind(("127.0.0.1", 0))
        fail_server.listen(1)
        self.addCleanup(fail_server.close)
        fail_peer = str(uuid.uuid4())
        self._add_peer(fail_peer, fail_server.getsockname()[1])

        self.app.start()
        events = self._events()
        path = Path(self._tmp.name) / "stale.txt"
        path.write_bytes(b"payload")
        good_results = {}

        def serve_good():
            conn, _ = good_server.accept()
            conn.settimeout(5)
            try:
                header, _ = recv_message(conn)
                transfer_id = header["transfer_id"]
                good_results["transfer_id"] = transfer_id
                send_message(
                    conn,
                    {
                        "type": "ACCEPT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": transfer_id,
                    },
                )
                remaining = len(header["files"])
                while remaining > 0:
                    message, _payload = recv_message(conn)
                    if message["type"] == "CHUNK":
                        send_message(
                            conn,
                            {
                                "type": "ACK",
                                "protocol_version": PROTOCOL_VERSION,
                                "transfer_id": transfer_id,
                                "file_id": message["file_id"],
                                "offset": message["offset"],
                            },
                        )
                    elif message["type"] == "COMPLETE":
                        send_message(
                            conn,
                            {
                                "type": "COMPLETE_ACK",
                                "protocol_version": PROTOCOL_VERSION,
                                "transfer_id": transfer_id,
                                "file_id": message["file_id"],
                            },
                        )
                        remaining -= 1
            finally:
                conn.close()

        def serve_fail():
            conn, _ = fail_server.accept()
            conn.settimeout(5)
            try:
                header, _ = recv_message(conn)
                send_message(
                    conn,
                    {
                        "type": "ACCEPT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": header["transfer_id"],
                    },
                )
            finally:
                conn.close()

        good_thread = threading.Thread(target=serve_good, daemon=True)
        good_thread.start()
        self.app.send_files(good_peer, [str(path)])
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "transfer_finished" and e.data["error"] is None
                    for e in events
                )
            )
        )
        good_thread.join(5)
        self.assertEqual(
            self.app.get_transfer_status()["transfer_id"],
            good_results["transfer_id"],
        )

        fail_thread = threading.Thread(target=serve_fail, daemon=True)
        fail_thread.start()
        self.app.send_files(fail_peer, [str(path)])
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "transfer_finished" and e.data["error"] for e in events
                )
            )
        )
        fail_thread.join(5)
        self.assertIsNone(self.app.get_transfer_status()["transfer_id"])

    def test_storage_error_is_reported(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        peer_id = str(uuid.uuid4())
        self._add_peer(peer_id, server.getsockname()[1])
        self.app.start()
        events = self._events()
        path = Path(self._tmp.name) / "interrupt.txt"
        path.write_bytes(b"payload")

        def serve():
            conn, _ = server.accept()
            conn.settimeout(5)
            try:
                header, _ = recv_message(conn)
                send_message(
                    conn,
                    {
                        "type": "ACCEPT",
                        "protocol_version": PROTOCOL_VERSION,
                        "transfer_id": header["transfer_id"],
                    },
                )
            finally:
                conn.close()

        server_thread = threading.Thread(target=serve, daemon=True)
        server_thread.start()

        original = Storage.update_session_state

        def flaky(storage, transfer_id, new_state, **kwargs):
            if new_state is SessionState.Interrupted:
                raise StorageError("session state write failed")
            return original(storage, transfer_id, new_state, **kwargs)

        with mock.patch.object(Storage, "update_session_state", flaky):
            self.app.send_files(peer_id, [str(path)])
            self.assertTrue(
                wait_until(
                    lambda: any(
                        e.kind == "transfer_finished" and e.data["error"]
                        for e in events
                    )
                )
            )
        server_thread.join(5)

        status = self.app.get_transfer_status()
        self.assertIn("StorageError", status["last_error"])
        self.assertIn("session state write failed", status["last_error"])
        self.assertIsNone(status["session"])
        finished = [e for e in events if e.kind == "transfer_finished"]
        self.assertIsNotNone(finished[-1].data["error"])

    # Stage 4: lifecycle controls

    def _make_control(self):
        control = {
            "cancel_event": threading.Event(),
            "decision": {"event": threading.Event(), "value": None},
        }
        self.app._control = control
        return control

    def test_cancel_incoming_sets_cancel_event(self):
        control = self._make_control()
        self.app._active_direction = "incoming"
        self.assertTrue(self.app.cancel_transfer())
        self.assertTrue(control["cancel_event"].is_set())

    def test_cancel_outgoing_returns_false(self):
        control = self._make_control()
        self.app._active_direction = "outgoing"
        self.assertFalse(self.app.cancel_transfer())
        self.assertFalse(control["cancel_event"].is_set())

    def test_cancel_without_active_transfer_returns_false(self):
        self.assertFalse(self.app.cancel_transfer())

    def test_cancel_pending_offer_rejects(self):
        self.app.start()
        receiver_id = self._device_id()
        events = self._events()
        transfer_id = str(uuid.uuid4())
        entry = file_entry("nope.txt", b"data")
        offer = make_offer(transfer_id, str(uuid.uuid4()), receiver_id, [entry])
        results = {}
        client = threading.Thread(
            target=self._client_send_offer,
            args=(self.port, offer, results),
            daemon=True,
        )
        client.start()
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in events))
        )
        self.assertTrue(self.app.cancel_transfer())
        client.join(5)
        response = results.get("response", {})
        self.assertEqual(response.get("type"), "REJECT")
        self.assertEqual(response.get("reason"), "REJECTED")
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

    def _exercise_decision_requires_failed_file(self, method_name, expected):
        self.app.start()
        control = self._make_control()
        self.app._active_direction = "incoming"
        self.app._active_transfer_id = str(uuid.uuid4())
        detail = SimpleNamespace(
            files=[SimpleNamespace(file_state=FileState.Transferring)]
        )
        method = getattr(self.app, method_name)
        fake = mock.MagicMock()
        fake.get_transfer_session.return_value = detail
        with mock.patch("src.app.open_storage", return_value=fake):
            self.assertFalse(method())
            self.assertIsNone(control["decision"]["value"])
            detail.files[0].file_state = FileState.Failed
            self.assertTrue(method())
        self.assertEqual(control["decision"]["value"], expected)
        self.assertTrue(control["decision"]["event"].is_set())

    def test_retry_requires_failed_file(self):
        self._exercise_decision_requires_failed_file("retry_file", "retry")

    def test_skip_requires_failed_file(self):
        self._exercise_decision_requires_failed_file("skip_file", "skip")

    def _run_in_other_thread(self, func):
        box = {}

        def target():
            try:
                box["result"] = func()
            except Exception as exc:
                box["error"] = exc

        thread = threading.Thread(target=target)
        thread.start()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        if "error" in box:
            raise box["error"]
        return box["result"]

    def test_get_transfer_status_from_other_thread(self):
        self.app.start()
        transfer_id, _, _, _ = self._seed_transfer(
            session_state=SessionState.Transferring
        )
        with self.app._lock:
            self.app._active_transfer_id = transfer_id
        status = self._run_in_other_thread(self.app.get_transfer_status)
        self.assertEqual(status["transfer_id"], transfer_id)
        self.assertEqual(status["session"]["transfer_id"], transfer_id)

    def test_get_transfer_history_from_other_thread(self):
        self.app.start()
        self.assertIsInstance(
            self._run_in_other_thread(self.app.get_transfer_history), list
        )

    def test_get_resumable_sessions_from_other_thread(self):
        self.app.start()
        self._seed_transfer(session_state=SessionState.Paused)
        sessions = self._run_in_other_thread(self.app.get_resumable_sessions)
        self.assertIsInstance(sessions, list)

    # Stage 5: resume dan rekonsiliasi startup

    def test_get_resumable_sessions_empty_before_start(self):
        self._seed_transfer(session_state=SessionState.Paused)
        self.assertEqual(self.app.get_resumable_sessions(), [])

    def test_get_resumable_sessions_filters_local_device(self):
        storage = open_storage(self.db_path)
        try:
            local = storage.initialize_device_id()
        finally:
            storage.close()
        local_id, _, _, _ = self._seed_transfer(
            session_state=SessionState.Paused, local_device_id=local
        )
        other_id, _, _, _ = self._seed_transfer(
            session_state=SessionState.Interrupted, local_device_id=str(uuid.uuid4())
        )
        self.app.start()
        ids = [s["transfer_id"] for s in self.app.get_resumable_sessions()]
        self.assertIn(local_id, ids)
        self.assertNotIn(other_id, ids)

    def test_start_marks_stale_transferring_as_interrupted(self):
        part = Path(self._tmp.name) / "stale.part"
        part.write_bytes(b"abc")
        transfer_id, _, _, files = self._seed_transfer(
            session_state=SessionState.Transferring,
            file_count=2,
            part_path=str(part),
        )
        storage = open_storage(self.db_path)
        try:
            storage.update_file_state(
                files[0].file_id, FileState.Transferring, updated_at_ns=2
            )
            storage.update_file_checkpoint(
                files[0].file_id, new_offset_bytes=3, updated_at_ns=3
            )
            storage.update_file_state(
                files[1].file_id, FileState.Transferring, updated_at_ns=2
            )
            storage.update_file_checkpoint(
                files[1].file_id, new_offset_bytes=3, updated_at_ns=3
            )
            storage.update_file_state(
                files[1].file_id, FileState.Verifying, updated_at_ns=4
            )
        finally:
            storage.close()

        self.app.start()

        storage = open_storage(self.db_path)
        try:
            detail = storage.get_transfer_session(transfer_id)
        finally:
            storage.close()
        self.assertEqual(detail.transfer.session_state, SessionState.Interrupted)
        self.assertEqual(detail.files[0].file_state, FileState.Interrupted)
        self.assertEqual(detail.files[0].offset_bytes, 3)
        self.assertEqual(detail.files[1].file_state, FileState.Verifying)
        self.assertEqual(detail.files[1].offset_bytes, 3)
        self.assertEqual(part.read_bytes(), b"abc")

    def test_resume_transfer_incoming_returns_false(self):
        transfer_id, _, peer, _ = self._seed_transfer(
            session_state=SessionState.Interrupted, direction="incoming"
        )
        self._add_peer(peer, 5005)
        self.app.start()
        self.assertFalse(self.app.resume_transfer(transfer_id))
        self.assertFalse(self.app.is_busy())

    def test_resume_transfer_unknown_transfer_raises(self):
        self.app.start()
        with self.assertRaises(ApplicationError):
            self.app.resume_transfer(str(uuid.uuid4()))

    def test_resume_transfer_peer_unavailable(self):
        transfer_id, _, _, _ = self._seed_transfer(
            session_state=SessionState.Interrupted
        )
        self.app.start()
        with self.assertRaises(PeerUnavailableError):
            self.app.resume_transfer(transfer_id)

    def test_resume_transfer_single_file_requires_others_finished(self):
        transfer_id, _, peer, files = self._seed_transfer(
            session_state=SessionState.Interrupted, file_count=2
        )
        self._add_peer(peer, 5006)
        self.app.start()
        with self.assertRaises(ApplicationError):
            self.app.resume_transfer(transfer_id, files[0].file_id)
        self.assertFalse(self.app.is_busy())

    def test_resume_transfer_rejects_non_resumable_state(self):
        transfer_id, _, peer, _ = self._seed_transfer(
            session_state=SessionState.Completed
        )
        self._add_peer(peer, 5007)
        self.app.start()
        with self.assertRaises(ApplicationError):
            self.app.resume_transfer(transfer_id)


class ConflictWiringTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.receive_dir = root / "received"
        self.app = Application(
            root / "history.db",
            receive_dir=self.receive_dir,
            tcp_port=free_port(),
            discovery=FakeDiscovery(),
        )
        self.addCleanup(self._safe_shutdown)

    def _safe_shutdown(self):
        try:
            self.app.shutdown()
        except Exception:
            pass

    def test_resolve_conflict_without_pending_returns_false(self):
        self.assertFalse(self.app.resolve_conflict("rename"))

    def test_resolve_conflict_rejects_unknown_choice(self):
        with self.assertRaises(ApplicationError):
            self.app.resolve_conflict("replace")

    def test_conflict_callback_returns_chosen_policy(self):
        file = SimpleNamespace(file_id=str(uuid.uuid4()), name="a.txt")
        result = []
        worker = threading.Thread(
            target=lambda: result.append(
                self.app._on_conflict(file, Path(self.receive_dir) / "a.txt")
            ),
            daemon=True,
        )
        worker.start()
        self.assertTrue(wait_until(lambda: self.app._pending_conflict is not None))
        self.assertTrue(self.app.resolve_conflict("overwrite"))
        worker.join(timeout=5)
        self.assertEqual(result, ["overwrite"])

    def test_conflict_callback_defaults_to_rename_on_timeout(self):
        self.app.APPROVAL_TIMEOUT = 0.05
        file = SimpleNamespace(file_id=str(uuid.uuid4()), name="a.txt")
        policy = self.app._on_conflict(file, Path(self.receive_dir) / "a.txt")
        self.assertEqual(policy, "rename")


class AllowlistTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.allowed = self.root / "allowed"
        self.allowed.mkdir()
        self.discovery = FakeDiscovery()
        self.app = Application(
            self.root / "history.db",
            receive_dir=self.root / "received",
            tcp_port=free_port(),
            discovery=self.discovery,
            allowed_dirs=[str(self.allowed)],
        )
        self.addCleanup(self._safe_shutdown)

    def _safe_shutdown(self):
        try:
            self.app.shutdown()
        except Exception:
            pass

    def test_blocks_file_outside_allowed_dirs(self):
        self.app.start()
        peer = str(uuid.uuid4())
        self.discovery.peers[peer] = {
            "device_name": "peer",
            "ip": "127.0.0.1",
            "tcp_port": free_port(),
            "online": True,
            "last_seen": 0,
        }
        outside = self.root / "outside.txt"
        outside.write_bytes(b"x")
        with self.assertRaises(ApplicationError):
            self.app.send_files(peer, [str(outside)])
        self.assertFalse(self.app.is_busy())

    def test_allows_file_inside_allowed_dirs(self):
        from src.app import _is_within_any

        inside = self.allowed / "ok.txt"
        inside.write_bytes(b"x")
        self.assertTrue(_is_within_any(str(inside), [str(self.allowed)]))
        self.assertFalse(_is_within_any(str(self.root / "nope.txt"), [str(self.allowed)]))


if __name__ == "__main__":
    unittest.main()