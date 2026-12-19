import logging
import tempfile
from datetime import datetime
from pathlib import Path


def setup_logging():
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = Path(tempfile.gettempdir()) / ("directp2p-" + stamp + ".log")
    logging.basicConfig(
        filename=str(path),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("directp2p").info(
        "DirectP2P start: python=%s platform=%s",
        __import__("sys").version.split()[0],
        __import__("platform").platform(),
    )
    return path
