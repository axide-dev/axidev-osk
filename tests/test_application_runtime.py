from __future__ import annotations

from typing import Any
from unittest.mock import Mock, call, patch

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QStyleFactory

from axidev_osk.app import _set_application_icon
from axidev_osk.messages import DataMap, MessageResult, RuntimeAction, RuntimeEvent
from axidev_osk.nodes import BUTTON_RELEASED
from axidev_osk.runtime.app_messages import (
    APP_ACTION_DECODERS,
    APP_QUIT_REQUESTED,
    LINUX_OPEN_PERMISSION_SETUP,
    LINUX_PERMISSION_SETUP_OPENED,
    QuitReason,
    app_activated,
    app_quit,
    pointer_motion_observed,
    profile_switch,
    secure_input_panel_prepare,
    secure_input_panel_release,
    window_close,
    window_close_requested,
    window_drag_ended,
    window_drag_started,
    window_hide,
    window_show,
)
from axidev_osk.runtime.application import ApplicationRuntime
from axidev_osk.runtime.dispatcher import ACTION_FAILED, ActionFailedArguments, Dispatcher
from axidev_osk.runtime.engine import build_engine
from axidev_osk.runtime.engine_messages import WINDOW_STATE_CHANGED, keyboard_down, keyboard_reset
from axidev_osk.runtime.profile_runtime import state_set
from axidev_osk.runtime.registries import ServiceRegistry
from axidev_osk.services.keyboard import KeyboardService
from axidev_osk.windows.builder import build_profile_window
from lua_modules import axidev_osk, build_default_config
from support import RecordingBackend, config_source, expect_logs, has_pending, nodes_by_id, qt_app

_KEYBOARD_WINDOW = "keyboard"


def _runtime_without_platform_services(
    root_config: dict[str, Any] | None = None,
    **options: Any,
) -> ApplicationRuntime:
    services = ServiceRegistry()
    services.register("keyboard", KeyboardService(RecordingBackend()), autostart=False)
    return ApplicationRuntime(
        qt_app(),
        config_sources=[config_source(root_config if root_config is not None else build_default_config())],
        services=services,
        **{"show_startup_windows": False, **options},
    )


def _start(request: pytest.FixtureRequest, runtime: ApplicationRuntime) -> None:
    """Run ``ApplicationRuntime.start`` without the Qt event loop or OS signal handlers.

    The app's stylesheet, palette, and font are restored when the test ends.
    """

    app = qt_app()
    previous = (app.styleSheet(), app.palette(), app.font())
    request.addfinalizer(lambda: (app.setStyleSheet(previous[0]), app.setPalette(previous[1]), app.setFont(previous[2])))
    with (
        patch.object(app, "exec", return_value=0),
        patch.object(runtime._quit_controller, "install_signal_handlers"),
    ):
        runtime.start()


def _bare_root(on: dict[str, Any] | None = None) -> dict[str, Any]:
    return axidev_osk.config(
        active_profile="p",
        profiles={
            "p": axidev_osk.profile(
                windows=[axidev_osk.window(id="pad", title="pad", content=axidev_osk.box(id="pad:root"))],
                on=on,
            )
        },
    )


def _record_failures(runtime: ApplicationRuntime) -> list[ActionFailedArguments]:
    failures: list[ActionFailedArguments] = []

    def record(event: ActionFailedArguments) -> list[object]:
        failures.append(event)
        return []

    runtime.engine.dispatcher.add_event_handler(ACTION_FAILED, record)
    return failures


def _record_raw_events(runtime: ApplicationRuntime, name: str) -> list[DataMap]:
    events: list[DataMap] = []

    def record(arguments: DataMap) -> MessageResult:
        events.append(arguments)
        return []

    runtime.engine.dispatcher.add_raw_event_handler(name, record)
    return events


class TestAppActionTable:
    def test_the_app_registers_exactly_the_shared_table_of_app_actions_with_its_decoders(self) -> None:
        dispatcher = _runtime_without_platform_services().engine.dispatcher
        engine_only = Dispatcher()
        build_engine(engine_only, keyboard=KeyboardService(RecordingBackend()), processes=Mock())

        assert dispatcher.action_names() - engine_only.action_names() == set(APP_ACTION_DECODERS)
        for name, decoder in APP_ACTION_DECODERS.items():
            assert dispatcher.action_decoder(name) is decoder, name


