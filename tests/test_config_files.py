"""Which config runs: the user's file, the machine's, or the bundled one, and what happens when one cannot."""

from __future__ import annotations

import re
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from axidev_osk import config_files
from axidev_osk.cli import main
from axidev_osk.config_check import check_source
from axidev_osk.config_files import ConfigSource, config_sources
from axidev_osk.runtime.application import ApplicationRuntime
from axidev_osk.runtime.registries import ServiceRegistry
from axidev_osk.services.keyboard import KeyboardService
from lua_modules import default_profile, failures
from support import RecordingBackend, expect_logs, find_node, qt_app

BUNDLED = "the bundled config"

PAD = """
local axidev_osk = require("axidev_osk")
return axidev_osk.config({
    active_profile = "mine",
    profiles = {
        mine = axidev_osk.profile({
            windows = {
                axidev_osk.window({
                    id = "pad",
                    title = "%s",
                    show_on_start = true,
                    content = axidev_osk.button({
                        id = "go",
                        label = "Go",
                        on_release = function() return { axidev_osk.keyboard.tap("Enter") } end,
                    }),
                }),
            },
        }),
    },
})
"""

# The bundled keyboard with one more theme and another opening layout.
CHANGED = """
local default = require("axidev_osk.default_profile")
local themes = require("axidev_osk.std").themes

table.insert(default.THEMES, themes.theme("Forest", {
    window = "#10201a", button = "#1c3328", text = "#e8f5ee", accent = "#4fd18b",
}))

local config = default.build_default_config()
config.state.settings.layout.default = "dvorak"
return config
"""


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """The user's and the machine's config folders, both empty."""

    user, machine = tmp_path / "user" / "axidev-osk", tmp_path / "machine" / "axidev-osk"
    user.mkdir(parents=True)
    machine.mkdir(parents=True)
    monkeypatch.setattr(config_files, "_config_folders", lambda: [user.parent, machine.parent])
    return user, machine


def _write(folder: Path, source: str) -> Path:
    path = folder / "config.lua"
    path.write_text(source, encoding="utf-8")
    return path


def _runtime(
    request: pytest.FixtureRequest, sources: list[ConfigSource], context: tuple[str, ...] = (), *, needs_panel: bool = False
) -> ApplicationRuntime:
    app = qt_app()
    services = ServiceRegistry()
    services.register("keyboard", KeyboardService(RecordingBackend()), autostart=False)
    runtime = ApplicationRuntime(app, config_sources=sources, services=services, context=list(context), needs_panel=needs_panel)
    previous = (app.styleSheet(), app.palette(), app.font())
    request.addfinalizer(lambda: (app.setStyleSheet(previous[0]), app.setPalette(previous[1]), app.setFont(previous[2])))
    request.addfinalizer(runtime._window_manager.close_all)
    with patch.object(app, "exec", return_value=0), patch.object(runtime._quit_controller, "install_signal_handlers"):
        runtime.start()
    return runtime


def _shown(runtime: ApplicationRuntime, window_id: str) -> bool:
    window = runtime._window_manager.get(window_id)
    return window is not None and window.isVisible()


class TestLookup:
    def test_the_user_comes_before_the_machine_and_the_machine_before_the_bundled(self, folders: tuple[Path, Path]) -> None:
        user, machine = folders
        assert [source.name for source in config_sources()] == [BUNDLED]

        machine_file = _write(machine, PAD % "Machine")
        assert [source.name for source in config_sources()] == [str(machine_file), BUNDLED]

        user_file = _write(user, PAD % "User")
        assert [source.name for source in config_sources()] == [str(user_file), str(machine_file), BUNDLED]

    def test_linux_folders(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr("sys.platform", "linux")
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        for value, expected in (("", tmp_path / ".config"), ("relative", tmp_path / ".config"), (str(tmp_path / "xdg"), tmp_path / "xdg")):
            monkeypatch.setenv("XDG_CONFIG_HOME", value)
            assert list(config_files._config_folders()) == [expected, Path("/etc")]

    def test_windows_folders(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr("sys.platform", "win32")
        monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
        monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "shared"))

        assert list(config_files._config_folders()) == [tmp_path / "roaming", tmp_path / "shared"]


