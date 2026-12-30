from __future__ import annotations

import time
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QRect
from PySide6.QtWidgets import QWidget

from axidev_osk.hot_corner.controller import (
    HotCornerIndicator,
    HotCornerOverlayController,
    HotCornerSensorWindow,
    HotCornerWindowToggleController,
    ScreenCorner,
)
from axidev_osk.hot_corner.service import HotCornerService
from axidev_osk.messages import MessageResult
from axidev_osk.runtime.app_messages import HOT_CORNER_TRIGGERED, HotCornerTriggeredArguments
from axidev_osk.runtime.engine_messages import display_configuration_changed
from axidev_osk.windows.overlay.always_on_top import OverlayBackend
from support import RecordingBackend, hot_corner_config, make_test_engine, qt_app, wait_until


class FakeOverlayController:
    def __init__(self, backend: OverlayBackend = OverlayBackend.X11_UTILITY) -> None:
        self.backend = backend

    def move_to(self, position: QPoint, *, screen_geometry: QRect | None = None) -> None:
        del position, screen_geometry

    def handle_show(self) -> bool:
        return True

    def set_screen(self, screen: object) -> None:
        del screen

    def move_to_anchored(
        self,
        position: QPoint,
        *,
        anchors: int,
        screen_geometry: QRect | None = None,
    ) -> None:
        del anchors
        self.move_to(position, screen_geometry=screen_geometry)

    def release_resources(self) -> None:
        return None


class TestHotCornerEvent:
    @pytest.fixture(autouse=True)
    def _app(self) -> Iterator[None]:
        self.app = qt_app()
        yield
        self.app.closeAllWindows()
        self.app.processEvents()

    def test_dwell_completion_emits_hot_corner_triggered(self) -> None:
        engine = make_test_engine(RecordingBackend())
        events: list[HotCornerTriggeredArguments] = []

        def record_event(event: HotCornerTriggeredArguments) -> MessageResult:
            events.append(event)
            return []

        engine.dispatcher.add_event_handler(HOT_CORNER_TRIGGERED, record_event)
        overlay = FakeOverlayController(backend=OverlayBackend.X11_UTILITY_BRIDGE)

        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(
                engine.dispatcher,
                config=hot_corner_config(dwell_ms=1),
            )

        try:
            controller._active_corner = ScreenCorner.BOTTOM_LEFT
            controller._active_screen_name = self.app.primaryScreen().name()
            controller._entered_at = time.monotonic() - 1
            with patch.object(controller, "_show_indicator_for_screen"):
                controller._poll_active_sensor()
                controller._poll_active_sensor()

            assert events == [HotCornerTriggeredArguments(corner="bottom_left")]
        finally:
            controller.stop()
            controller._indicator.close()


    def test_reaching_and_leaving_a_corner_is_reported_and_the_built_in_trigger_can_be_turned_off(self, subtests: pytest.Subtests) -> None:
        for fires_on_rest, expected in (
            (True, ["hot_corner.entered", "hot_corner.triggered", "hot_corner.left"]),
            (False, ["hot_corner.entered", "hot_corner.left"]),
        ):
            with subtests.test(fires_on_rest=fires_on_rest):
                engine = make_test_engine(RecordingBackend())
                events: list[str] = []
                for name in ("hot_corner.entered", "hot_corner.left", HOT_CORNER_TRIGGERED):
                    engine.dispatcher.add_raw_event_handler(name, lambda event, name=name: events.append(name) or [])
                with patch(
                    "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
                    return_value=FakeOverlayController(backend=OverlayBackend.X11_UTILITY_BRIDGE),
                ):
                    controller = HotCornerWindowToggleController(
                        engine.dispatcher,
                        config=hot_corner_config(dwell_ms=1, fires_on_rest=fires_on_rest),
                        corners=frozenset({"bottom_left"}),
                    )
                try:
                    handle = controller._sensor_handles[0]
                    with patch.object(controller, "_show_indicator_for_screen"):
                        controller._sensor_entered(handle)
                        engine.dispatcher.process_pending()
                        controller._entered_at = time.monotonic() - 1
                        controller._poll_active_sensor()
                        controller._sensor_left(handle)
                    engine.dispatcher.process_pending()

                    assert events == expected
                finally:
                    controller.stop()
                    controller._indicator.close()


