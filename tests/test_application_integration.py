import hashlib
import json
import socket
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from src.app import Application
from src.network.discovery import (
    DiscoveryService,
    PROTOCOL_VERSION as DISCOVERY_PROTOCOL_VERSION,
)
from src.network.protocol import PROTOCOL_VERSION, recv_message, send_message
from src.storage import open_storage
from src.transfer.state import FileState, SessionState


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def wait_until(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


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


class IntegrationTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._used_ports = set()
        self._thread_baseline = threading.active_count()

    def _safe_shutdown(self, app):
        try:
            app.shutdown()
        except Exception:
            pass
        wait_until(lambda: not app.is_busy(), 3)

    def _unique_port(self):
        while True:
            port = free_port()
            if port not in self._used_ports:
                self._used_ports.add(port)
                return port

    def make_node(self, name, db_path=None, receive_dir=None):
        db = Path(db_path) if db_path is not None else self.root / (name + ".db")
        recv = (
            Path(receive_dir)
            if receive_dir is not None
            else self.root / (name + "_recv")
        )
        discovery = FakeDiscovery()
        port = self._unique_port()
        app = Application(
            db,
            receive_dir=recv,
            device_name=name,
            tcp_port=port,
            discovery=discovery,
        )
        app.POLL_INTERVAL = 0.05
        self.addCleanup(self._safe_shutdown, app)
        node = SimpleNamespace(
            app=app,
            db_path=db,
            receive_dir=recv,
            discovery=discovery,
            port=port,
            name=name,
            events=[],
        )
        lock = threading.Lock()

        def callback(event):
            with lock:
                node.events.append(event)

        app.subscribe_events(callback)
        return node

    def device_id(self, node):
        storage = open_storage(node.db_path)
        try:
            return storage.get_device_id()
        finally:
            storage.close()

    def link(self, source, target):
        target_id = self.device_id(target)
        source.discovery.peers[target_id] = {
            "device_name": target.name,
            "ip": "127.0.0.1",
            "tcp_port": target.port,
            "online": True,
            "last_seen": 0,
        }
        return target_id

    def events(self, node):
        return node.events

    @staticmethod
    def find(events, kind):
        return next((e for e in events if e.kind == kind), None)

    @staticmethod
    def any_finished(events, error):
        return any(
            e.kind == "transfer_finished"
            and (e.data["error"] is not None) == error
            for e in events
        )

    def detail(self, node, transfer_id):
        storage = open_storage(node.db_path)
        try:
            return storage.get_transfer_session(transfer_id)
        except Exception:
            return None
        finally:
            storage.close()

    def wait_completed(self, node, transfer_id, timeout=15):
        def check():
            record = self.detail(node, transfer_id)
            return (
                record is not None
                and record.transfer.session_state == SessionState.Completed
            )

        self.assertTrue(wait_until(check, timeout))

    def write_file(self, name, data):
        path = self.root / "sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_transfer(self, sender, receiver, paths, timeout=15):
        sender_events = self.events(sender)
        receiver_events = self.events(receiver)
        offers_before = len([e for e in receiver_events if e.kind == "offer_received"])
        finished_before = len(
            [e for e in sender_events if e.kind == "transfer_finished"]
        )
        sender.app.send_files(
            self.device_id(receiver), [str(p) for p in paths]
        )
        self.assertTrue(
            wait_until(
                lambda: len(
                    [e for e in receiver_events if e.kind == "offer_received"]
                )
                > offers_before,
                timeout,
            )
        )
        offer = [
            e for e in receiver_events if e.kind == "offer_received"
        ][-1]
        self.assertTrue(receiver.app.accept_transfer())
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "transfer_finished" and e.data["error"] is None
                    for e in sender_events[finished_before:]
                ),
                timeout,
            )
        )
        transfer_id = offer.data["transfer_id"]
        self.wait_completed(receiver, transfer_id, timeout)
        self.wait_completed(sender, transfer_id, timeout)
        return transfer_id

    # Requirement 1

    def test_startup_and_shutdown_frees_ports_and_threads(self):
        baseline = threading.active_count()
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        self.assertFalse(a.app.is_busy())
        self.assertFalse(b.app.is_busy())

        a.app.shutdown()
        b.app.shutdown()

        for node in (a, b):
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                probe.bind(("0.0.0.0", node.port))
            finally:
                probe.close()
        self.assertTrue(wait_until(lambda: threading.active_count() <= baseline))

    # Requirement 2

    def test_persistent_device_identity_across_restarts(self):
        first = self.make_node("first")
        first.app.start()
        device_id = self.device_id(first)
        first.app.shutdown()

        second = self.make_node(
            "second", db_path=first.db_path, receive_dir=first.receive_dir
        )
        second.app.start()
        self.assertEqual(self.device_id(second), device_id)
        second.app.shutdown()

    # Requirement 3

    def test_two_instances_run_together(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()

        self.assertNotEqual(self.device_id(a), self.device_id(b))
        self.assertFalse(a.app.is_busy())
        self.assertFalse(b.app.is_busy())
        self.assertIsInstance(a.app.get_devices(), list)
        self.assertIsInstance(b.app.get_devices(), list)

    # Requirement 4

    def test_real_discovery_records_announce_datagram(self):
        sock_one = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock_one.bind(("127.0.0.1", 0))
        sock_two = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock_two.bind(("127.0.0.1", 0))
        one = DiscoveryService(
            str(uuid.uuid4()), "one", 15001, interfaces={}, sock=sock_one
        )
        two = DiscoveryService(
            str(uuid.uuid4()), "two", 15002, interfaces={}, sock=sock_two
        )
        self.addCleanup(sock_one.close)
        self.addCleanup(sock_two.close)
        self.addCleanup(one.stop)
        self.addCleanup(two.stop)
        one.start()
        two.start()

        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            announce = {
                "type": "ANNOUNCE",
                "protocol_version": DISCOVERY_PROTOCOL_VERSION,
                "device_id": two.device_id,
                "device_name": two.device_name,
                "tcp_port": two.tcp_port,
            }
            sender.sendto(json.dumps(announce).encode(), sock_one.getsockname())
        finally:
            sender.close()

        self.assertTrue(wait_until(lambda: two.device_id in one.peers))
        self.assertEqual(one.peers[two.device_id]["tcp_port"], 15002)

    # Requirements 5, 6, 7

    def test_outgoing_offer_incoming_accept_small_file(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        self.link(a, b)

        payload = b"small integration payload " * 8
        self.assertLess(len(payload), 1_048_576)
        path = self.write_file("small.txt", payload)
        transfer_id = self.run_transfer(a, b, [path])

        destination = b.receive_dir / transfer_id / "small.txt"
        self.assertEqual(destination.read_bytes(), payload)
        self.wait_completed(a, transfer_id)
        self.wait_completed(b, transfer_id)

    # Requirement 8

    def test_large_file_spans_multiple_chunks(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        self.link(a, b)

        payload = bytes(range(256)) * 10240
        self.assertGreater(len(payload), 1_048_576)
        path = self.write_file("large.bin", payload)
        transfer_id = self.run_transfer(a, b, [path])

        destination = b.receive_dir / transfer_id / "large.bin"
        self.assertEqual(
            hashlib.sha256(destination.read_bytes()).hexdigest(),
            hashlib.sha256(payload).hexdigest(),
        )
        record = self.detail(b, transfer_id)
        self.assertEqual(record.files[0].offset_bytes, len(payload))

    # Requirement 9

    def test_multiple_files_in_one_session(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        self.link(a, b)

        payloads = {
            "one.txt": b"first file content",
            "two.txt": b"second file content",
            "three.txt": b"third file content",
        }
        paths = [self.write_file(name, data) for name, data in payloads.items()]
        transfer_id = self.run_transfer(a, b, paths)

        record = self.detail(b, transfer_id)
        self.assertEqual(len(record.files), 3)
        for entry in record.files:
            self.assertEqual(entry.file_state, FileState.Completed)
            self.assertTrue((b.receive_dir / transfer_id / entry.final_name).exists())
            self.assertEqual(
                (b.receive_dir / transfer_id / entry.final_name).read_bytes(),
                payloads[entry.original_name],
            )

    # Requirement 10

    def test_sha256_verified_in_storage_and_on_disk(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        self.link(a, b)

        payload = b"sha256 verification payload " * 40
        path = self.write_file("verify.txt", payload)
        expected = hashlib.sha256(payload).hexdigest()
        transfer_id = self.run_transfer(a, b, [path])

        record = self.detail(b, transfer_id)
        entry = record.files[0]
        self.assertEqual(entry.sha256_verified, expected)
        self.assertEqual(
            hashlib.sha256(
                (b.receive_dir / transfer_id / entry.final_name).read_bytes()
            ).hexdigest(),
            expected,
        )

    # Requirement 11

    def test_busy_rejects_second_sender_then_recovers(self):
        a = self.make_node("a")
        b = self.make_node("b")
        c = self.make_node("c")
        for node in (a, b, c):
            node.app.start()
        b_id = self.link(a, b)
        self.link(c, b)
        a_events = self.events(a)
        b_events = self.events(b)
        c_events = self.events(c)

        path_a = self.write_file("from_a.txt", b"payload from a")
        path_c = self.write_file("from_c.txt", b"payload from c")

        a.app.send_files(b_id, [str(path_a)])
        self.assertTrue(
            wait_until(lambda: self.find(b_events, "offer_received") is not None)
        )
        self.assertTrue(b.app.is_busy())

        c.app.send_files(b_id, [str(path_c)])
        self.assertTrue(wait_until(lambda: self.any_finished(c_events, True)))
        busy = next(
            e
            for e in c_events
            if e.kind == "transfer_finished" and e.data["error"]
        )
        self.assertIn("BUSY", busy.data["error"])

        self.assertTrue(b.app.accept_transfer())
        self.assertTrue(wait_until(lambda: self.any_finished(a_events, False)))
        self.assertTrue(wait_until(lambda: not b.app.is_busy()))

        c.app.send_files(b_id, [str(path_c)])
        self.assertTrue(
            wait_until(
                lambda: len(
                    [e for e in b_events if e.kind == "offer_received"]
                )
                >= 2
            )
        )
        self.assertTrue(b.app.accept_transfer())
        self.assertTrue(
            wait_until(
                lambda: len(
                    [e for e in c_events if e.kind == "transfer_finished"]
                )
                >= 2
            )
        )
        successes = [
            e
            for e in c_events
            if e.kind == "transfer_finished" and e.data["error"] is None
        ]
        self.assertTrue(successes)

    # Requirement 12

    def test_discovery_updates_while_transfer_running(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        b_id = self.link(a, b)
        a_events = self.events(a)
        b_events = self.events(b)

        path = self.write_file("during.txt", b"payload during transfer")
        a.app.send_files(b_id, [str(path)])
        self.assertTrue(
            wait_until(lambda: self.find(b_events, "offer_received") is not None)
        )
        self.assertTrue(a.app.is_busy())

        new_peer = str(uuid.uuid4())
        a.discovery.peers[new_peer] = {
            "device_name": "newcomer",
            "ip": "127.0.0.1",
            "tcp_port": 15999,
            "online": True,
            "last_seen": 0,
        }
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "peers_changed"
                    and any(d["device_id"] == new_peer for d in e.data["devices"])
                    for e in a_events
                )
            )
        )
        self.assertIn(new_peer, [d["device_id"] for d in a.app.get_devices()])

        self.assertTrue(b.app.accept_transfer())
        self.assertTrue(wait_until(lambda: self.any_finished(a_events, False)))

    # Requirements 13, 14

    def test_connection_drop_then_next_transfer_succeeds(self):
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()
        b_id = self.device_id(b)
        b_events = self.events(b)

        payload = b"dropped payload"
        entry = file_entry("drop.txt", payload)
        offer = {
            "type": "OFFER",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": str(uuid.uuid4()),
            "sender_device_id": str(uuid.uuid4()),
            "receiver_device_id": b_id,
            "files": [entry],
        }
        conn = socket.create_connection(("127.0.0.1", b.port), timeout=5)
        conn.settimeout(5)
        try:
            send_message(conn, offer)
            self.assertTrue(
                wait_until(
                    lambda: any(
                        e.kind == "offer_received"
                        and e.data["transfer_id"] == offer["transfer_id"]
                        for e in b_events
                    )
                )
            )
            self.assertTrue(b.app.accept_transfer())
            accept, _ = recv_message(conn)
            self.assertEqual(accept["type"], "ACCEPT")
            send_message(
                conn,
                {
                    "type": "CHUNK",
                    "protocol_version": PROTOCOL_VERSION,
                    "transfer_id": offer["transfer_id"],
                    "file_id": entry["file_id"],
                    "offset": 0,
                    "payload_size": len(payload),
                },
                payload,
            )
        finally:
            conn.close()

        self.assertTrue(wait_until(lambda: not b.app.is_busy()))
        self.assertTrue(b.app._running)
        self.assertIsInstance(b.app.get_devices(), list)

        self.link(a, b)
        transfer_id = self.run_transfer(
            a, b, [self.write_file("after_drop.txt", b"recovered payload")]
        )
        self.wait_completed(b, transfer_id)
        destination = b.receive_dir / transfer_id / "after_drop.txt"
        self.assertEqual(destination.read_bytes(), b"recovered payload")

    # Requirement 15

    def test_shutdown_leaves_no_threads_or_ports(self):
        baseline = threading.active_count()
        a = self.make_node("a")
        b = self.make_node("b")
        a.app.start()
        b.app.start()

        a.app.shutdown()
        b.app.shutdown()

        for node in (a, b):
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                probe.bind(("0.0.0.0", node.port))
            finally:
                probe.close()
        self.assertTrue(wait_until(lambda: threading.active_count() <= baseline))


if __name__ == "__main__":
    unittest.main()
