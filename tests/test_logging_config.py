import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.logging_config import setup_logging


class LoggingTests(unittest.TestCase):
    def test_creates_timestamped_log_in_temp(self):
        with (
            patch(
                "src.logging_config.tempfile.gettempdir",
                return_value=tempfile.gettempdir(),
            ),
            patch("src.logging_config.logging.basicConfig") as basic,
        ):
            path = setup_logging()
        self.assertTrue(str(path).startswith(tempfile.gettempdir()))
        self.assertTrue(Path(path).name.startswith("directp2p-"))
        self.assertTrue(Path(path).name.endswith(".log"))
        basic.assert_called_once()
        kwargs = basic.call_args.kwargs
        self.assertEqual(kwargs["level"], 20)
        self.assertIn("%(asctime)s", kwargs["format"])


if __name__ == "__main__":
    unittest.main()
