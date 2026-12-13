import unittest

from src.network.protocol import (
    MAX_HEADER,
    ProtocolError,
    recv_message,
    send_message,
    validate,
)


TRANSFER_ID = "11111111-1111-4111-8111-111111111111"
FILE_ID = "22222222-2222-4222-8222-222222222222"


class FakeSocket:
    def __init__(self, data=b""):
        self.incoming = bytearray(data)
        self.outgoing = bytearray()

    def recv(self, n):
        part = bytes(self.incoming[:n])
        del self.incoming[:n]
        return part

    def sendall(self, data):
        self.outgoing.extend(data)


class SlowSocket(FakeSocket):
    def recv(self, n):
        return super().recv(min(n, 1))


def chunk(**overrides):
    msg = {
        "type": "CHUNK",
        "protocol_version": 1,
        "transfer_id": TRANSFER_ID,
        "file_id": FILE_ID,
        "offset": 0,
        "payload_size": 3,
    }
    msg.update(overrides)
    return msg


def accept(**overrides):
    msg = {"type": "ACCEPT", "protocol_version": 1, "transfer_id": TRANSFER_ID}
    msg.update(overrides)
    return msg


def file_failed(**overrides):
    msg = {
        "type": "FILE_FAILED",
        "protocol_version": 1,
        "transfer_id": TRANSFER_ID,
        "file_id": FILE_ID,
        "reason": "HASH_MISMATCH",
    }
    msg.update(overrides)
    return msg


def skip(**overrides):
    msg = {
        "type": "SKIP",
        "protocol_version": 1,
        "transfer_id": TRANSFER_ID,
        "file_id": FILE_ID,
    }
    msg.update(overrides)
    return msg


class ProtocolTests(unittest.TestCase):
    def test_round_trip(self):
        sender = FakeSocket()
        send_message(sender, chunk(), b"abc")
        header, payload = recv_message(FakeSocket(bytes(sender.outgoing)))
        self.assertEqual(header["type"], "CHUNK")
        self.assertEqual(payload, b"abc")

    def test_split_recv(self):
        # TCP may return fewer bytes than requested.
        sender = FakeSocket()
        send_message(sender, chunk(), b"abc")
        header, payload = recv_message(SlowSocket(bytes(sender.outgoing)))
        self.assertEqual(payload, b"abc")

    def test_truncated_payload(self):
        sender = FakeSocket()
        send_message(sender, chunk(), b"abc")
        data = bytes(sender.outgoing)[:-1]
        with self.assertRaises(ProtocolError):
            recv_message(FakeSocket(data))

    def test_bad_version(self):
        with self.assertRaises(ProtocolError):
            validate(accept(protocol_version=2))

    def test_bad_uuid(self):
        with self.assertRaises(ProtocolError):
            validate(chunk(file_id="not-a-uuid"))

    def test_negative_offset(self):
        with self.assertRaises(ProtocolError):
            validate(chunk(offset=-1))

    def test_control_message_cannot_carry_payload(self):
        sender = FakeSocket()
        with self.assertRaises(ProtocolError):
            send_message(sender, accept(), b"x")

    def test_payload_size_must_match(self):
        sender = FakeSocket()
        with self.assertRaises(ProtocolError):
            send_message(sender, chunk(), b"ab")

    def test_oversize_header(self):
        msg = accept(reason="x" * (MAX_HEADER + 1))
        sender = FakeSocket()
        with self.assertRaises(ProtocolError):
            send_message(sender, msg)

    def test_offer_requires_file_metadata(self):
        offer = {
            "type": "OFFER",
            "protocol_version": 1,
            "transfer_id": TRANSFER_ID,
            "sender_device_id": TRANSFER_ID,
            "receiver_device_id": FILE_ID,
            "files": [{"file_id": FILE_ID, "name": "a.txt"}],
        }
        with self.assertRaises(ProtocolError):
            validate(offer)

    def test_resume_reject_reason(self):
        msg = {
            "type": "RESUME_REJECT",
            "protocol_version": 1,
            "transfer_id": TRANSFER_ID,
            "file_id": FILE_ID,
            "reason": "UNKNOWN",
        }
        with self.assertRaises(ProtocolError):
            validate(msg)

    def test_resume_timeout_is_defined_once(self):
        from src.network import protocol
        from src.transfer import receiver, sender

        self.assertEqual(protocol.RESUME_TIMEOUT, 20)
        self.assertIs(sender.RESUME_TIMEOUT, protocol.RESUME_TIMEOUT)
        self.assertIs(receiver.RESUME_TIMEOUT, protocol.RESUME_TIMEOUT)

    def test_pause_ack_requires_offset(self):
        with self.assertRaises(ProtocolError):
            validate(
                {
                    "type": "PAUSE_ACK",
                    "protocol_version": 1,
                    "transfer_id": TRANSFER_ID,
                    "file_id": FILE_ID,
                }
            )

    def test_file_failed_and_skip_are_valid(self):
        validate(file_failed())
        validate(skip())

    def test_file_failed_reason_must_be_known(self):
        with self.assertRaises(ProtocolError):
            validate(file_failed(reason="UNKNOWN"))

    def test_skip_requires_file_id(self):
        msg = skip()
        del msg["file_id"]
        with self.assertRaises(ProtocolError):
            validate(msg)

    def test_file_failed_rejects_non_uuid_file_id(self):
        with self.assertRaises(ProtocolError):
            validate(file_failed(file_id="not-a-uuid"))


if __name__ == "__main__":
    unittest.main()
