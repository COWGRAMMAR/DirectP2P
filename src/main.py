import os
import sys
from pathlib import Path

from src.app import Application
from src.cli import run_cli
from src.network.listener import PortUnavailable, TCP_PORT

USAGE = (
    "usage: python -m src.main [--tui]\n"
    "\n"
    "Without --tui the interactive CLI starts. Use --tui for the terminal UI.\n"
    "Received files go to ~/Downloads/DirectP2P by default. Change it with\n"
    "the 'dest' command or the DIRECTP2P_RECEIVE_DIR environment variable."
)


def default_db_path():
    override = os.environ.get("DIRECTP2P_DB")
    if override:
        return override
    return Path(__file__).resolve().parent.parent / "data" / "history.db"


def default_allowed_dirs():
    override = os.environ.get("DIRECTP2P_ALLOWED_DIRS")
    if not override:
        return None
    return [part for part in override.split(os.pathsep) if part]


def create_application(db_path=None, *, receive_dir=None, tcp_port=TCP_PORT, discovery=None):
    return Application(
        db_path or default_db_path(),
        receive_dir=receive_dir,
        tcp_port=tcp_port,
        discovery=discovery,
        allowed_dirs=default_allowed_dirs(),
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--help" in argv or "-h" in argv:
        print(USAGE)
        return 0
    app = create_application()
    try:
        app.start()
    except PortUnavailable as exc:
        print(exc)
        return 1
    try:
        if "--tui" in argv:
            from src.tui.app import run_tui

            run_tui(app)
        else:
            run_cli(app)
    finally:
        app.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
