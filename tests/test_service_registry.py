from __future__ import annotations

from unittest.mock import patch

import pytest

from axidev_osk.runtime.app_messages import QuitReason
from axidev_osk.runtime.application import ApplicationRuntime
from axidev_osk.runtime.registries import ServiceRegistry
from axidev_osk.services import register_services
from axidev_osk.services.displays import DisplayService
from axidev_osk.services.keyboard import KeyboardService
from lua_modules import build_default_config
from support import RecordingBackend, config_source, make_test_engine, qt_app


class RecordingService:
    def __init__(self, name: str, calls: list[str]) -> None:
        self._name = name
        self._calls = calls

    def start(self, engine) -> None:
        del engine
        self._calls.append(f"start:{self._name}")

    def stop(self) -> None:
        self._calls.append(f"stop:{self._name}")


class TestServiceRegistry:
    def test_deferred_service_is_excluded_only_from_autostart(self) -> None:
        services = ServiceRegistry()
        deferred = RecordingService("deferred", [])
        automatic = RecordingService("automatic", [])
        services.register("deferred", deferred, autostart=False)
        services.register("automatic", automatic)

        assert tuple(services.services()) == (deferred, automatic)
        assert tuple(services.autostart_services()) == (automatic,)

    def test_find_returns_none_for_missing_services_and_get_checks_type(self) -> None:
        services = ServiceRegistry()
        service = RecordingService("first", [])
        services.register("first", service)

        assert services.find("first") is service
        assert services.find("missing") is None
        assert services.get("first", RecordingService) is service
        with pytest.raises(ValueError, match="No service registered for name 'missing'"):
            services.get("missing", RecordingService)
        with pytest.raises(TypeError, match="Service 'first' is not a KeyboardService"):
            services.get("first", KeyboardService)

    def test_a_service_name_can_be_registered_once(self) -> None:
        services = ServiceRegistry()
        first = RecordingService("first", [])
        services.register("keyboard", first)

        with pytest.raises(ValueError, match="Service 'keyboard' is already registered"):
            services.register("keyboard", RecordingService("second", []))
        assert services.find("keyboard") is first

    def test_register_services_honors_the_include_filter(self, subtests: pytest.Subtests) -> None:
        qt_app()
        services = ServiceRegistry()
        keyboard = KeyboardService(RecordingBackend())

        register_services(services, include={"keyboard", "displays"}, keyboard=keyboard)

        assert services.find("keyboard") is keyboard
        assert isinstance(services.find("displays"), DisplayService)
        for name in ("single_instance", "wayland_relative_pointer", "hot_corner"):
            with subtests.test(name=name):
                assert services.find(name) is None

    def test_test_context_binds_keyboard_without_starting_it(self) -> None:
        backend = RecordingBackend()

        make_test_engine(backend)

        assert backend.initialized == 0
        assert len(backend.observers) == 1

    def test_runtime_starts_and_stops_registered_services_in_order(self) -> None:
        calls: list[str] = []
        services = ServiceRegistry()
        services.register("keyboard", KeyboardService(RecordingBackend()))
        services.register("first", RecordingService("first", calls))
        services.register("deferred", RecordingService("deferred", calls), autostart=False)
        services.register("second", RecordingService("second", calls))
        runtime = ApplicationRuntime(
            qt_app(),
            config_sources=[config_source(build_default_config())],
            services=services,
            confirm_quit=False,
            show_startup_windows=False,
        )

        def exec_and_quit() -> int:
            runtime._quit_controller.request_quit(QuitReason.SIGNAL)
            return 0

        with (
            patch.object(runtime._app, "exec", side_effect=exec_and_quit),
            patch.object(runtime._app, "exit"),
        ):
            assert runtime.start() == 0

        assert calls == ["start:first", "start:second", "stop:first", "stop:deferred", "stop:second"]
