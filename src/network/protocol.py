import json
import struct
import uuid

MAX_HEADER = 32 * 1024
MAX_PAYLOAD = 1024 * 1024
PROTOCOL_VERSION = 1
RESUME_TIMEOUT = 20

MESSAGE_TYPES = frozenset(
    {
        "OFFER",
        "ACCEPT",
        "REJECT",
        "CHUNK",
        "ACK",
        "PAUSE",
        "PAUSE_ACK",
        "RESUME",
        "RESUME_ACCEPT",
        "RESUME_REJECT",
        "FILE_FAILED",
        "SKIP",
        "CANCEL",
        "COMPLETE",
        "COMPLETE_ACK",
    }
)

REQUIRED_FIELDS = {
    "OFFER": ("transfer_id", "sender_device_id", "receiver_device_id", "files"),
    "ACCEPT": ("transfer_id",),
    "REJECT": ("transfer_id", "reason"),
    "CHUNK": ("transfer_id", "file_id", "offset", "payload_size"),
    "ACK": ("transfer_id", "file_id", "offset"),
    "PAUSE": ("transfer_id",),
    "PAUSE_ACK": ("transfer_id", "file_id", "offset"),
    "RESUME": (
        "sender_device_id",
        "receiver_device_id",
        "transfer_id",
        "file_id",
        "receiver_offset",
        "expected_sha256",
    ),
    "RESUME_ACCEPT": ("transfer_id", "file_id", "offset"),
    "RESUME_REJECT": ("transfer_id", "file_id", "reason"),
    "FILE_FAILED": ("transfer_id", "file_id", "reason"),
    "SKIP": ("transfer_id", "file_id"),
    "CANCEL": ("transfer_id",),
    "COMPLETE": ("transfer_id", "file_id"),
    "COMPLETE_ACK": ("transfer_id", "file_id"),
}

UUID_FIELDS = ("transfer_id", "file_id", "sender_device_id", "receiver_device_id")
OFFSET_FIELDS = ("offset", "receiver_offset")
REJECT_REASONS = frozenset({"SOURCE_MISSING", "SOURCE_CHANGED", "SESSION_MISMATCH"})
FILE_FAILED_REASONS = frozenset({"HASH_MISMATCH", "SOURCE_INVALID", "FILE_ERROR"})


class ProtocolError(Exception):
    pass


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _uuid(value):
    if not isinstance(value, str):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _validate_files(files):
    if not isinstance(files, list):
        raise ProtocolError("invalid files")
    for item in files:
        if not isinstance(item, dict):
            raise ProtocolError("invalid file entry")
        for name in ("file_id", "name", "size", "sha256"):
            if name not in item:
                raise ProtocolError("file missing " + name)
        if not _uuid(item["file_id"]) or not _integer(item["size"]) or item["size"] < 0:
            raise ProtocolError("invalid file metadata")
        if not isinstance(item["name"], str) or not item["name"]:
            raise ProtocolError("invalid file name")
        if not isinstance(item["sha256"], str) or len(item["sha256"]) != 64:
            raise ProtocolError("invalid file hash")
        if "relative_path" in item and (
            not isinstance(item["relative_path"], str) or not item["relative_path"]
        ):
            raise ProtocolError("invalid relative_path")


def validate(header):
    if not isinstance(header, dict):
        raise ProtocolError("header must be an object")
    if (
        not _integer(header.get("protocol_version"))
        or header["protocol_version"] != PROTOCOL_VERSION
    ):
        raise ProtocolError("protocol version rejected")
    kind = header.get("type")
    if not isinstance(kind, str) or kind not in MESSAGE_TYPES:
        raise ProtocolError("unknown message type")
    for name in REQUIRED_FIELDS[kind]:
        if name not in header:
            raise ProtocolError(kind + " missing " + name)
    for name in UUID_FIELDS:
        if name in header and not _uuid(header[name]):
            raise ProtocolError("invalid " + name)
    for name in OFFSET_FIELDS:
        if name in header and (not _integer(header[name]) or header[name] < 0):
            raise ProtocolError("invalid " + name)
    if "payload_size" in header:
        size = header["payload_size"]
        if not _integer(size) or not 0 <= size <= MAX_PAYLOAD:
            raise ProtocolError("invalid payload_size")
    if "expected_sha256" in header:
        value = header["expected_sha256"]
        if not isinstance(value, str) or len(value) != 64:
            raise ProtocolError("invalid expected_sha256")
    if "reason" in header and not isinstance(header["reason"], str):
        raise ProtocolError("invalid reason")
    if kind == "RESUME_REJECT" and header["reason"] not in REJECT_REASONS:
        raise ProtocolError("unknown reason")
    if kind == "FILE_FAILED" and header["reason"] not in FILE_FAILED_REASONS:
        raise ProtocolError("unknown file_failed reason")
    if kind == "OFFER":
        _validate_files(header["files"])
        if "root_name" in header and (
            not isinstance(header["root_name"], str) or not header["root_name"]
        ):
            raise ProtocolError("invalid root_name")
        if "directories" in header:
            directories = header["directories"]
            if not isinstance(directories, list) or not all(
                isinstance(entry, str) and entry for entry in directories
            ):
                raise ProtocolError("invalid directories")
        if not header["files"] and "root_name" not in header:
            raise ProtocolError("invalid files")


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise ProtocolError("peer closed")
        buf.extend(part)
    return bytes(buf)


def header_size(header):
    return len(json.dumps(header, separators=(",", ":")).encode())


def send_message(sock, header, payload=b""):
    validate(header)
    if header["type"] != "CHUNK" and payload:
        raise ProtocolError("payload on control message")
    if header["type"] == "CHUNK" and len(payload) != header["payload_size"]:
        raise ProtocolError("payload_size mismatch")
    raw = json.dumps(header, separators=(",", ":")).encode()
    if header_size(header) > MAX_HEADER:
        raise ProtocolError("header too large")
    sock.sendall(struct.pack(">I", len(raw)) + raw + payload)


def recv_message(sock):
    length = struct.unpack(">I", recv_exact(sock, 4))[0]
    if length == 0 or length > MAX_HEADER:
        raise ProtocolError("header length out of range")
    try:
        header = json.loads(recv_exact(sock, length))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProtocolError("invalid JSON") from exc
    validate(header)
    size = header.get("payload_size", 0)
    if header["type"] != "CHUNK" and size:
        raise ProtocolError("payload on control message")
    return header, recv_exact(sock, size) if size else b""
