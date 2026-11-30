import json
import socket
import unittest

from src.network.discovery import (
    OFFLINE_AFTER,
    REMOVE_AFTER,
    UDP_PORT,
    DiscoveryService,
    qualifying_broadcasts,
)

SELF_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PEER_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


class FakeAddr:
    def __init__(self, address, netmask="255.255.255.0", broadcast=None):
        self.family = socket.AF_INET
        self.address = address
        self.netmask = netmask
        self.broadcast = broadcast


class FakeSocket:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def settimeout(self, value):
        pass


def interfaces():
    return {
        "Ethernet": [FakeAddr("192.168.1.4")],
        "Wi-Fi": [FakeAddr("192.168.1.5")],
        "VirtualBox Host-Only Ethernet Adapter": [FakeAddr("192.168.56.1")],
        "vEthernet (Default Switch)": [FakeAddr("172.23.224.1")],
        "Tailscale": [FakeAddr("100.84.170.98", "255.255.255.255")],
        "Local Area Connection": [FakeAddr("169.254.1.1")],
        "Loopback": [FakeAddr("127.0.0.1")],
    }


def service(clock, **overrides):
    args = {
        "device_id": SELF_ID,
        "device_name": "Laptop ASUS",
        "tcp_port": 38471,
        "interfaces": interfaces(),
        "now": lambda: clock[0],
    }
    args.update(overrides)
    return DiscoveryService(**args)


def announce(device_id=PEER_ID, **overrides):
    msg = {
        "type": "ANNOUNCE",
        "protocol_version": 1,
        "device_id": device_id,
        "device_name": "PC Ruang",
        "tcp_port": 38471,
    }
    msg.update(overrides)
    return json.dumps(msg).encode()


class DiscoveryTests(unittest.TestCase):
    def test_interface_filter(self):
        broadcasts = qualifying_broadcasts(interfaces())
        self.assertEqual(broadcasts, ["192.168.1.255", "192.168.1.255"])

    def test_broadcast_from_netmask(self):
        addrs = {"Ethernet": [FakeAddr("10.0.0.5", "255.255.0.0")]}
        self.assertEqual(qualifying_broadcasts(addrs), ["10.0.255.255"])

    def test_send_discover(self):
        sock = FakeSocket()
        service([0]).send_discover(sock)
        self.assertEqual(len(sock.sent), 2)
        for _, addr in sock.sent:
            self.assertEqual(addr[1], UDP_PORT)
        self.assertEqual(json.loads(sock.sent[0][0])["type"], "DISCOVER")

    def test_discover_replies_unicast(self):
        sock = FakeSocket()
        service([0]).handle_datagram(
            b'{"type":"DISCOVER","protocol_version":1}', ("192.168.1.9", 50000), sock
        )
        data, addr = sock.sent[0]
        self.assertEqual(addr, ("192.168.1.9", 50000))
        msg = json.loads(data)
        self.assertEqual(msg["type"], "ANNOUNCE")
        self.assertEqual(msg["device_id"], SELF_ID)
        self.assertNotIn("ip", msg)

    def test_announce_records_peer(self):
        clock = [100.0]
        app = service(clock)
        app.handle_datagram(announce(), ("192.168.1.9", 50000), FakeSocket())
        peer = app.peers[PEER_ID]
        self.assertEqual(peer["device_name"], "PC Ruang")
        self.assertEqual(peer["ip"], "192.168.1.9")
        self.assertEqual(peer["tcp_port"], 38471)
        self.assertTrue(peer["online"])

    def test_own_announce_ignored(self):
        app = service([0])
        app.handle_datagram(announce(SELF_ID), ("192.168.1.9", 50000), FakeSocket())
        self.assertEqual(app.peers, {})

    def test_duplicate_announce_reuses_entry(self):
        app = service([0])
        sock = FakeSocket()
        app.handle_datagram(announce(), ("192.168.1.9", 50000), sock)
        app.handle_datagram(announce(), ("192.168.1.10", 50001), sock)
        self.assertEqual(len(app.peers), 1)
        self.assertEqual(app.peers[PEER_ID]["ip"], "192.168.1.10")

    def test_malformed_datagrams_ignored(self):
        app = service([0])
        sock = FakeSocket()
        for data in (
            b"not json",
            b"[]",
            b'{"type":"ANNOUNCE","protocol_version":2}',
            b"x" * 4097,
        ):
            app.handle_datagram(data, ("192.168.1.9", 50000), sock)
        self.assertEqual(app.peers, {})
        self.assertEqual(sock.sent, [])

    def test_offline_then_removed(self):
        clock = [100.0]
        app = service(clock)
        app.handle_datagram(announce(), ("192.168.1.9", 50000), FakeSocket())
        clock[0] += OFFLINE_AFTER + 1
        app._prune(clock[0])
        self.assertFalse(app.peers[PEER_ID]["online"])
        clock[0] += REMOVE_AFTER
        app._prune(clock[0])
        self.assertNotIn(PEER_ID, app.peers)


if __name__ == "__main__":
    unittest.main()