class TestApplicationRuntimePointerDrag:
    def test_compositor_pointer_motion_moves_only_active_drag(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services()
        _start(request, runtime)
        window = Mock()
        window.isVisible.return_value = True
        window.winId.return_value = 123
        dispatcher = runtime.engine.dispatcher

        with (
            patch.object(runtime._window_manager, "get", return_value=window),
            patch.object(runtime._window_manager, "move_by") as move_by,
        ):
            dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
            dispatcher.dispatch(pointer_motion_observed(4.25, -5.5))
            dispatcher.dispatch(pointer_motion_observed(5.75, 7.5))
            dispatcher.dispatch(window_drag_ended(_KEYBOARD_WINDOW))
            dispatcher.dispatch(pointer_motion_observed(10, 10))

        assert move_by.call_args_list == [call(_KEYBOARD_WINDOW, 4, -5), call(_KEYBOARD_WINDOW, 6, 7)]

    def test_pointer_motion_moves_before_committing_current_surface(self, request: pytest.FixtureRequest) -> None:
        runtime, service, window = self._runtime_with_pointer_service(request)
        calls: list[object] = []
        runtime._window_manager.get = Mock(return_value=window)
        runtime._window_manager.move_by = Mock(side_effect=lambda *args: calls.append(("move", args)))
        service.commit_surface.side_effect = lambda surface: calls.append(("commit", surface))

        runtime.engine.dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
        runtime.engine.dispatcher.dispatch(pointer_motion_observed(4, 5))

        assert calls == [("move", (_KEYBOARD_WINDOW, 4, 5)), ("commit", 123)]

    def test_pointer_motion_cancels_drag_when_window_is_no_longer_live(self, request: pytest.FixtureRequest) -> None:
        runtime, service, window = self._runtime_with_pointer_service(request)
        runtime._window_manager.get = Mock(return_value=window)

        runtime.engine.dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
        runtime._window_manager.get = Mock(return_value=None)
        runtime.engine.dispatcher.dispatch(pointer_motion_observed(4, 5))

        assert runtime._pointer_drag.window_id is None
        service.end_drag.assert_called_once_with()
        service.commit_surface.assert_not_called()

    def test_a_failing_move_is_reported_and_the_drag_continues_until_released(self, request: pytest.FixtureRequest) -> None:
        runtime, service, window = self._runtime_with_pointer_service(request)
        failures = _record_failures(runtime)
        runtime._window_manager.get = Mock(return_value=window)
        runtime._window_manager.move_by = Mock(side_effect=RuntimeError("move failed"))

        runtime.engine.dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
        runtime.engine.dispatcher.dispatch(pointer_motion_observed(4, 5))

        assert [failure.message for failure in failures] == ["move failed"]
        assert runtime._pointer_drag.window_id == _KEYBOARD_WINDOW
        service.end_drag.assert_not_called()
        runtime.engine.dispatcher.dispatch(window_drag_ended(_KEYBOARD_WINDOW))
        assert runtime._pointer_drag.window_id is None
        service.end_drag.assert_called_once_with()
        service.commit_surface.assert_not_called()

    def test_a_failing_surface_lookup_is_reported_and_the_drag_continues(self, request: pytest.FixtureRequest) -> None:
        runtime, service, window = self._runtime_with_pointer_service(request)
        failures = _record_failures(runtime)
        runtime._window_manager.get = Mock(return_value=window)
        runtime._window_manager.move_by = Mock()
        window.winId.side_effect = RuntimeError("surface failed")

        runtime.engine.dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
        runtime.engine.dispatcher.dispatch(pointer_motion_observed(4, 5))

        assert [failure.message for failure in failures] == ["surface failed"]
        assert runtime._pointer_drag.window_id == _KEYBOARD_WINDOW
        service.end_drag.assert_not_called()
        service.commit_surface.assert_not_called()

    def test_a_failing_commit_is_reported_and_the_drag_continues(self, request: pytest.FixtureRequest) -> None:
        runtime, service, window = self._runtime_with_pointer_service(request)
        failures = _record_failures(runtime)
        runtime._window_manager.get = Mock(return_value=window)
        runtime._window_manager.move_by = Mock()
        service.commit_surface.side_effect = RuntimeError("commit failed")

        runtime.engine.dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
        runtime.engine.dispatcher.dispatch(pointer_motion_observed(4, 5))

        assert [failure.message for failure in failures] == ["commit failed"]
        assert runtime._pointer_drag.window_id == _KEYBOARD_WINDOW
        service.end_drag.assert_not_called()

    def test_a_window_that_reports_its_own_deltas_collects_no_pointer_motion(self, request: pytest.FixtureRequest) -> None:
        runtime, service, window = self._runtime_with_pointer_service(request)
        window.uses_runtime_drag_motion = False
        runtime._window_manager.get = Mock(return_value=window)

        runtime.engine.dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))

        assert runtime._pointer_drag.window_id is None
        service.begin_drag.assert_not_called()

    def test_drag_end_stops_compositor_pointer_movement(self) -> None:
        runtime = _runtime_without_platform_services()
        dispatcher = runtime.engine.dispatcher

        with patch.object(runtime._window_manager, "move_by") as move_by:
            dispatcher.dispatch(window_drag_started(_KEYBOARD_WINDOW, "left"))
            dispatcher.dispatch(window_drag_ended(_KEYBOARD_WINDOW))
            dispatcher.dispatch(pointer_motion_observed(4, 5))

        move_by.assert_not_called()

    def _runtime_with_pointer_service(self, request: pytest.FixtureRequest) -> tuple[ApplicationRuntime, Mock, Mock]:
        service = Mock()
        services = ServiceRegistry()
        services.register("keyboard", KeyboardService(RecordingBackend()), autostart=False)
        services.register("wayland_relative_pointer", service, autostart=False)
        runtime = ApplicationRuntime(
            qt_app(), config_sources=[config_source(build_default_config())], services=services, show_startup_windows=False
        )
        _start(request, runtime)
        window = Mock()
        window.isVisible.return_value = True
        window.winId.return_value = 123
        return runtime, service, window


