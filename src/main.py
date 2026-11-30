import os
import threading
import uuid

from src.network.discovery import DiscoveryService
from src.network.listener import PortUnavailable, TcpListener, TCP_PORT


def build_services(device_id=None, device_name=None, tcp_port=TCP_PORT):
    # shortcut: identity is not persisted yet, storage work will replace this
    device_id = device_id or os.environ.get("DIRECTP2P_DEVICE_ID") or str(uuid.uuid4())
    device_name = (
        device_name
        or os.environ.get("DIRECTP2P_DEVICE_NAME")
        or os.environ.get("COMPUTERNAME", "DirectP2P")
    )
    discovery = DiscoveryService(device_id, device_name, tcp_port)
    # shortcut: no approval UI yet, offers are closed until UI lands
    listener = TcpListener(
        port=tcp_port,
        on_offer=lambda header, conn: conn.close(),
    )
    return discovery, listener


def main():
    discovery, listener = build_services()
    try:
        listener.start()
    except PortUnavailable as exc:
        print(exc)
        return 1
    discovery.start()
    print("DirectP2P running. Press Ctrl+C to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        listener.stop()
        discovery.stop()


if __name__ == "__main__":
    main()