class TestHotCornerService:
    def test_disabled_corners_build_no_sensors(self) -> None:
        engine = make_test_engine(RecordingBackend())
        service = HotCornerService()
        service.configure(hot_corner_config(enabled=False), frozenset({"top_left"}))

        with patch("axidev_osk.hot_corner.service.HotCornerWindowToggleController") as controller_type:
            service.start(engine.dispatcher)
            service.stop()

        controller_type.assert_not_called()

    @pytest.fixture(autouse=True)
    def _app(self) -> None:
        self.app = qt_app()

    def test_corners_still_trigger_after_the_previous_profile_s_window_is_deleted(self) -> None:
        """A profile switch starts the new corners before Qt deletes the old window, which may own the screen object."""

        engine = make_test_engine(RecordingBackend())
        events: list[HotCornerTriggeredArguments] = []
        engine.dispatcher.add_event_handler(HOT_CORNER_TRIGGERED, lambda event: events.append(event) or [])
        service = HotCornerService()
        service.start(engine.dispatcher)
        old_window = QWidget()
        old_window.screen()
        old_window.deleteLater()

        with patch.object(HotCornerOverlayController, "_detect_backend", return_value=OverlayBackend.X11_UTILITY_BRIDGE):
            service.configure(hot_corner_config(dwell_ms=1), frozenset({"top_left"}))
        try:
            QCoreApplication.sendPostedEvents(old_window, QEvent.Type.DeferredDelete)
            assert service._controller is not None
            service._controller._sensor_handles[0].window.entered.emit()
            wait_until(lambda: events)

            assert events == [HotCornerTriggeredArguments(corner="top_left")]
        finally:
            service.stop()

    def test_replaced_and_cleared_corners_leave_no_controller_or_window_behind(self) -> None:
        def alive() -> tuple[int, int, int]:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            windows = self.app.topLevelWidgets()
            return (
                len(parent.findChildren(HotCornerWindowToggleController)),
                sum(isinstance(window, HotCornerSensorWindow) for window in windows),
                sum(isinstance(window, HotCornerIndicator) for window in windows),
            )

        parent = QObject()
        service = HotCornerService(parent=parent)
        _, sensors, indicators = alive()
        service.start(make_test_engine(RecordingBackend()).dispatcher)
        screens = len(self.app.screens())
        with patch.object(HotCornerOverlayController, "_detect_backend", return_value=OverlayBackend.X11_UTILITY_BRIDGE):
            for dwell_ms in (150, 300, 450):
                service.configure(hot_corner_config(dwell_ms=dwell_ms), frozenset({"top_left"}))
        try:
            assert alive() == (1, sensors + screens, indicators + 1)
            service.clear()
            assert alive() == (0, sensors, indicators)
        finally:
            service.stop()

    def test_start_without_configuration_builds_no_controller(self) -> None:
        engine = make_test_engine(RecordingBackend())
        service = HotCornerService()

        with patch("axidev_osk.hot_corner.service.HotCornerWindowToggleController") as controller_type:
            service.start(engine.dispatcher)
            engine.dispatcher.dispatch(display_configuration_changed([]))
            service.stop()

        controller_type.assert_not_called()

    def test_configured_start_runs_controller_with_profile_settings(self) -> None:
        engine = make_test_engine(RecordingBackend())
        service = HotCornerService()
        settings = hot_corner_config(dwell_ms=150)
        corners = frozenset({"top_left", "bottom_right"})
        service.configure(settings, corners)

        with patch("axidev_osk.hot_corner.service.HotCornerWindowToggleController") as controller_type:
            service.start(engine.dispatcher)
            engine.dispatcher.dispatch(display_configuration_changed([]))
            service.stop()

        controller_type.assert_called_once_with(
            engine.dispatcher,
            config=settings,
            corners=corners,
            parent=None,
        )
        controller = controller_type.return_value
        controller.start.assert_called_once_with()
        controller.refresh_screen_configuration.assert_called_once_with()
        controller.stop.assert_called_once_with()

    def test_configuring_after_start_restarts_the_sensors_and_stop_forgets_them(self) -> None:
        engine = make_test_engine(RecordingBackend())
        service = HotCornerService()

        with patch("axidev_osk.hot_corner.service.HotCornerWindowToggleController") as controller_type:
            service.start(engine.dispatcher)
            service.configure(hot_corner_config(dwell_ms=150), frozenset({"top_left"}))
            service.configure(hot_corner_config(dwell_ms=300), frozenset({"top_left"}))
            service.stop()
            engine.dispatcher.dispatch(display_configuration_changed([]))

        assert [call.kwargs["config"].dwell_ms for call in controller_type.call_args_list] == [150, 300]
        assert controller_type.return_value.stop.call_count == 2
        controller_type.return_value.refresh_screen_configuration.assert_not_called()