class TestApplicationRuntimeProfile:
    def test_application_icon_loads_from_packaged_assets(self) -> None:
        app = qt_app()

        _set_application_icon(app)

        assert not app.windowIcon().isNull()

    def test_app_activated_reaches_profile_callbacks(self, request: pytest.FixtureRequest) -> None:
        seen: list[DataMap] = []

        def on_activated(ctx: Any, event: DataMap) -> list[dict[str, Any]]:
            del ctx
            seen.append(event)
            return []

        runtime = _runtime_without_platform_services(_bare_root({"app.activated": on_activated}))
        _start(request, runtime)

        runtime.engine.dispatcher.dispatch(app_activated())

        assert seen == [{}]

    def test_open_permission_setup_reports_launcher_result(self, subtests: pytest.Subtests) -> None:
        for opened in (True, False):
            with subtests.test(opened=opened):
                runtime = _runtime_without_platform_services()
                events = _record_raw_events(runtime, LINUX_PERMISSION_SETUP_OPENED)

                with patch(
                    "axidev_osk.runtime.application.open_permission_setup_terminal",
                    return_value=opened,
                ) as launcher:
                    runtime.engine.dispatcher.dispatch(RuntimeAction(LINUX_OPEN_PERMISSION_SETUP, {}))

                launcher.assert_called_once_with()
                assert events == [{"opened": opened}]


