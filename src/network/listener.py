import socket
import threading

from src.network.protocol import (
    ProtocolError,
    PROTOCOL_VERSION,
    recv_message,
    send_message,
)

TCP_PORT = 38471
CLIENT_TIMEOUT = 20


class PortUnavailable(Exception):
    pass


class TcpListener:
    def __init__(
        self, port=TCP_PORT, host="0.0.0.0", on_offer=None, is_busy=None, sock=None
    ):
        self.port = port
        self.host = host
        self.on_offer = on_offer or (lambda header, conn: None)
        self.is_busy = is_busy or (lambda: False)
        self._sock = sock
        self._stop = threading.Event()
        self._thread = None
        self._handler_threads = set()
        self._handler_lock = threading.Lock()
        self._handler_connections = set()

    def _open_socket(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            sock.listen()
        except OSError as exc:
            sock.close()
            raise PortUnavailable("port " + str(self.port) + " unavailable") from exc
        return sock

    def start(self):
        sock = self._sock or self._open_socket()
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(sock,), daemon=True)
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

        with self._handler_lock:
            connections = list(self._handler_connections)
        for conn in connections:
            try:
                conn.close()
            except OSError:
                pass

        with self._handler_lock:
            handler_threads = list(self._handler_threads)
        for thread in handler_threads:
            if thread is not threading.current_thread():
                thread.join(timeout=1)

    def _run(self, sock):
        sock.settimeout(0.1)
        while not self._stop.is_set():
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if self._stop.is_set():
                conn.close()
                break
            thread = threading.Thread(
                target=self._handler, args=(conn,), daemon=True
            )
            with self._handler_lock:
                self._handler_threads.add(thread)
                self._handler_connections.add(conn)
            thread.start()

    def _handler(self, conn):
        try:
            self._handle(conn)
        finally:
            with self._handler_lock:
                self._handler_connections.discard(conn)
                self._handler_threads.discard(threading.current_thread())

    def _handle(self, conn):
        # a peer that never finishes the frame must not hold a handler thread
        try:
            conn.settimeout(CLIENT_TIMEOUT)
            header, _ = recv_message(conn)
        except (ProtocolError, socket.timeout):
            conn.close()
            return
        if header["type"] not in ("OFFER", "RESUME"):
            conn.close()
            return
        if self.is_busy():
            self._send_reject(conn, header["transfer_id"], "BUSY")
            conn.close()
            return
        self.on_offer(header, conn)

    def _send_reject(self, conn, transfer_id, reason):
        msg = {
            "type": "REJECT",
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": transfer_id,
            "reason": reason,
        }
        try:
            send_message(conn, msg)
        except ProtocolError:
            pass
