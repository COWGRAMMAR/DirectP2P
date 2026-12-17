import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from src import main as main_module


class DispatchTests(unittest.TestCase):
    def test_default_starts_tui(self):
        with (
            patch.object(main_module, "create_application") as create,
            patch.object(main_module, "logging"),
            patch("src.tui.app.run_tui") as tui,
            patch.object(main_module, "run_cli") as cli,
        ):
            main_module.main([])
        tui.assert_called_once()
        cli.assert_not_called()
        create.return_value.shutdown.assert_called_once()

    def test_cli_flag_starts_cli(self):
        with (
            patch.object(main_module, "create_application") as create,
            patch.object(main_module, "logging"),
            patch("src.tui.app.run_tui") as tui,
            patch.object(main_module, "run_cli") as cli,
        ):
            main_module.main(["--cli"])
        cli.assert_called_once()
        tui.assert_not_called()
        create.return_value.shutdown.assert_called_once()

    def test_help_prints_usage_without_starting_app(self):
        stdout = io.StringIO()
        with (
            redirect_stdout(stdout),
            patch.object(main_module, "create_application") as create,
        ):
            code = main_module.main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--cli", stdout.getvalue())
        create.assert_not_called()

    def test_tui_flag_is_alias_for_default(self):
        with (
            patch.object(main_module, "create_application") as create,
            patch.object(main_module, "logging"),
            patch("src.tui.app.run_tui") as tui,
            patch.object(main_module, "run_cli") as cli,
        ):
            main_module.main(["--tui"])
        tui.assert_called_once()
        cli.assert_not_called()


if __name__ == "__main__":
    unittest.main()