class TestApplicationRuntimeQuit:
    def test_confirmed_quit_asks_profile_without_shutting_down(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services()
        _start(request, runtime)
        requests = _record_raw_events(runtime, APP_QUIT_REQUESTED)

        with (
            patch.object(runtime._window_manager, "show"),
            patch.object(qt_app(), "exit") as exit_app,
        ):
            runtime._quit_controller.request_quit(QuitReason.SIGNAL)

        assert requests == [{"reason": "signal"}]
        exit_app.assert_not_called()

    def test_default_profile_shows_quit_prompt_on_quit_request(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services()
        _start(request, runtime)

        with (
            patch.object(runtime._window_manager, "show") as show,
            patch.object(qt_app(), "exit") as exit_app,
        ):
            runtime._quit_controller.request_quit(QuitReason.SIGNAL)

        show.assert_called_once_with("quit-prompt")
        exit_app.assert_not_called()

    def test_closing_a_prompt_while_the_keyboard_is_hidden_only_hides_the_prompt(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services()
        _start(request, runtime)
        request.addfinalizer(runtime._window_manager.close_all)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(window_show("quit-prompt"))

        with patch.object(qt_app(), "exit") as exit_app:
            dispatcher.dispatch(window_close_requested("quit-prompt"))
            qt_app().processEvents()

        prompt = runtime._window_manager.get("quit-prompt")
        assert not (prompt is not None and prompt.isVisible())
        exit_app.assert_not_called()

    def test_default_profile_shows_quit_prompt_when_keyboard_close_is_requested(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services()
        _start(request, runtime)

        with (
            patch.object(runtime._window_manager, "show") as show,
            patch.object(runtime._window_manager, "close") as close,
            patch.object(qt_app(), "exit") as exit_app,
        ):
            runtime.engine.dispatcher.dispatch(window_close_requested(_KEYBOARD_WINDOW))

        show.assert_called_once_with("quit-prompt")
        close.assert_not_called()
        exit_app.assert_not_called()

    def test_the_profile_dropdown_switches_to_the_social_keyboard_and_back(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(show_startup_windows=True)
        _start(request, runtime)
        request.addfinalizer(runtime._window_manager.close_all)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(state_set("settings.opacity", 0.6))

        def pick(choice: int) -> None:
            for node in ("keyboard:strip:toggle", "keyboard:profile-menu", f"keyboard:profile-menu:choice:{choice}"):
                dispatcher.dispatch(RuntimeEvent(BUTTON_RELEASED, {"node": node, "button": "left"}))

        pick(1)
        social = runtime._window_manager.get(_KEYBOARD_WINDOW)
        assert social is not None
        assert social.isVisible()
        assert sorted(node for node in nodes_by_id(social) if node.startswith("key:")) == ["key:Down", "key:K", "key:L", "key:Up"]
        assert social.windowOpacity() == pytest.approx(0.6, abs=0.005)

        pick(0)
        keyboard = runtime._window_manager.get(_KEYBOARD_WINDOW)
        assert keyboard is not None
        assert "keyboard-grid" in nodes_by_id(keyboard)
        assert runtime.engine.profile.state.get(("app", "profile")) == "default"

    def test_the_system_look_is_known_before_the_profile_starts(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services()
        _start(request, runtime)

        assert runtime.engine.profile.state.get(("system", "styles")) == QStyleFactory.keys()
        assert runtime.engine.profile.state.get(("system", "palette")) == runtime._theme.system.colors()

    def test_the_theme_follows_the_state_it_reads(self, request: pytest.FixtureRequest) -> None:
        root = axidev_osk.config(
            active_profile="p",
            profiles={
                "p": axidev_osk.profile(
                    state={"dark": axidev_osk.var("boolean", False)},
                    theme={"qss": lambda s: "QWidget { color: white; }" if s.dark else "QWidget { color: black; }"},
                    windows=[axidev_osk.window(id="pad", title="pad", content=axidev_osk.box(id="pad:root"))],
                )
            },
        )
        runtime = _runtime_without_platform_services(root)
        _start(request, runtime)
        assert qt_app().styleSheet() == "QWidget { color: black; }"

        runtime.engine.dispatcher.dispatch(state_set("dark", True))

        assert qt_app().styleSheet() == "QWidget { color: white; }"

    def test_quit_action_shuts_down_with_exit_code(self) -> None:
        runtime = _runtime_without_platform_services()
        callback = Mock()
        runtime._quit_controller.register_quit_callback(callback)

        with patch.object(qt_app(), "exit") as exit_app:
            runtime.engine.dispatcher.dispatch(app_quit(3))

        callback.assert_called_once_with()
        exit_app.assert_called_once_with(3)

    def test_profile_without_quit_handlers_quits_on_request(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(_bare_root())
        _start(request, runtime)

        with patch.object(qt_app(), "exit") as exit_app:
            runtime._quit_controller.request_quit(QuitReason.SIGNAL)

        exit_app.assert_called_once_with(0)

    def test_profile_without_close_handler_quits_on_window_close_request(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(_bare_root())
        _start(request, runtime)

        with patch.object(qt_app(), "exit") as exit_app:
            runtime.engine.dispatcher.dispatch(window_close_requested("pad"))

        exit_app.assert_called_once_with(0)

    def test_closing_the_last_window_asks_the_profile_with_its_reason(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(
            _bare_root({"app.quit_requested": lambda ctx, event: []})
        )
        _start(request, runtime)
        requests = _record_raw_events(runtime, APP_QUIT_REQUESTED)

        with patch.object(qt_app(), "exit") as exit_app:
            runtime.engine.dispatcher.dispatch(window_close_requested("pad"))

        assert requests == [{"reason": "window_closed"}]
        exit_app.assert_not_called()

    def test_shutdown_stops_the_profile_before_teardown_events(self, request: pytest.FixtureRequest) -> None:
        resets: list[DataMap] = []
        runtime = _runtime_without_platform_services(
            _bare_root({"keyboard.reset": lambda ctx, event: resets.append(event) or []})
        )
        _start(request, runtime)
        runtime.engine.dispatcher.dispatch(keyboard_reset())
        assert len(resets) == 1

        with patch.object(qt_app(), "exit") as exit_app:
            runtime._quit_controller.shutdown()

        assert len(resets) == 1
        exit_app.assert_called_once_with(0)

    def test_quitting_waits_for_queued_work_and_nothing_runs_after_shutdown(self, request: pytest.FixtureRequest) -> None:
        reopened: list[DataMap] = []

        def reopen(ctx: Any, event: DataMap) -> list[dict[str, Any]]:
            del ctx
            reopened.append(event)
            return [axidev_osk.window.show("pad")]

        runtime = _runtime_without_platform_services(_bare_root({"window.close_requested": reopen}))
        _start(request, runtime)
        request.addfinalizer(runtime._window_manager.close_all)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(window_show("pad"))

        with patch.object(qt_app(), "exit") as exit_app:
            dispatcher.dispatch(window_close_requested("pad"))
            dispatcher.dispatch(window_show("pad"))

        exit_app.assert_called_once_with(0)
        assert len(reopened) == 1
        assert runtime._window_manager.all_windows() == []
        assert not has_pending(dispatcher)

    def test_profile_without_close_handler_closes_only_that_window_while_another_is_visible(self, request: pytest.FixtureRequest) -> None:
        root = axidev_osk.config(
            active_profile="p",
            profiles={
                "p": axidev_osk.profile(
                    windows=[
                        axidev_osk.window(id="pad", title="pad", content=axidev_osk.box(id="pad:root")),
                        axidev_osk.window(id="tool", title="tool", content=axidev_osk.box(id="tool:root")),
                    ]
                )
            },
        )
        runtime = _runtime_without_platform_services(root)
        _start(request, runtime)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(window_show("pad"))
        dispatcher.dispatch(window_show("tool"))
        request.addfinalizer(runtime._window_manager.close_all)
        tool = runtime._window_manager.get("tool")

        with patch.object(qt_app(), "exit") as exit_app:
            dispatcher.dispatch(window_close_requested("tool"))

        exit_app.assert_not_called()
        assert runtime._window_manager.get("tool") is None
        assert not tool.isVisible()
        assert runtime._window_manager.get("pad").isVisible()

    def test_window_close_action_closes_the_window_and_show_rebuilds_one(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(_bare_root())
        _start(request, runtime)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(window_show("pad"))
        first = runtime._window_manager.get("pad")

        dispatcher.dispatch(window_close("pad"))
        assert not first.isVisible()
        assert runtime._window_manager.get("pad") is None

        dispatcher.dispatch(window_show("pad"))
        request.addfinalizer(runtime._window_manager.close_all)
        second = runtime._window_manager.get("pad")
        assert second is not first
        assert second.isVisible()

    def test_every_window_action_reports_an_unknown_window(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(_bare_root())
        _start(request, runtime)
        failures = _record_failures(runtime)
        actions = [
            axidev_osk.window.show("typo"),
            axidev_osk.window.hide("typo"),
            axidev_osk.window.close("typo"),
            axidev_osk.window.move_by("typo", 1, 1),
            axidev_osk.window.move_to("typo", 1, 1),
            axidev_osk.window.resize_by("typo", 1, 1),
            axidev_osk.window.resize_to("typo", 100, 100),
        ]

        for action in actions:
            runtime.engine.dispatcher.dispatch(RuntimeAction(action["action"], action["arguments"]))

        assert (
            [(failure.action, failure.message) for failure in failures]
            == [(action["action"], "No window named 'typo' in the active profile") for action in actions]
        )

    def test_window_actions_on_a_defined_window_that_is_not_built_do_nothing(self, request: pytest.FixtureRequest) -> None:
        runtime = _runtime_without_platform_services(_bare_root())
        _start(request, runtime)
        failures = _record_failures(runtime)

        for action in (axidev_osk.window.hide("pad"), axidev_osk.window.close("pad")):
            runtime.engine.dispatcher.dispatch(RuntimeAction(action["action"], action["arguments"]))

        assert failures == []
        assert runtime._window_manager.all_windows() == []


def _switch_root(
    on_go: Any, *, extra: dict[str, dict[str, Any]] | None = None, panels: tuple[str, ...] = (), keep_position: bool = True
) -> dict[str, Any]:
    """Two profiles, ``a`` and ``b``, each showing a ``pad`` window and recording ``app.activated``.

    The profiles named in ``panels`` put their lock-screen panel on ``pad``.
    """

    def profile(name: str, children: list[dict[str, Any]]) -> dict[str, Any]:
        return axidev_osk.profile(
            state={"count": axidev_osk.var("integer", 0), "activated": axidev_osk.var(axidev_osk.list_of("string"))},
            windows=[
                axidev_osk.window(
                    id="pad",
                    title=name,
                    show_on_start=True,
                    keep_position=keep_position,
                    content=axidev_osk.box(id=f"{name}:root", children=children),
                )
            ],
            attachments=[axidev_osk.secure_input_panel(id="panel", window="pad")] if name in panels else [],
            on={"app.activated": lambda ctx, event: [axidev_osk.state.set("activated", [*ctx.state.activated, name])]},
        )

    return axidev_osk.config(
        active_profile="a",
        state={"kept": axidev_osk.var("integer", 0)},
        profiles={
            "a": profile("a", [axidev_osk.button(id="a:go", on_release=on_go)]),
            "b": profile("b", [axidev_osk.button(id="b:only")]),
            **(extra or {}),
        },
    )


def _profile_c() -> dict[str, Any]:
    """A profile that records the ``visible`` value of every ``window.state_changed`` it hears."""

    return axidev_osk.profile(
        state={"seen": axidev_osk.var(axidev_osk.list_of("boolean"))},
        windows=[axidev_osk.window(id="pad", title="c", show_on_start=True, content=axidev_osk.box(id="c:root"))],
        on={"window.state_changed": lambda ctx, event: [axidev_osk.state.set("seen", [*ctx.state.seen, event["visible"]])]},
    )


class TestProfileSwitch:
    def _runtime(self, request: pytest.FixtureRequest, root: dict[str, Any], *, show_startup_windows: bool = True) -> ApplicationRuntime:
        self.backend = RecordingBackend()
        services = ServiceRegistry()
        services.register("keyboard", KeyboardService(self.backend), autostart=False)
        runtime = ApplicationRuntime(
            qt_app(),
            config_sources=[config_source(root)],
            services=services,
            show_startup_windows=show_startup_windows,
            context=["login", "theme=dark"],
        )
        _start(request, runtime)
        request.addfinalizer(runtime._window_manager.close_all)
        return runtime

    def _state(self, runtime: ApplicationRuntime, *path: str) -> object:
        return runtime.engine.profile.state.get(path)

    def _release(self, runtime: ApplicationRuntime, node: str) -> None:
        runtime.engine.dispatcher.dispatch(RuntimeEvent(BUTTON_RELEASED, {"node": node, "button": "left"}))

    def test_a_switch_waits_for_queued_work_then_runs_the_other_profile(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(
            request,
            _switch_root(lambda ctx, event: [axidev_osk.state.set("kept", 7), axidev_osk.profile.switch("b"), axidev_osk.state.set("count", 5)])
        )
        old_window = runtime._window_manager.get("pad")
        assert old_window is not None

        self._release(runtime, "a:go")

        assert self._state(runtime, "app") == {"profile": "b", "profiles": ["a", "b"], "context": ["login", "theme=dark"]}
        assert self._state(runtime, "count") == 0
        assert self._state(runtime, "kept") == 7
        new_window = runtime._window_manager.get("pad")
        assert new_window is not None
        assert new_window is not old_window
        assert not old_window.isVisible()
        assert new_window.isVisible()
        assert "b:only" in nodes_by_id(new_window)
        runtime.engine.dispatcher.dispatch(app_activated())
        assert self._state(runtime, "activated") == ["b"]

    def test_a_window_with_the_same_id_keeps_its_position(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("b")]))
        window = runtime._window_manager.get("pad")
        assert window is not None
        window.move(120, 80)

        self._release(runtime, "a:go")

        moved = runtime._window_manager.get("pad")
        assert moved is not None
        assert (moved.x(), moved.y()) == (120, 80)

    def test_a_window_without_keep_position_starts_where_it_is_built(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("b")], keep_position=False))
        window = runtime._window_manager.get("pad")
        assert window is not None
        built_at = (window.x(), window.y())
        window.move(120, 80)

        self._release(runtime, "a:go")

        moved = runtime._window_manager.get("pad")
        assert moved is not None
        assert (moved.x(), moved.y()) == built_at

    def test_a_profile_that_fails_to_build_brings_the_previous_one_back(self, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture) -> None:
        broken = axidev_osk.profile(
            windows=[axidev_osk.window(id="pad", title="broken", show_on_start=True, content=axidev_osk.box(id="broken:root"))],
        )
        runtime = self._runtime(
            request,
            _switch_root(lambda ctx, event: [axidev_osk.profile.switch("broken")], extra={"broken": broken})
        )
        failures = _record_failures(runtime)

        def build(config: Any, *args: Any, **kwargs: Any) -> Any:
            if config.values.initial.title == "broken":
                raise RuntimeError("the window cannot be built")
            return build_profile_window(config, *args, **kwargs)

        with patch("axidev_osk.runtime.application.build_profile_window", side_effect=build), expect_logs(caplog, "ERROR"):
            self._release(runtime, "a:go")

        assert [(failure.action, failure.message) for failure in failures] == [("profile.start", "the window cannot be built")]
        assert self._state(runtime, "app", "profile") == "a"
        window = runtime._window_manager.get("pad")
        assert window is not None
        assert window.isVisible()
        assert "a:go" in nodes_by_id(window)
        runtime.engine.dispatcher.dispatch(app_activated())
        assert self._state(runtime, "activated") == ["a"]

    def test_a_failed_rollback_quits_instead_of_running_without_a_profile(self, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("b")]))
        shutdown = Mock()
        runtime._quit_controller.shutdown = shutdown

        with (
            patch("axidev_osk.runtime.application.build_profile_window", side_effect=RuntimeError("no window")),
            expect_logs(caplog, "ERROR") as logs,
        ):
            self._release(runtime, "a:go")

        shutdown.assert_called_once_with(1)
        assert "Profile a could not start again after b failed (no window); quitting" in "\n".join(logs)

    def test_a_switch_releases_held_keys(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("b")]))
        runtime.engine.dispatcher.dispatch(keyboard_down("A"))

        self._release(runtime, "a:go")

        assert self.backend.sent[-1] == ("up", "A")
        assert self._state(runtime, "app", "profile") == "b"

    def test_the_last_of_several_queued_switches_wins(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [], extra={"c": _profile_c()}))

        runtime.engine.dispatcher.dispatch(profile_switch("b"), profile_switch("c"))

        assert self._state(runtime, "app", "profile") == "c"
        window = runtime._window_manager.get("pad")
        assert window is not None
        assert "c:root" in nodes_by_id(window)

    def test_the_new_profile_hears_nothing_from_the_old_windows(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("c")], extra={"c": _profile_c()}))

        self._release(runtime, "a:go")

        assert self._state(runtime, "app", "profile") == "c"
        # Only the new window's own reports while it is built and shown; the
        # old window's closing reports ran before c started.
        assert self._state(runtime, "seen") == [False, False, True]

    def test_a_window_shown_between_two_profiles_fails_instead_of_building_an_old_window(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("c")], extra={"c": _profile_c()}))
        failures = _record_failures(runtime)
        shown: list[str] = []

        def show_once(event: DataMap) -> MessageResult:
            if shown or runtime._switching_to is None:
                return []
            shown.append(str(event["window"]))
            return [window_show("pad")]

        runtime.engine.dispatcher.add_raw_event_handler(WINDOW_STATE_CHANGED, show_once)
        self._release(runtime, "a:go")

        assert shown == ["pad"]
        assert [failure.message for failure in failures] == ["No window named 'pad' in the active profile"]
        window = runtime._window_manager.get("pad")
        assert window is not None
        assert "c:root" in nodes_by_id(window)
        assert "a:go" not in nodes_by_id(window)

    def test_a_quit_queued_after_a_switch_still_exits(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: []))

        with patch.object(qt_app(), "exit") as exit_app:
            runtime.engine.dispatcher.dispatch(profile_switch("b"), app_quit())

        exit_app.assert_called_once_with(0)
        assert [window for window in runtime._window_manager.all_windows() if window.isVisible()] == []

    def test_switching_to_an_unknown_profile_fails_and_changes_nothing(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(request, _switch_root(lambda ctx, event: [axidev_osk.profile.switch("typo")]))
        failures = _record_failures(runtime)
        window = runtime._window_manager.get("pad")

        self._release(runtime, "a:go")

        assert [failure.message for failure in failures] == ["No profile named 'typo' in the root config"]
        assert runtime._window_manager.get("pad") is window

    def test_a_prepared_lock_screen_panel_refuses_a_profile_without_one(self, request: pytest.FixtureRequest) -> None:
        runtime = self._runtime(
            request,
            _switch_root(lambda ctx, event: [axidev_osk.profile.switch("b")], panels=("a",)), show_startup_windows=False
        )
        failures = _record_failures(runtime)
        runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())
        panel = runtime._window_manager.get("pad")

        self._release(runtime, "a:go")

        assert [failure.message for failure in failures] == ["Profile 'b' has no secure_input_panel attachment for the prepared lock-screen panel"]
        assert runtime._window_manager.get("pad") is panel
        assert panel is not None
        assert panel.isVisible()


