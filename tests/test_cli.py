from __future__ import annotations

import subprocess
import sys
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

from axidev_osk import __main__
from axidev_osk.cli import build_parser, main


class TestEntryPoint:
    def test_direct_file_execution_dispatches_cli(self) -> None:
        result = subprocess.run(
            [sys.executable, str(Path(__main__.__file__)), "--help"],
            check=False,
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, result.stderr
        assert "usage: axidev-osk" in result.stdout

    def test_arguments_dispatch_cli_without_importing_app(self) -> None:
        with patch("axidev_osk.cli.main", return_value=7) as cli_main:
            result = __main__.main(["linux", "status-permissions"])

        assert result == 7
        cli_main.assert_called_once_with(["linux", "status-permissions"])

    def test_no_arguments_dispatch_current_app(self) -> None:
        with patch("axidev_osk.app.main", return_value=9) as app_main:
            result = __main__.main([])

        assert result == 9
        app_main.assert_called_once_with()

    @pytest.mark.parametrize(
        ("arguments", "context"),
        [
            (["--context", "tablet,theme=dark"], "tablet,theme=dark"),
            (["internal", "plasma-login-worker"], "login"),
            (["internal", "plasma-lock-worker"], "lock"),
        ],
    )
    def test_the_launch_gives_the_app_its_context(self, arguments: list[str], context: str) -> None:
        with patch("axidev_osk.app.main", return_value=0) as app_main:
            __main__.main(arguments)

        assert app_main.call_args.kwargs["context"] == context


class TestParser:
    def test_linux_command_dispatches_with_original_arguments(self) -> None:
        arguments = ["linux", "setup-autostart", "--user", "alice"]
        with patch("axidev_osk.cli.linux.run_command", return_value=0) as handler:
            result = main(arguments)

        assert result == 0
        namespace = handler.call_args.args[0]
        assert namespace.action == "setup"
        assert namespace.resource == "autostart"
        assert namespace.user == "alice"
        assert handler.call_args.args[1] == arguments

    def test_unknown_command_is_rejected(self) -> None:
        with redirect_stderr(StringIO()):
            with pytest.raises(SystemExit) as raised:
                build_parser().parse_args(["unknown"])

        assert raised.value.code == 2
