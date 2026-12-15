import ipaddress
import json
import socket
import threading
import time
import uuid

import psutil

UDP_PORT = 38470
BROADCAST_INTERVAL = 5
OFFLINE_AFTER = 15
REMOVE_AFTER = 120
MAX_DATAGRAM = 4096
PROTOCOL_VERSION = 1
CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
SKIP_NAME_PARTS = (
    "tailscale",
    "vethernet",
    "virtualbox",
    "vmware",
    "hyper-v",
    "bluetooth",
    "loopback",
)


def _valid_uuid(value):
    if not isinstance(value, str):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def qualifying_broadcasts(interfaces=None):
    if interfaces is None:
        interfaces = psutil.net_if_addrs()
    result = []
    for name, addrs in interfaces.items():
        if any(part in name.lower() for part in SKIP_NAME_PARTS):
            continue
        for addr in addrs:
            if addr.family != socket.AF_INET:
                continue
            ip = ipaddress.IPv4Address(addr.address)
            if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip in CGNAT:
                continue
            if addr.broadcast:
                broadcast = addr.broadcast
            else:
                network = ipaddress.IPv4Network(
                    (addr.address, addr.netmask), strict=False
                )
                broadcast = str(network.broadcast_address)
            result.append(broadcast)
    return result


class DiscoveryService:
    def __init__(
        self, device_id, device_name, tcp_port, interfaces=None, sock=None, now=None
    ):
        self.device_id = device_id
        self.device_name = device_name
        self.tcp_port = tcp_port
        self._interfaces = interfaces
        self._sock = sock
        self._now = now or time.monotonic
        self.peers = {}
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        sock = self._sock
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass
            try:
                sock.close()
            except OSError:
                pass
        if self._thread:
            self._thread.join(timeout=1)

    def _open_socket(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", UDP_PORT))
        return sock

    def _run(self):
        sock = self._sock or self._open_socket()
        self._sock = sock
        next_broadcast = 0
        while not self._stop.is_set():
            now = self._now()
            self._prune(now)
            if now >= next_broadcast:
                self.send_discover(sock)
                next_broadcast = now + BROADCAST_INTERVAL
            sock.settimeout(1)
            try:
                data, addr = sock.recvfrom(MAX_DATAGRAM + 1)
            except socket.timeout:
                continue
            except OSError:
                # stop() closes the socket while recvfrom is blocked;
                # Windows reports that as WinError 10038.
                if self._stop.is_set():
                    break
                raise
            self.handle_datagram(data, addr, sock)

    def send_discover(self, sock):
        msg = json.dumps(
            {"type": "DISCOVER", "protocol_version": PROTOCOL_VERSION}
        ).encode()
        for broadcast in qualifying_broadcasts(self._interfaces):
            sock.sendto(msg, (broadcast, UDP_PORT))

    def handle_datagram(self, data, addr, sock):
        if len(data) > MAX_DATAGRAM:
            return
        try:
            msg = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(msg, dict) or msg.get("protocol_version") != PROTOCOL_VERSION:
            return
        kind = msg.get("type")
        if kind == "DISCOVER":
            self._send_announce(sock, addr)
        elif kind == "ANNOUNCE":
            self._record_announce(msg, addr)

    def _send_announce(self, sock, addr):
        msg = {
            "type": "ANNOUNCE",
            "protocol_version": PROTOCOL_VERSION,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "tcp_port": self.tcp_port,
        }
        sock.sendto(json.dumps(msg).encode(), addr)

    def _record_announce(self, msg, addr):
        device_id = msg.get("device_id")
        name = msg.get("device_name")
        port = msg.get("tcp_port")
        if not _valid_uuid(device_id) or device_id == self.device_id:
            return
        if not isinstance(name, str) or not name:
            return
        if (
            not isinstance(port, int)
            or isinstance(port, bool)
            or not 1 <= port <= 65535
        ):
            return
        self.peers[device_id] = {
            "device_name": name,
            "ip": addr[0],
            "tcp_port": port,
            "last_seen": self._now(),
            "online": True,
        }

    def _prune(self, now):
        for device_id, peer in list(self.peers.items()):
            age = now - peer["last_seen"]
            if age > REMOVE_AFTER:
                del self.peers[device_id]
            elif age > OFFLINE_AFTER:
                peer["online"] = False