class TestRunning:
    def test_a_users_file_replaces_the_keyboard(self, request: pytest.FixtureRequest, folders: tuple[Path, Path]) -> None:
        _write(folders[0], PAD % "User")
        _write(folders[1], PAD % "Machine")

        runtime = _runtime(request, config_sources())

        window = runtime._window_manager.get("pad")
        assert window is not None and window.isVisible()
        assert window.windowTitle() == "User"
        assert runtime._window_manager.get(default_profile.KEYBOARD) is None

    def test_a_file_may_change_one_part_of_the_bundled_keyboard(self, request: pytest.FixtureRequest, folders: tuple[Path, Path]) -> None:
        _write(folders[0], CHANGED)

        runtime = _runtime(request, config_sources())

        window = runtime._window_manager.get(default_profile.KEYBOARD)
        assert window is not None and window.isVisible()
        assert find_node(window, "key:AD01").text() == "'"  # type: ignore[attr-defined]
        assert find_node(window, "keyboard:theme-menu:choice:2").text() == "Forest"  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        ("broken", "problem"),
        [
            ("local = 1", "config.lua:1:"),
            ("return 12", "config must be a map"),
            ((PAD % "User").replace("show_on_start", "show_at_start"), "show_at_start"),
        ],
    )
    def test_a_file_that_cannot_be_used_gives_way_and_the_keyboard_says_why(
        self,
        request: pytest.FixtureRequest,
        folders: tuple[Path, Path],
        caplog: pytest.LogCaptureFixture,
        broken: str,
        problem: str,
    ) -> None:
        path = _write(folders[0], broken)

        with expect_logs(caplog, "ERROR", "axidev_osk.config_files"):
            runtime = _runtime(request, config_sources())

        assert _shown(runtime, default_profile.KEYBOARD)
        assert _shown(runtime, failures.NOTICE)
        notice = runtime._window_manager.get(failures.NOTICE)
        assert notice is not None
        message = find_node(notice, f"{failures.NOTICE}:message").text()  # type: ignore[attr-defined]
        assert str(path) in message
        assert problem in message
        assert f"{BUNDLED} runs instead" in message

    def test_something_unreadable_in_place_of_the_file_is_reported(
        self, request: pytest.FixtureRequest, folders: tuple[Path, Path], caplog: pytest.LogCaptureFixture
    ) -> None:
        (folders[0] / "config.lua").mkdir()

        with expect_logs(caplog, "ERROR", "axidev_osk.config_files"):
            runtime = _runtime(request, config_sources())

        assert _shown(runtime, default_profile.KEYBOARD)
        assert _shown(runtime, failures.NOTICE)

    def test_the_lock_screen_skips_a_config_that_has_nothing_to_show_there(
        self, request: pytest.FixtureRequest, folders: tuple[Path, Path], caplog: pytest.LogCaptureFixture
    ) -> None:
        _write(folders[0], PAD % "User")

        with expect_logs(caplog, "ERROR", "axidev_osk.config_files"):
            runtime = _runtime(request, config_sources(), ("lock",), needs_panel=True)

        assert _shown(runtime, default_profile.KEYBOARD)

    def test_a_broken_user_file_gives_way_to_the_machines(
        self, request: pytest.FixtureRequest, folders: tuple[Path, Path], caplog: pytest.LogCaptureFixture
    ) -> None:
        _write(folders[0], "error('no')")
        _write(folders[1], PAD % "Machine")

        with expect_logs(caplog, "ERROR", "axidev_osk.config_files"):
            runtime = _runtime(request, config_sources())

        window = runtime._window_manager.get("pad")
        assert window is not None and window.windowTitle() == "Machine"

    @pytest.mark.parametrize("context", ["login", "lock"])
    def test_login_and_lock_screens_show_the_keyboard_without_the_notice(
        self, request: pytest.FixtureRequest, folders: tuple[Path, Path], caplog: pytest.LogCaptureFixture, context: str
    ) -> None:
        _write(folders[1], "local = 1")

        with expect_logs(caplog, "ERROR", "axidev_osk.config_files"):
            runtime = _runtime(request, config_sources(), (context,))

        assert _shown(runtime, default_profile.KEYBOARD)
        assert not _shown(runtime, failures.NOTICE)


class TestCheckCommand:
    def _check(self, *arguments: object) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output):
            code = main(["check", *map(str, arguments)])
        return code, output.getvalue()

    def test_it_checks_the_file_it_is_given_or_the_one_the_keyboard_would_load(self, folders: tuple[Path, Path], tmp_path: Path) -> None:
        machine_file = _write(folders[1], PAD % "Machine")
        mine = _write(tmp_path, (PAD % "Mine").replace('"Enter"', '"enter"'))

        code, output = self._check()
        assert (code, output.splitlines()[0]) == (0, f"Checking {machine_file}")
        code, output = self._check(mine)
        assert (code, output.splitlines()[0]) == (1, f"Checking {mine}")
        assert "'enter'" in output

    def test_a_file_it_cannot_read_is_a_problem(self, tmp_path: Path) -> None:
        code, output = self._check(_write(tmp_path, "local = 1"))
        assert code == 1 and "config.lua:1:" in output

        code, output = self._check(tmp_path / "gone.lua")
        assert code == 1 and "gone.lua" in output


def test_the_configs_in_the_readme_work(tmp_path: Path, subtests: pytest.Subtests) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    examples = re.findall(r"```lua\n(.*?)```", readme, flags=re.DOTALL)

    assert len(examples) == 2
    for number, example in enumerate(examples):
        with subtests.test(number=number):
            report = check_source(config_files.file_source(_write(tmp_path, example)))
            assert report.problems == ()


def test_the_bundled_config_is_a_lua_file_like_any_other() -> None:
    config: Any = config_files.bundled_source().load()

    assert sorted(config["profiles"]) == ["default", "social", "wheel"]
