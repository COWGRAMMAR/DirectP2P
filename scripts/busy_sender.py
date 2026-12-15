"""Simulate a second sender to test the BUSY path with only two machines.

Run this while the receiver is already holding a pending offer from the first
sender. The probe sends one OFFER and prints whether the receiver answered
REJECT with reason BUSY.
"""

import argparse
import hashlib
import json
import socket
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.network.protocol import (  # noqa: E402
    PROTOCOL_VERSION,
    recv_message,
    send_message,
)

UDP_PORT = 38470
TCP_PORT = 38471


def discover(host, udp_port, timeout):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(
            json.dumps(
                {"type": "DISCOVER", "protocol_version": PROTOCOL_VERSION}
            ).encode(),
            (host, udp_port),
        )
        while True:
            data, addr = sock.recvfrom(4096)
            if addr[0] != host:
                continue
            try:
                msg = json.loads(data)
            except ValueError:
                continue
            if msg.get("type") == "ANNOUNCE" and msg.get("device_id"):
                return msg["device_id"], msg.get("tcp_port", TCP_PORT)
    finally:
        sock.close()


def build_offer(receiver_id, file_path):
    if file_path:
        data = Path(file_path).read_bytes()
        name = Path(file_path).name
    else:
        data = b""
        name = "busy-probe.txt"
    return {
        "type": "OFFER",
        "protocol_version": PROTOCOL_VERSION,
        "transfer_id": str(uuid.uuid4()),
        "sender_device_id": str(uuid.uuid4()),
        "receiver_device_id": receiver_id,
        "files": [
            {
                "file_id": str(uuid.uuid4()),
                "name": name,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="receiver IP address")
    parser.add_argument("--port", type=int, default=None, help="receiver TCP port")
    parser.add_argument("--udp-port", type=int, default=UDP_PORT)
    parser.add_argument("--device-id", default=None, help="receiver device id")
    parser.add_argument("--file", default=None, help="file metadata to advertise")
    parser.add_argument("--timeout", type=float, default=3.0)
    args = parser.parse_args(argv)

    receiver_id = args.device_id
    port = args.port or TCP_PORT
    if not receiver_id:
        try:
            receiver_id, discovered_port = discover(
                args.host, args.udp_port, args.timeout
            )
            if args.port is None:
                port = discovered_port or TCP_PORT
        except OSError as exc:
            print(
                "discovery failed: {}; pass --device-id".format(exc),
                file=sys.stderr,
            )
            return 2
    print("target {}:{} device={}".format(args.host, port, receiver_id))

    offer = build_offer(receiver_id, args.file)
    conn = socket.create_connection((args.host, port), timeout=args.timeout)
    try:
        conn.settimeout(args.timeout)
        send_message(conn, offer)
        header, _ = recv_message(conn)
    finally:
        conn.close()

    print("response {} reason={}".format(header.get("type"), header.get("reason")))
    if header.get("type") == "REJECT" and header.get("reason") == "BUSY":
        print("BUSY test passed")
        return 0
    print("BUSY test failed: receiver was not busy")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
