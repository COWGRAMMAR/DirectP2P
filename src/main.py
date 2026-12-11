import os
from pathlib import Path

from src.app import Application
from src.cli import run_cli
from src.network.listener import PortUnavailable, TCP_PORT


def default_db_path():
    override = os.environ.get("DIRECTP2P_DB")
    if override:
        return override
    return Path(__file__).resolve().parent.parent / "data" / "history.db"


def create_application(db_path=None, *, receive_dir=None, tcp_port=TCP_PORT, discovery=None):
    return Application(
        db_path or default_db_path(),
        receive_dir=receive_dir,
        tcp_port=tcp_port,
        discovery=discovery,
    )


def main():
    app = create_application()
    try:
        app.start()
    except PortUnavailable as exc:
        print(exc)
        return 1
    try:
        run_cli(app)
    finally:
        app.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
