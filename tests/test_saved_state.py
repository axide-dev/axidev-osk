from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from axidev_osk.config.variables import VariableError, decode_state
from axidev_osk.runtime.app_messages import profile_switch, secure_input_panel_prepare, window_show
from axidev_osk.runtime.application import ApplicationRuntime
from axidev_osk.runtime.profile_runtime import state_add, state_append, state_set
from axidev_osk.runtime.registries import ServiceRegistry
from axidev_osk.services.keyboard import KeyboardService
from axidev_osk.services.saved_state import SavedStateService
from lua_modules import axidev_osk, build_default_config, default_profile
from support import RecordingBackend, config_source, expect_logs, find_node, qt_app, wait_until

KEYBOARD = default_profile.KEYBOARD


def _root() -> dict[str, Any]:
    """Two profiles that each save a list of their own; only ``a`` can run on the lock screen."""

    def profile(panel: bool) -> dict[str, Any]:
        return axidev_osk.profile(
            windows=[axidev_osk.window(id="pad", title="Pad", content=axidev_osk.box(id="root"))],
            state={"own": axidev_osk.var(axidev_osk.list_of("string"), saved=True)},
            attachments=[axidev_osk.secure_input_panel(id="panel", window="pad")] if panel else [],
        )

    return axidev_osk.config(
        active_profile="a",
        save_profile=True,
        state={
            "shown": {"name": axidev_osk.var("string", "us", saved=True), "size": axidev_osk.var("integer", 1, saved=True)},
            "forgotten": axidev_osk.var("integer", 0),
        },
        profiles={"a": profile(True), "b": profile(False)},
    )


class App:
    """The real application runtime over one state file, without the Qt event loop or signal handlers."""

    def __init__(self, request: pytest.FixtureRequest, path: Path, root: dict[str, Any] | None = None, **options: bool) -> None:
        app = qt_app()
        look = (app.styleSheet(), app.palette(), app.font())
        request.addfinalizer(lambda: (app.setStyleSheet(look[0]), app.setPalette(look[1]), app.setFont(look[2])))
        services = ServiceRegistry()
        services.register("keyboard", KeyboardService(RecordingBackend()), autostart=False)
        self.runtime = ApplicationRuntime(
            app,
            config_sources=[config_source(root or _root())],
            services=services,
            show_startup_windows=False,
            saved_state=SavedStateService(path),
            **options,
        )
        with patch.object(app, "exec", return_value=0), patch.object(self.runtime._quit_controller, "install_signal_handlers"):
            self.runtime.start()
        self.send = self.runtime.engine.dispatcher.dispatch

    def state(self, *path: str) -> object:
        return self.runtime.engine.profile.state.get(path)

    def quit(self) -> None:
        with patch.object(qt_app(), "exit"):
            self.runtime._quit_controller.shutdown()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "missing" / "state.json"


def test_the_bundled_keyboard_starts_again_with_its_settings_and_last_profile(request: pytest.FixtureRequest, path: Path) -> None:
    first = App(request, path, build_default_config())
    first.send(
        state_set("settings.layout", "dvorak"),
        state_set("settings.opacity", 0.5),
        state_set("settings.dwell.enabled", True),
        profile_switch("wheel"),
    )
    first.quit()

    second = App(request, path, build_default_config())

    assert second.state("app", "profile") == "wheel"
    assert second.state("settings", "layout") == "dvorak"
    assert second.state("settings", "opacity") == 0.5
    assert second.state("settings", "dwell", "enabled") is True
    second.quit()


def test_only_saved_variables_come_back_and_each_profile_has_its_own(request: pytest.FixtureRequest, path: Path) -> None:
    first = App(request, path)
    first.send(state_add("shown.size", 2), state_set("forgotten", 5), state_append("own", "from a"), profile_switch("b"))
    assert first.state("own") == []
    first.send(state_append("own", "from b"), profile_switch("a"))
    assert first.state("own") == ["from a"]
    first.quit()

    second = App(request, path)

    assert (second.state("shown", "size"), second.state("forgotten"), second.state("own")) == (3, 0, ["from a"])
    second.send(profile_switch("b"))
    assert second.state("own") == ["from b"]
    second.quit()


