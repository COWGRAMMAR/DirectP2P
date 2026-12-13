import socket
import unittest
from unittest import mock

from src.network.listener import PortUnavailable, TCP_PORT, TcpListener
from src.network.protocol import recv_message, send_message

TRANSFER_ID = "11111111-1111-4111-8111-111111111111"
SELF_ID = "22222222-2222-4222-8222-222222222222"
PEER_ID = "33333333-3333-4333-8333-333333333333"


class FakeConnection:
    def __init__(self, data=b""):
        self.incoming = bytearray(data)
        self.outgoing = bytearray()
        self.closed = False

    def recv(self, n):
        part = bytes(self.incoming[:n])
        del self.incoming[:n]
        return part

    def sendall(self, data):
        self.outgoing.extend(data)

    def settimeout(self, value):
        self.timeout = value

    def close(self):
        self.closed = True


class TimeoutConnection(FakeConnection):
    def recv(self, n):
        raise socket.timeout


def offer():
    return {
        "type": "OFFER",
        "protocol_version": 1,
        "transfer_id": TRANSFER_ID,
        "sender_device_id": PEER_ID,
        "receiver_device_id": SELF_ID,
        "files": [{"file_id": PEER_ID, "name": "a.txt", "size": 3, "sha256": "a" * 64}],
    }


def resume():
    return {
        "type": "RESUME",
        "protocol_version": 1,
        "sender_device_id": PEER_ID,
        "receiver_device_id": SELF_ID,
        "transfer_id": TRANSFER_ID,
        "file_id": PEER_ID,
        "receiver_offset": 0,
        "expected_sha256": "a" * 64,
    }


def connection_with(header):
    buffer = FakeConnection()
    send_message(buffer, header)
    return FakeConnection(bytes(buffer.outgoing))


class ListenerTests(unittest.TestCase):
    def test_valid_offer_reaches_callback(self):
        received = []
        app = TcpListener(on_offer=lambda header, conn: received.append((header, conn)))
        conn = connection_with(offer())
        app._handle(conn)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][0]["transfer_id"], TRANSFER_ID)
        self.assertFalse(conn.closed)

    def test_busy_rejects_offer(self):
        received = []
        app = TcpListener(
            on_offer=lambda header, conn: received.append(header), is_busy=lambda: True
        )
        conn = connection_with(offer())
        app._handle(conn)
        self.assertEqual(received, [])
        self.assertTrue(conn.closed)
        reply = FakeConnection(bytes(conn.outgoing))
        header, _ = recv_message(reply)
        self.assertEqual(header["type"], "REJECT")
        self.assertEqual(header["reason"], "BUSY")
        self.assertEqual(header["transfer_id"], TRANSFER_ID)

    def test_invalid_message_closes_connection(self):
        received = []
        app = TcpListener(on_offer=lambda header, conn: received.append(header))
        conn = FakeConnection(b"not json")
        app._handle(conn)
        self.assertEqual(received, [])
        self.assertTrue(conn.closed)
        self.assertEqual(conn.outgoing, bytearray())

    def test_resume_reaches_callback(self):
        received = []
        app = TcpListener(on_offer=lambda header, conn: received.append(header))
        conn = connection_with(resume())
        app._handle(conn)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["type"], "RESUME")
        self.assertFalse(conn.closed)

    def test_non_offer_closes_connection(self):
        received = []
        app = TcpListener(on_offer=lambda header, conn: received.append(header))
        conn = connection_with(
            {
                "type": "ACK",
                "protocol_version": 1,
                "transfer_id": TRANSFER_ID,
                "file_id": PEER_ID,
                "offset": 0,
            }
        )
        app._handle(conn)
        self.assertEqual(received, [])
        self.assertTrue(conn.closed)

    def test_timeout_closes_connection(self):
        received = []
        app = TcpListener(on_offer=lambda header, conn: received.append(header))
        conn = TimeoutConnection()
        app._handle(conn)
        self.assertEqual(received, [])
        self.assertTrue(conn.closed)
        self.assertEqual(conn.timeout, 20)

    def test_port_conflict_raises(self):
        with mock.patch("src.network.listener.socket.socket") as factory:
            factory.return_value.bind.side_effect = OSError("in use")
            with self.assertRaises(PortUnavailable):
                TcpListener()._open_socket()

    def test_port_constant(self):
        self.assertEqual(TCP_PORT, 38471)


if __name__ == "__main__":
    unittest.main()
