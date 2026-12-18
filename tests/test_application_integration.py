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
from unittest import mock

import src.transfer.receiver as receiver_module
import src.transfer.sender as sender_module
from src.app import Application
from src.file_integrity import sha256_file as real_sha256_file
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

    def session_dir(self, node, transfer_id):
        storage = open_storage(node.db_path)
        try:
            return Path(storage.get_transfer_session(transfer_id).transfer.session_dir)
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
            e.kind == "transfer_finished" and (e.data["error"] is not None) == error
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
        sender.app.send_files(self.device_id(receiver), [str(p) for p in paths])
        self.assertTrue(
            wait_until(
                lambda: (
                    len([e for e in receiver_events if e.kind == "offer_received"])
                    > offers_before
                ),
                timeout,
            )
        )
        offer = [e for e in receiver_events if e.kind == "offer_received"][-1]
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

    def start_nodes(self, *names):
        nodes = [self.make_node(name) for name in names]
        for node in nodes:
            node.app.start()
        return nodes

    @staticmethod
    def tree(root):
        root = Path(root)
        return sorted(path.relative_to(root).as_posix() for path in root.rglob("*"))

    def run_folder_transfer(self, sender, receiver, folder, timeout=15):
        sender_events = self.events(sender)
        receiver_events = self.events(receiver)
        offers_before = len([e for e in receiver_events if e.kind == "offer_received"])
        finished_before = len(
            [e for e in sender_events if e.kind == "transfer_finished"]
        )
        sender.app.send_folder(self.device_id(receiver), str(folder))
        self.assertTrue(
            wait_until(
                lambda: (
                    len([e for e in receiver_events if e.kind == "offer_received"])
                    > offers_before
                ),
                timeout,
            )
        )
        offer = [e for e in receiver_events if e.kind == "offer_received"][-1]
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

    def begin_folder_transfer(self, sender, receiver, folder):
        receiver_id = self.link(sender, receiver)
        offers_before = len([e for e in receiver.events if e.kind == "offer_received"])
        sender.app.send_folder(receiver_id, str(folder))
        self.assertTrue(
            wait_until(
                lambda: (
                    len([e for e in receiver.events if e.kind == "offer_received"])
                    > offers_before
                )
            )
        )
        offer = [e for e in receiver.events if e.kind == "offer_received"][-1]
        self.assertTrue(receiver.app.accept_transfer())
        return offer.data["transfer_id"]

    def begin_transfer(self, sender, receiver, paths):
        receiver_id = self.link(sender, receiver)
        offers_before = len([e for e in receiver.events if e.kind == "offer_received"])
        sender.app.send_files(receiver_id, [str(p) for p in paths])
        self.assertTrue(
            wait_until(
                lambda: (
                    len([e for e in receiver.events if e.kind == "offer_received"])
                    > offers_before
                )
            )
        )
        offer = [e for e in receiver.events if e.kind == "offer_received"][-1]
        self.assertTrue(receiver.app.accept_transfer())
        return offer.data["transfer_id"]

    def session_state(self, node, transfer_id):
        record = self.detail(node, transfer_id)
        return None if record is None else record.transfer.session_state

    def file_states(self, node, transfer_id):
        record = self.detail(node, transfer_id)
        if record is None:
            return None
        return tuple(f.file_state for f in record.files)

    def wait_session_state(self, node, transfer_id, state, timeout=15):
        self.assertTrue(
            wait_until(lambda: self.session_state(node, transfer_id) == state, timeout),
            msg="session did not reach {}".format(state),
        )

    def wait_file_state(self, node, transfer_id, index, state, timeout=15):
        def check():
            record = self.detail(node, transfer_id)
            return (
                record is not None
                and len(record.files) > index
                and record.files[index].file_state == state
            )

        self.assertTrue(
            wait_until(check, timeout),
            msg="file {} did not reach {}".format(index, state),
        )

    def corrupt_first_verification(self):
        calls = {"count": 0}

        def fake(path):
            calls["count"] += 1
            if calls["count"] == 1:
                return "0" * 64
            return real_sha256_file(path)

        return mock.patch.object(receiver_module, "sha256_file", side_effect=fake)

    def run_skip_flow(self):
        a, b = self.start_nodes("a", "b")
        first = self.write_file("first.txt", b"first payload")
        second = self.write_file("second.txt", b"second payload")
        with self.corrupt_first_verification():
            transfer_id = self.begin_transfer(a, b, [first, second])
            self.wait_file_state(b, transfer_id, 0, FileState.Failed)
            self.wait_file_state(a, transfer_id, 0, FileState.Failed)
            self.assertTrue(b.app.skip_file())
            self.wait_completed(b, transfer_id)
            self.wait_completed(a, transfer_id)
        return a, b, transfer_id, second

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

        destination = self.session_dir(b, transfer_id) / "small.txt"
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

        destination = self.session_dir(b, transfer_id) / "large.bin"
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
            self.assertTrue(
                (self.session_dir(b, transfer_id) / entry.final_name).exists()
            )
            self.assertEqual(
                (self.session_dir(b, transfer_id) / entry.final_name).read_bytes(),
                payloads[entry.original_name],
            )

    def test_send_folder_delivers_files_with_basename(self):
        a, b = self.start_nodes("a", "b")
        b_id = self.link(a, b)
        folder = self.root / "sources" / "Project"
        (folder / "nested").mkdir(parents=True)
        (folder / "README.md").write_bytes(b"readme payload")
        (folder / "nested" / "data.bin").write_bytes(b"nested payload")
        (folder / "empty").mkdir()
        a_events = self.events(a)
        b_events = self.events(b)

        a.app.send_folder(b_id, str(folder))
        self.assertTrue(
            wait_until(lambda: any(e.kind == "offer_received" for e in b_events))
        )
        offer = [e for e in b_events if e.kind == "offer_received"][-1]
        self.assertEqual(
            sorted(entry["name"] for entry in offer.data["files"]),
            ["README.md", "data.bin"],
        )
        self.assertTrue(b.app.accept_transfer())
        self.assertTrue(
            wait_until(
                lambda: any(
                    e.kind == "transfer_finished" and e.data["error"] is None
                    for e in a_events
                )
            )
        )
        transfer_id = offer.data["transfer_id"]
        self.wait_completed(a, transfer_id)
        self.wait_completed(b, transfer_id)

        session = self.session_dir(b, transfer_id)
        self.assertEqual(
            (session / "Project" / "README.md").read_bytes(), b"readme payload"
        )
        self.assertEqual(
            (session / "Project" / "nested" / "data.bin").read_bytes(),
            b"nested payload",
        )
        self.assertTrue((session / "Project" / "empty").is_dir())

    def test_send_folder_preserves_nested_tree_and_empty_directories(self):
        a, b = self.start_nodes("a", "b")
        self.link(a, b)
        folder = self.root / "sources" / "Tree"
        (folder / "nested" / "deep").mkdir(parents=True)
        (folder / "empty").mkdir()
        (folder / "nested" / "empty2").mkdir()
        (folder / "top.txt").write_bytes(b"top")
        (folder / "nested" / "deep" / "leaf.bin").write_bytes(b"leaf")

        transfer_id = self.run_folder_transfer(a, b, folder)

        destination = self.session_dir(b, transfer_id) / "Tree"
        self.assertEqual(self.tree(destination), self.tree(folder))

    def test_send_folder_same_basename_in_different_subdirectories(self):
        a, b = self.start_nodes("a", "b")
        self.link(a, b)
        folder = self.root / "sources" / "Same"
        (folder / "one").mkdir(parents=True)
        (folder / "two").mkdir()
        (folder / "one" / "data.txt").write_bytes(b"one")
        (folder / "two" / "data.txt").write_bytes(b"two")

        transfer_id = self.run_folder_transfer(a, b, folder)

        destination = self.session_dir(b, transfer_id) / "Same"
        self.assertEqual((destination / "one" / "data.txt").read_bytes(), b"one")
        self.assertEqual((destination / "two" / "data.txt").read_bytes(), b"two")

    def test_send_empty_folder_completes_and_creates_root(self):
        a, b = self.start_nodes("a", "b")
        self.link(a, b)
        folder = self.root / "sources" / "Empty"
        folder.mkdir(parents=True)

        transfer_id = self.run_folder_transfer(a, b, folder)

        self.assertTrue((self.session_dir(b, transfer_id) / "Empty").is_dir())

    def test_send_folder_connection_failure_reports_error(self):
        a, b = self.start_nodes("a", "b")
        b_id = self.link(a, b)
        folder = self.root / "sources" / "Offline"
        folder.mkdir(parents=True)
        (folder / "x.txt").write_bytes(b"x")
        a.discovery.peers[b_id]["tcp_port"] = self._unique_port()
        a_events = self.events(a)

        a.app.send_folder(b_id, str(folder))

        self.assertTrue(wait_until(lambda: self.any_finished(a_events, True)))
        self.assertTrue(wait_until(lambda: not a.app.is_busy()))
        self.assertFalse(a.app.get_transfer_status()["busy"])

    def test_send_folder_cancel_mid_transfer_keeps_completed_file(self):
        a, b = self.start_nodes("a", "b")
        folder = self.root / "sources" / "Cancel"
        folder.mkdir(parents=True)
        (folder / "a-small.txt").write_bytes(b"small payload")
        (folder / "b-large.bin").write_bytes(bytes(range(256)) * 65536)

        transfer_id = self.begin_folder_transfer(a, b, folder)
        self.wait_file_state(b, transfer_id, 0, FileState.Completed)
        self.assertTrue(b.app.cancel_transfer())
        self.wait_session_state(b, transfer_id, SessionState.Cancelled)
        self.wait_session_state(a, transfer_id, SessionState.Cancelled)

        record = self.detail(b, transfer_id)
        self.assertEqual(record.files[0].file_state, FileState.Completed)
        self.assertEqual(record.files[1].file_state, FileState.Cancelled)
        destination = self.session_dir(b, transfer_id) / "Cancel"
        self.assertEqual((destination / "a-small.txt").read_bytes(), b"small payload")

    def test_send_folder_file_changes_mid_transfer_fails_session(self):
        a, b = self.start_nodes("a", "b")
        folder = self.root / "sources" / "Changing"
        folder.mkdir(parents=True)
        (folder / "a.txt").write_bytes(b"first payload")
        second = folder / "b.txt"
        second.write_bytes(b"original second")

        real_validate = sender_module.validate_source
        calls = {"count": 0}

        def validate_then_change(path, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                Path(path).write_bytes(b"changed second payload")
            return real_validate(path, **kwargs)

        with mock.patch.object(
            sender_module, "validate_source", side_effect=validate_then_change
        ):
            transfer_id = self.begin_folder_transfer(a, b, folder)
            self.wait_session_state(a, transfer_id, SessionState.Failed)

        record = self.detail(a, transfer_id)
        self.assertEqual(record.files[0].file_state, FileState.Completed)
        # A source that changes before its file starts stays Pending; the session fails.
        self.assertEqual(record.files[1].file_state, FileState.Pending)
        self.assertTrue(wait_until(lambda: not a.app.is_busy() and not b.app.is_busy()))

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
                (self.session_dir(b, transfer_id) / entry.final_name).read_bytes()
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
            e for e in c_events if e.kind == "transfer_finished" and e.data["error"]
        )
        self.assertIn("BUSY", busy.data["error"])

        self.assertTrue(b.app.accept_transfer())
        self.assertTrue(wait_until(lambda: self.any_finished(a_events, False)))
        self.assertTrue(wait_until(lambda: not b.app.is_busy()))

        c.app.send_files(b_id, [str(path_c)])
        self.assertTrue(
            wait_until(
                lambda: len([e for e in b_events if e.kind == "offer_received"]) >= 2
            )
        )
        self.assertTrue(b.app.accept_transfer())
        self.assertTrue(
            wait_until(
                lambda: len([e for e in c_events if e.kind == "transfer_finished"]) >= 2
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
        destination = self.session_dir(b, transfer_id) / "after_drop.txt"
        self.assertEqual(destination.read_bytes(), b"recovered payload")

    # Lifecycle controls

    def test_integration_cancel_while_waiting_ack(self):
        a, b = self.start_nodes("a", "b")
        first_payload = b"first file payload"
        first = self.write_file("first.txt", first_payload)
        second = self.write_file("second.bin", bytes(range(256)) * 32768)
        transfer_id = self.begin_transfer(a, b, [first, second])

        self.wait_file_state(b, transfer_id, 0, FileState.Completed)
        self.assertTrue(b.app.cancel_transfer())
        self.wait_session_state(b, transfer_id, SessionState.Cancelled)
        self.wait_session_state(a, transfer_id, SessionState.Cancelled)

        self.assertEqual(list(b.receive_dir.rglob("*.part")), [])
        record = self.detail(b, transfer_id)
        completed = record.files[0]
        self.assertEqual(completed.file_state, FileState.Completed)
        self.assertEqual(
            (self.session_dir(b, transfer_id) / completed.final_name).read_bytes(),
            first_payload,
        )

    def test_sender_cancel_mid_transfer_cancels_both_sides(self):
        a, b = self.start_nodes("a", "b")
        first = self.write_file("first.txt", b"first payload")
        second = self.write_file("second.bin", bytes(range(256)) * 65536)
        transfer_id = self.begin_transfer(a, b, [first, second])

        self.wait_file_state(b, transfer_id, 0, FileState.Completed)
        self.assertTrue(a.app.cancel_transfer())
        self.wait_session_state(a, transfer_id, SessionState.Cancelled)
        self.wait_session_state(b, transfer_id, SessionState.Cancelled)
        self.assertEqual(list(b.receive_dir.rglob("*.part")), [])

    def test_integration_cancel_multi_file(self):
        a, b = self.start_nodes("a", "b")
        first = self.write_file("one.txt", b"one")
        second = self.write_file("two.bin", bytes(range(256)) * 32768)
        third = self.write_file("three.txt", b"three")
        transfer_id = self.begin_transfer(a, b, [first, second, third])

        self.wait_file_state(b, transfer_id, 0, FileState.Completed)
        self.assertTrue(b.app.cancel_transfer())
        self.wait_session_state(b, transfer_id, SessionState.Cancelled)
        self.wait_session_state(a, transfer_id, SessionState.Cancelled)

        for node in (a, b):
            states = self.file_states(node, transfer_id)
            self.assertEqual(states[0], FileState.Completed)
            self.assertEqual(states[1], FileState.Cancelled)
            self.assertEqual(states[2], FileState.Cancelled)

    def test_integration_cancel_while_awaiting_decision(self):
        a, b = self.start_nodes("a", "b")
        path = self.write_file("decision.txt", b"decision payload")
        with self.corrupt_first_verification():
            transfer_id = self.begin_transfer(a, b, [path])
            self.wait_file_state(b, transfer_id, 0, FileState.Failed)
            self.wait_file_state(a, transfer_id, 0, FileState.Failed)

            self.assertTrue(b.app.cancel_transfer())

            self.wait_session_state(b, transfer_id, SessionState.Cancelled)
            self.wait_session_state(a, transfer_id, SessionState.Cancelled)
            self.wait_file_state(b, transfer_id, 0, FileState.Cancelled)
            self.wait_file_state(a, transfer_id, 0, FileState.Cancelled)

        self.assertEqual(list(b.receive_dir.rglob("*.part")), [])

    def test_integration_retry_after_sha_mismatch(self):
        a, b = self.start_nodes("a", "b")
        payload = b"retry payload " * 1000
        path = self.write_file("retry.txt", payload)
        with self.corrupt_first_verification():
            transfer_id = self.begin_transfer(a, b, [path])
            self.wait_file_state(b, transfer_id, 0, FileState.Failed)
            self.wait_file_state(a, transfer_id, 0, FileState.Failed)
            self.assertTrue(b.app.retry_file())
            self.wait_completed(b, transfer_id)
            self.wait_completed(a, transfer_id)

        record = self.detail(b, transfer_id)
        entry = record.files[0]
        destination = self.session_dir(b, transfer_id) / entry.final_name
        self.assertEqual(
            hashlib.sha256(destination.read_bytes()).hexdigest(),
            hashlib.sha256(payload).hexdigest(),
        )

    def test_integration_retry_changed_source_stays_failed(self):
        a, b = self.start_nodes("a", "b")
        path = self.write_file("changed.txt", b"original payload")
        with self.corrupt_first_verification():
            transfer_id = self.begin_transfer(a, b, [path])
            self.wait_file_state(b, transfer_id, 0, FileState.Failed)
            self.wait_file_state(a, transfer_id, 0, FileState.Failed)

            path.write_bytes(b"changed payload!")
            self.assertTrue(b.app.retry_file())
            time.sleep(0.3)
            self.wait_file_state(a, transfer_id, 0, FileState.Failed)
            self.wait_file_state(b, transfer_id, 0, FileState.Failed)

            self.assertTrue(b.app.cancel_transfer())
            self.assertTrue(
                wait_until(lambda: not a.app.is_busy() and not b.app.is_busy())
            )

    def test_integration_skip_advances_queue(self):
        a, b, transfer_id, _second = self.run_skip_flow()
        record = self.detail(b, transfer_id)
        self.assertEqual(record.files[0].file_state, FileState.Skipped)
        self.assertEqual(record.files[1].file_state, FileState.Completed)
        self.assertEqual(record.transfer.session_state, SessionState.Completed)
        destination = self.session_dir(b, transfer_id) / record.files[1].final_name
        self.assertEqual(destination.read_bytes(), b"second payload")

    def test_integration_peers_in_sync_after_skip(self):
        a, b, transfer_id, _second = self.run_skip_flow()
        self.assertEqual(
            self.session_state(a, transfer_id), self.session_state(b, transfer_id)
        )
        self.assertEqual(
            self.file_states(a, transfer_id), self.file_states(b, transfer_id)
        )

    def test_integration_peers_in_sync_after_cancel(self):
        a, b = self.start_nodes("a", "b")
        first = self.write_file("one.txt", b"one")
        second = self.write_file("two.bin", bytes(range(256)) * 32768)
        transfer_id = self.begin_transfer(a, b, [first, second])

        self.wait_file_state(b, transfer_id, 0, FileState.Completed)
        self.assertTrue(b.app.cancel_transfer())
        self.wait_session_state(b, transfer_id, SessionState.Cancelled)
        self.wait_session_state(a, transfer_id, SessionState.Cancelled)

        self.assertEqual(
            self.session_state(a, transfer_id), self.session_state(b, transfer_id)
        )
        self.assertEqual(
            self.file_states(a, transfer_id), self.file_states(b, transfer_id)
        )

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

    # Resume after restart

    def test_integration_restart_then_resume_from_checkpoint(self):
        a, b = self.start_nodes("a", "b")
        payload = bytes(range(256)) * 10240
        path = self.write_file("resume.bin", payload)
        with mock.patch.object(
            receiver_module.Receiver, "_send_ack", side_effect=OSError("drop")
        ):
            transfer_id = self.begin_transfer(a, b, [path])
            self.wait_session_state(a, transfer_id, SessionState.Interrupted)
            self.wait_session_state(b, transfer_id, SessionState.Interrupted)
        record = self.detail(b, transfer_id)
        offset = record.files[0].offset_bytes
        self.assertGreater(offset, 0)
        self.assertLess(offset, len(payload))

        a.app.shutdown()
        b.app.shutdown()

        a2 = self.make_node("a2", db_path=a.db_path, receive_dir=a.receive_dir)
        b2 = self.make_node("b2", db_path=b.db_path, receive_dir=b.receive_dir)
        a2.app.start()
        b2.app.start()
        self.link(a2, b2)

        self.assertTrue(a2.app.resume_transfer(transfer_id))
        self.wait_completed(a2, transfer_id)
        self.wait_completed(b2, transfer_id)

        record = self.detail(b2, transfer_id)
        destination = self.session_dir(b2, transfer_id) / record.files[0].final_name
        self.assertEqual(destination.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