def test_a_change_is_written_while_the_app_still_runs(request: pytest.FixtureRequest, path: Path) -> None:
    app = App(request, path)
    app.send(state_set("shown.name", "fr"))

    wait_until(path.exists)

    assert json.loads(path.read_text(encoding="utf-8"))["shared"] == {"shown": {"name": "fr"}}
    app.quit()


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b'{"shared": {"shown"',
        b"\xff\xfe",
        b"[]",
        b'{"profile": 3, "shared": [], "profiles": {"a": 1}}',
        b'{"profile": "gone", "shared": {"shown": {"name": 4}}, "profiles": {"a": {"own": [1]}}}',
    ],
)
def test_a_damaged_file_or_value_gives_the_defaults(
    request: pytest.FixtureRequest, path: Path, content: bytes
) -> None:
    path.parent.mkdir()
    path.write_bytes(content)

    app = App(request, path)

    assert (app.state("app", "profile"), app.state("shown", "name"), app.state("own")) == ("a", "us", [])
    app.send(state_set("shown.name", "fr"))
    app.quit()
    assert App(request, path).state("shown", "name") == "fr"


def test_one_value_that_no_longer_fits_does_not_lose_the_others(
    request: pytest.FixtureRequest, path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path.parent.mkdir()
    path.write_text('{"shared": {"shown": {"name": 4, "size": 9}}}', encoding="utf-8")

    with expect_logs(caplog, "WARNING") as logs:
        app = App(request, path)

    assert (app.state("shown", "name"), app.state("shown", "size")) == ("us", 9)
    assert logs == ["Ignoring a saved value: shown.name must be a string, got int"]
    app.quit()


def test_a_saved_layout_the_keyboard_no_longer_has_shows_us_legends(
    request: pytest.FixtureRequest, path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path.parent.mkdir()
    path.write_text('{"shared": {"settings": {"layout": "gone"}}}', encoding="utf-8")
    app = App(request, path, build_default_config())

    app.send(window_show(KEYBOARD))

    window = app.runtime._window_manager.get(KEYBOARD)
    assert window is not None
    assert find_node(window, "key:AD01").text() == "q"  # type: ignore[attr-defined]
    assert [record.message for record in caplog.records if record.levelname == "ERROR"] == []
    app.quit()


def test_two_running_keyboards_keep_each_others_changes(request: pytest.FixtureRequest, path: Path) -> None:
    desktop, lock_screen = App(request, path), App(request, path)
    desktop.send(state_set("shown.name", "fr"))
    lock_screen.send(state_set("shown.size", 7))
    desktop.quit()
    lock_screen.quit()

    assert App(request, path).state("shown") == {"name": "fr", "size": 7}


def test_a_file_that_cannot_be_written_leaves_the_keyboard_running(
    request: pytest.FixtureRequest, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")
    app = App(request, tmp_path / "file" / "state.json")

    with expect_logs(caplog, "WARNING", "axidev_osk.services.saved_state"):
        app.send(state_set("shown.name", "fr"))
        app.quit()

    assert app.state("shown", "name") == "fr"


def test_the_lock_screen_never_starts_a_last_profile_without_a_panel(request: pytest.FixtureRequest, path: Path) -> None:
    desktop = App(request, path)
    desktop.send(profile_switch("b"))
    desktop.quit()

    lock_screen = App(request, path, needs_panel=True)
    lock_screen.send(secure_input_panel_prepare())

    assert lock_screen.state("app", "profile") == "a"
    assert lock_screen.state("windows", "pad", "visible") is True
    lock_screen.quit()


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ({"var": "integer", "default": 1, "saved": "yes"}, "test.a.saved must be a boolean"),
        (
            {"var": {"record": {"b": {"var": "integer", "default": 1, "saved": True}}}},
            "test.a.var.record.b.saved cannot be set on a field",
        ),
    ],
)
def test_a_malformed_saved_mark_names_its_config_path(declaration: object, message: str) -> None:
    with pytest.raises(VariableError, match=message):
        decode_state({"a": declaration}, "test")
