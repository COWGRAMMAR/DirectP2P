import hashlib
import socket
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from src.app import (
    Application,
    ApplicationError,
    BusyError,
    NotRunningError,
    PeerUnavailableError,
)
from src.network.listener import PortUnavailable
from src.network.protocol import PROTOCOL_VERSION, recv_message, send_message
from src.storage import open_storage
from src.transfer.state import SessionState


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

    def _client_send_offer(self, port, offer, results):
        conn = None
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
            conn.settimeout(5)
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
        offer = make_offer(
            transfer_id, str(uuid.uuid4()), receiver_id, [entry]
        )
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
        destination = self.receive_dir / transfer_id / "hello.txt"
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
        self.assertFalse((self.receive_dir / transfer_id).exists())
        self.assertTrue(wait_until(lambda: not self.app.is_busy()))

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
        destination = self.receive_dir / good_id / "good.txt"
        self.assertTrue(
            wait_until(lambda: destination.exists() and destination.read_bytes() == data)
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
            str(uuid.uuid4()), str(uuid.uuid4()), receiver_id, [file_entry("a.txt", b"a")]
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
                    e.kind == "transfer_finished" and e.data["error"]
                    for e in events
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
                    e.kind == "transfer_finished" and e.data["error"]
                    for e in events
                )
            )
        )
        fail_thread.join(5)
        self.assertIsNone(self.app.get_transfer_status()["transfer_id"])


if __name__ == "__main__":
    unittest.main()