class TestSecureInputPanelLifecycle:
    def _runtime(self, request: pytest.FixtureRequest, root_config: dict[str, Any] | None = None) -> tuple[ApplicationRuntime, RecordingBackend, KeyboardService]:
        backend = RecordingBackend()
        keyboard = KeyboardService(backend)
        services = ServiceRegistry()
        services.register("keyboard", keyboard, autostart=False)
        runtime = ApplicationRuntime(
            qt_app(),
            config_sources=[config_source(root_config if root_config is not None else build_default_config())],
            services=services,
            show_startup_windows=False,
        )
        _start(request, runtime)
        request.addfinalizer(runtime._window_manager.close_all)
        return runtime, backend, keyboard

    def _panel_visible(self, runtime: ApplicationRuntime) -> bool:
        window = runtime._window_manager.get(_KEYBOARD_WINDOW)
        return window is not None and window.isVisible()

    def test_repeated_prepare_release_cycles_rebuild_window_and_restart_keyboard(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, keyboard = self._runtime(request)
        dispatcher = runtime.engine.dispatcher

        with patch.object(keyboard, "reset_state", wraps=keyboard.reset_state) as reset_state:
            dispatcher.dispatch(secure_input_panel_prepare())
            first = runtime._window_manager.get(_KEYBOARD_WINDOW)
            dispatcher.dispatch(secure_input_panel_prepare())
            assert runtime._window_manager.get(_KEYBOARD_WINDOW) is first
            dispatcher.dispatch(secure_input_panel_release())
            assert runtime._window_manager.get(_KEYBOARD_WINDOW) is None
            dispatcher.dispatch(secure_input_panel_prepare())

        assert self._panel_visible(runtime)
        assert runtime._window_manager.get(_KEYBOARD_WINDOW) is not first
        assert backend.initialized == 2
        assert backend.shutdowns == 0
        reset_state.assert_called_once_with()

    def test_a_prepare_arriving_mid_switch_runs_once_the_new_profile_is_up(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, _keyboard = self._runtime(request, _switch_root(lambda ctx, event: [], panels=("a", "b")))
        failures = _record_failures(runtime)

        sent: list[bool] = []

        def prepare_once_hidden(event: DataMap) -> list[Any]:
            # The old window reports hiding after the switch ran and before profile.start: the gap.
            if event["visible"] or sent:
                return []
            sent.append(True)
            return [secure_input_panel_prepare()]

        runtime.engine.dispatcher.dispatch(window_show("pad"))
        runtime.engine.dispatcher.add_raw_event_handler("window.state_changed", prepare_once_hidden)
        runtime.engine.dispatcher.dispatch(profile_switch("b"))

        assert sent == [True]

        assert failures == []
        assert runtime.engine.profile.state.get(("app", "profile")) == "b"
        panel = runtime._window_manager.get("pad")
        assert panel is not None and panel.isVisible()
        assert backend.initialized == 1

    def test_prepare_shows_a_panel_the_profile_hid(self, request: pytest.FixtureRequest) -> None:
        runtime, _backend, _keyboard = self._runtime(request)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(secure_input_panel_prepare())

        dispatcher.dispatch(window_hide(_KEYBOARD_WINDOW))
        dispatcher.dispatch(secure_input_panel_prepare())

        assert self._panel_visible(runtime)

    def test_prepare_starts_the_keyboard_even_if_the_profile_already_shows_the_window(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, _keyboard = self._runtime(request)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(window_show(_KEYBOARD_WINDOW))

        dispatcher.dispatch(secure_input_panel_prepare())

        assert backend.initialized == 1
        assert self._panel_visible(runtime)

    def test_release_resets_held_keys_even_if_the_profile_closed_the_window(self, request: pytest.FixtureRequest) -> None:
        runtime, _backend, keyboard = self._runtime(request)
        dispatcher = runtime.engine.dispatcher
        dispatcher.dispatch(secure_input_panel_prepare())
        dispatcher.dispatch(window_close(_KEYBOARD_WINDOW))

        with patch.object(keyboard, "reset_state") as reset_state:
            dispatcher.dispatch(secure_input_panel_release())

        reset_state.assert_called_once_with()

    def test_prepare_fails_when_keyboard_output_cannot_start(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, _keyboard = self._runtime(request)
        backend.ready = False
        backend.status_text = "permission denied"
        failures = _record_failures(runtime)

        runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())

        assert [failure.message for failure in failures] == ["Keyboard output is unavailable: permission denied"]
        assert runtime._window_manager.get(_KEYBOARD_WINDOW) is None
        assert backend.shutdowns == 1

    def test_shutdown_completes_after_a_panel_prepare_and_release_cycle(self, request: pytest.FixtureRequest) -> None:
        runtime, _backend, _keyboard = self._runtime(request)
        runtime._quit_controller.register_quit_callback(runtime._window_manager.close_all)
        dispatcher = runtime.engine.dispatcher

        dispatcher.dispatch(secure_input_panel_prepare())
        dispatcher.dispatch(secure_input_panel_release())
        qt_app().sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        dispatcher.dispatch(secure_input_panel_prepare())

        with patch.object(qt_app(), "exit") as exit_app:
            runtime._quit_controller.shutdown()

        exit_app.assert_called_once_with(0)
        assert runtime._window_manager.all_windows() == []

    def test_prepare_fails_when_profile_has_no_panel_attachment(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, _keyboard = self._runtime(request, _bare_root())
        failures = _record_failures(runtime)

        runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())

        assert [failure.message for failure in failures] == ["The active profile has no secure_input_panel attachment"]
        assert backend.initialized == 0
        assert runtime._window_manager.all_windows() == []

    def test_failed_panel_creation_rolls_back_and_remains_retryable(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, _keyboard = self._runtime(request)
        failures = _record_failures(runtime)
        real_show = runtime._window_manager.show
        attempts: list[str] = []

        def show_failing_once(window_id: str) -> object:
            attempts.append(window_id)
            if len(attempts) == 1:
                raise RuntimeError("window failed")
            return real_show(window_id)

        with patch.object(runtime._window_manager, "show", side_effect=show_failing_once):
            runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())
            assert [failure.message for failure in failures] == ["window failed"]
            assert not self._panel_visible(runtime)

            runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())

        assert self._panel_visible(runtime)
        assert backend.initialized == 2
        assert backend.shutdowns == 1

    def test_failed_key_reset_still_closes_released_panel(self, request: pytest.FixtureRequest) -> None:
        runtime, _backend, keyboard = self._runtime(request)
        runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())
        failures = _record_failures(runtime)

        with patch.object(keyboard, "reset_state", side_effect=RuntimeError("reset failed")):
            runtime.engine.dispatcher.dispatch(secure_input_panel_release())

        assert [failure.message for failure in failures] == ["reset failed"]
        assert runtime._window_manager.get(_KEYBOARD_WINDOW) is None

    def test_failed_panel_prepare_preserves_error_when_cleanup_also_fails(self, request: pytest.FixtureRequest) -> None:
        runtime, backend, _keyboard = self._runtime(request)
        failures = _record_failures(runtime)

        with (
            patch.object(runtime._window_manager, "show", side_effect=RuntimeError("window failed")),
            patch.object(runtime._window_manager, "close", side_effect=RuntimeError("cleanup failed")),
            patch("axidev_osk.runtime.application._logger") as logger,
        ):
            runtime.engine.dispatcher.dispatch(secure_input_panel_prepare())

        # The profile's failure notice then fails to show the same way, once.
        assert (
            [(failure.action, failure.message) for failure in failures]
            == [("secure_input_panel.prepare", "window failed"), ("window.show", "window failed")]
        )
        assert backend.shutdowns == 1
        logger.exception.assert_called_once_with("Failed to close a partially prepared secure input panel")
