from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QMargins, QPoint, QRect, QSize, Qt

from axidev_osk.hot_corner.controller import (
    _configure_hot_corner_window,
    HotCornerOverlayController,
    HotCornerWindowToggleController,
    ScreenCorner,
)
from axidev_osk.runtime.dispatcher import Dispatcher
from axidev_osk.config.models import ANCHORS
from axidev_osk.windows.overlay import layer_shell
from axidev_osk.windows.overlay.layer_shell import ANCHOR_BOTTOM, ANCHOR_LEFT, ANCHOR_RIGHT, ANCHOR_TOP
from axidev_osk.windows.overlay.always_on_top import (
    AlwaysOnTopWindowConfig,
    AlwaysOnTopWindowController,
    OverlayBackend,
    prepare_always_on_top_window_environment,
)
from support import expect_logs, hot_corner_config, qt_app


class FakeWindow:
    def __init__(self) -> None:
        self.attributes: list[tuple[Qt.WidgetAttribute, bool]] = []
        self.flags: list[tuple[Qt.WindowType, bool]] = []
        self.focus_policies: list[Qt.FocusPolicy] = []
        self.moves: list[tuple[int, int]] = []
        self.opacity_changes: list[float] = []
        self._visible = False
        self._x = 0
        self._y = 0
        self._width = 100
        self._height = 60
        self._opacity = 1.0
        self._window_flags = Qt.WindowType.Widget
        self._attributes_enabled: set[Qt.WidgetAttribute] = set()
        self.lifecycle: list[str] = []
        self._minimum_size = QSize(0, 0)
        self._maximum_size = QSize(16777215, 16777215)

    def pos(self) -> QPoint:
        return QPoint(self._x, self._y)

    def setFocusPolicy(self, policy: Qt.FocusPolicy) -> None:
        self.focus_policies.append(policy)

    def setAttribute(self, attribute: Qt.WidgetAttribute, enabled: bool = True) -> None:
        self.attributes.append((attribute, enabled))
        if enabled:
            self._attributes_enabled.add(attribute)
            return
        self._attributes_enabled.discard(attribute)

    def setWindowFlag(self, flag: Qt.WindowType, enabled: bool = True) -> None:
        self.lifecycle.append(f"flag:{flag.name}")
        self.flags.append((flag, enabled))
        if enabled:
            self._window_flags |= flag
            return
        self._window_flags &= ~flag

    def windowFlags(self) -> Qt.WindowType:
        return self._window_flags

    def move(self, *args: object) -> None:
        if len(args) == 1 and isinstance(args[0], QPoint):
            x = args[0].x()
            y = args[0].y()
        else:
            x = int(args[0])
            y = int(args[1])
        self._x = x
        self._y = y
        self.moves.append((x, y))

    def resize(self, width: int, height: int) -> None:
        self._width = width
        self._height = height

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height

    def geometry(self) -> QRect:
        return QRect(self._x, self._y, self._width, self._height)

    def minimumWidth(self) -> int:
        return 0

    def minimumHeight(self) -> int:
        return 0

    def minimumSize(self) -> QSize:
        return self._minimum_size

    def maximumSize(self) -> QSize:
        return self._maximum_size

    def x(self) -> int:
        return self._x

    def y(self) -> int:
        return self._y

    def screen(self) -> None:
        return None

    def windowHandle(self) -> None:
        return None

    def show(self) -> None:
        self._visible = True

    def hide(self) -> None:
        self._visible = False

    def isVisible(self) -> bool:
        return self._visible

    def setWindowOpacity(self, opacity: float) -> None:
        self._opacity = opacity
        self.opacity_changes.append(opacity)

    def windowOpacity(self) -> float:
        return self._opacity

    def testAttribute(self, attribute: Qt.WidgetAttribute) -> bool:
        return attribute in self._attributes_enabled

    def winId(self) -> int:
        self.lifecycle.append("win-id")
        return 1


class FakeOverlayController:
    def __init__(self, backend: OverlayBackend = OverlayBackend.X11_UTILITY) -> None:
        self.moves: list[tuple[QPoint, QRect]] = []
        self.anchored_moves: list[tuple[QPoint, int, QRect]] = []
        self.prepare_show_calls = 0
        self.handle_show_calls = 0
        self.backend = backend
        self.screen = None
        self.released = False

    def set_screen(self, screen: object) -> None:
        self.screen = screen

    def release_resources(self) -> None:
        self.released = True

    def move_to(self, position: QPoint, *, screen_geometry: QRect | None = None) -> None:
        geometry = QRect(screen_geometry) if screen_geometry is not None else QRect()
        self.moves.append((QPoint(position), geometry))

    def move_to_anchored(self, position: QPoint, *, anchors: int, screen_geometry: QRect | None = None) -> None:
        geometry = QRect(screen_geometry) if screen_geometry is not None else QRect()
        self.anchored_moves.append((QPoint(position), anchors, geometry))
        self.move_to(position, screen_geometry=screen_geometry)

    def prepare_show(self) -> bool:
        self.prepare_show_calls += 1
        return True

    def handle_show(self) -> bool:
        self.handle_show_calls += 1
        return True


class FakeSignal:
    def __init__(self) -> None:
        self.callbacks: list[Callable[[Any], None]] = []

    def connect(self, callback: Callable[[Any], None]) -> None:
        self.callbacks.append(callback)

    def disconnect(self, callback: Callable[[Any], None]) -> None:
        self.callbacks.remove(callback)

    def emit(self, value: object) -> None:
        for callback in tuple(self.callbacks):
            callback(value)


class FakeScreen:
    def __init__(
        self,
        geometry: QRect,
        name: str = "Virtual-1",
        available_geometry: QRect | None = None,
    ) -> None:
        self._geometry = QRect(geometry)
        self._available_geometry = QRect(available_geometry or geometry)
        self._name = name
        self.geometryChanged = FakeSignal()
        self.availableGeometryChanged = FakeSignal()

    def geometry(self) -> QRect:
        return QRect(self._geometry)

    def availableGeometry(self) -> QRect:
        return QRect(self._available_geometry)

    def name(self) -> str:
        return self._name


class TestOverlayWindowController:
    def test_configure_window_disables_system_background_erase(self) -> None:
        window = FakeWindow()
        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WINDOWS_NATIVE,
        ):
            controller = AlwaysOnTopWindowController(window)

        controller.configure_window()

        assert (Qt.WidgetAttribute.WA_NoSystemBackground, True) in window.attributes

    def test_x11_manual_move_keeps_indicator_position(self) -> None:
        window = FakeWindow()
        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.X11_UTILITY,
        ):
            controller = AlwaysOnTopWindowController(
                window,
                config=AlwaysOnTopWindowConfig(manage_position=False),
            )

        controller.configure_window()
        controller.move_to(QPoint(42, 84))
        controller.handle_show()

        assert window.moves[-1] == (42, 84)
        assert (Qt.WidgetAttribute.WA_X11DoNotAcceptFocus, True) in window.attributes

    def test_x11_move_by_remains_immediate(self) -> None:
        window = FakeWindow()
        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.X11_UTILITY,
        ):
            controller = AlwaysOnTopWindowController(window)

        controller.move_by(12, 34)

        assert window.moves == [(12, 34)]

    def test_x11_move_by_keeps_the_window_on_screen(self) -> None:
        window = FakeWindow()
        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.X11_UTILITY,
        ):
            controller = AlwaysOnTopWindowController(window)

        with patch.object(controller, "_current_screen_geometry", return_value=QRect(0, 0, 800, 600)):
            controller.move_by(900, -50)

        assert (window.x(), window.y()) == (700, 0)

    def test_x11_restored_position_is_kept_on_screen(self) -> None:
        window = FakeWindow()
        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.X11_UTILITY,
        ):
            controller = AlwaysOnTopWindowController(window)

        with patch.object(controller, "_current_screen_geometry", return_value=QRect(0, 0, 800, 600)):
            controller.restore_position(2000, 590)

        assert (window.x(), window.y()) == (700, 540)

    def test_layer_shell_restored_position_is_kept_on_screen(self) -> None:
        window = FakeWindow()
        with patch.object(AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.WAYLAND_LAYER_SHELL):
            controller = AlwaysOnTopWindowController(window)

        with (
            patch.object(controller, "_current_screen_geometry", return_value=QRect(0, 0, 800, 600)),
            patch("axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell", return_value=True),
        ):
            controller.restore_position(2000, 590)

        assert controller._layer_shell_margins == QMargins(700, 0, 0, 0)

    def test_a_resize_keeps_the_top_left_corner_and_returns_to_it_once_there_is_room(
        self, subtests: pytest.Subtests
    ) -> None:
        for backend in (OverlayBackend.WAYLAND_LAYER_SHELL, OverlayBackend.X11_UTILITY):
            with subtests.test(backend=backend):
                window = FakeWindow()
                with patch.object(AlwaysOnTopWindowController, "_detect_backend", return_value=backend):
                    controller = AlwaysOnTopWindowController(window)

                def resize(height: int) -> tuple[int, int]:
                    corner = controller.position()
                    window.resize(100, height)
                    controller.keep_corner(*corner)
                    return controller.position()

                with (
                    patch.object(controller, "_current_screen_geometry", return_value=QRect(0, 0, 800, 600)),
                    patch("axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell", return_value=True),
                    patch("axidev_osk.windows.overlay.always_on_top.update_wayland_layer_shell_margins", return_value=True),
                ):
                    controller.restore_position(50, 400)
                    assert resize(200) == (50, 400)
                    assert resize(60) == (50, 400)
                    # 100 pixels too tall for the room below, so it moves up, then back down.
                    assert resize(300) == (50, 300)
                    assert resize(60) == (50, 400)
                    # A window dragged while it was displaced stays where it was dragged.
                    assert resize(300) == (50, 300)
                    controller.move_by(0, -100)
                    assert resize(60) == (50, 200)

    def test_a_floating_drag_against_the_edge_moves_the_window_once(self) -> None:
        window = FakeWindow()
        with patch.object(AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.X11_UTILITY):
            controller = AlwaysOnTopWindowController(window)

        with patch.object(controller, "_current_screen_geometry", return_value=QRect(0, 0, 800, 600)):
            controller.move_by(900, 0)

        assert window.moves == [(700, 0)]

    def test_floating_window_starts_at_its_anchor(self, subtests: pytest.Subtests) -> None:
        cases = {
            "top-right": (1000 - 100 - 16, 16),
            "center": ((1000 - 100) // 2, (800 - 60) // 2),
            "bottom-left": (16, 800 - 60 - 16),
        }
        for name, expected in cases.items():
            with (
                subtests.test(name),
                patch.object(AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.X11_UTILITY),
                patch.object(AlwaysOnTopWindowController, "_current_screen_geometry", return_value=QRect(0, 0, 1000, 800)),
            ):
                window = FakeWindow()
                controller = AlwaysOnTopWindowController(window, config=AlwaysOnTopWindowConfig(placement=ANCHORS[name]))
                controller._position_floating_window_if_needed()

                assert window.moves[-1] == expected

    def test_layer_shell_window_starts_at_its_anchor_through_margins(self, subtests: pytest.Subtests) -> None:
        # The margins the two presets had before anchors: center by halves, top-right by the screen margin.
        cases = {
            "center": QMargins((1000 - 100) // 2, 0, 0, (800 - 60) // 2),
            "top-right": QMargins(1000 - 100 - 16, 0, 0, 800 - 60 - 16),
        }
        for name, expected in cases.items():
            with (
                subtests.test(name),
                patch.object(AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.WAYLAND_LAYER_SHELL),
                patch.object(AlwaysOnTopWindowController, "_current_screen_geometry", return_value=QRect(0, 0, 1000, 800)),
            ):
                controller = AlwaysOnTopWindowController(FakeWindow(), config=AlwaysOnTopWindowConfig(placement=ANCHORS[name]))
                controller._initialize_layer_shell_position()

                assert controller._layer_shell_margins == expected

    def test_floating_window_leaves_its_screen_only_without_keep_on_screen(self, subtests: pytest.Subtests) -> None:
        for keep_on_screen, expected in ((True, (0, 0)), (False, (-50, 0))):
            with (
                subtests.test(keep_on_screen=keep_on_screen),
                patch.object(AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.X11_UTILITY),
                patch.object(AlwaysOnTopWindowController, "_current_screen_geometry", return_value=QRect(0, 0, 1000, 800)),
            ):
                window = FakeWindow()
                controller = AlwaysOnTopWindowController(
                    window, config=AlwaysOnTopWindowConfig(keep_on_screen=keep_on_screen)
                )
                controller.move_by(-50, 0)
                assert window.moves[-1] == expected

                controller.restore_position(-50, 0)
                assert window.moves[-1] == expected

    def test_wayland_layer_shell_manual_move_persists_across_show(self) -> None:
        window = FakeWindow()
        calls: list[tuple[int, QMargins]] = []

        def record_apply_wayland_layer_shell(*args: object, **kwargs: object) -> bool:
            del args
            calls.append((int(kwargs["anchors"]), kwargs["margins"]))
            return True

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell",
            side_effect=record_apply_wayland_layer_shell,
        ):
            controller = AlwaysOnTopWindowController(
                window,
                config=AlwaysOnTopWindowConfig(manage_position=False),
            )
            controller.move_to(QPoint(110, 220), screen_geometry=QRect(100, 200, 800, 600))
            controller.handle_show()

        assert len(calls) >= 2
        anchors, margins = calls[-1]
        assert anchors == ANCHOR_LEFT | ANCHOR_TOP
        assert margins == QMargins(10, 20, 0, 0)

    def test_wayland_layer_shell_move_to_allows_negative_margins(self) -> None:
        window = FakeWindow()
        calls: list[tuple[int, QMargins]] = []

        def record_apply_wayland_layer_shell(*args: object, **kwargs: object) -> bool:
            del args
            calls.append((int(kwargs["anchors"]), kwargs["margins"]))
            return True

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell",
            side_effect=record_apply_wayland_layer_shell,
        ):
            controller = AlwaysOnTopWindowController(
                window,
                config=AlwaysOnTopWindowConfig(manage_position=False),
            )
            controller.move_to(QPoint(90, 180), screen_geometry=QRect(100, 200, 800, 600))

        assert len(calls) >= 1
        anchors, margins = calls[-1]
        assert anchors == ANCHOR_LEFT | ANCHOR_TOP
        assert margins == QMargins(-10, -20, 0, 0)

    def test_reappearance_centers_each_clipped_edge_using_layer_margins(self, subtests: pytest.Subtests) -> None:
        geometry = QRect(-800, 200, 800, 600)
        for position in (QPoint(-801, 220), QPoint(-50, 220), QPoint(-780, 199), QPoint(-780, 750)):
            with subtests.test(position=position), patch.object(
                AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.WAYLAND_LAYER_SHELL
            ), patch.object(
                AlwaysOnTopWindowController, "_current_screen_geometry", return_value=geometry
            ), patch(
                "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell", return_value=True
            ) as apply:
                window = FakeWindow()
                controller = AlwaysOnTopWindowController(window)
                controller.move_to(position, screen_geometry=geometry)
                # Qt coordinates are not reliable for layer-shell placement.
                window.move(-780, 220)
                controller.handle_show()
                assert apply.call_args.kwargs["margins"] == QMargins(350, 0, 0, 270)
                assert apply.call_args.kwargs["anchors"] == ANCHOR_LEFT | ANCHOR_BOTTOM
                assert apply.call_args.kwargs["wants_to_be_on_active_screen"]

    def test_active_output_change_rechecks_saved_position(self) -> None:
        with patch.object(
            AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.WAYLAND_LAYER_SHELL
        ), patch.object(
            AlwaysOnTopWindowController, "_current_screen_geometry", return_value=QRect(0, 0, 1920, 1080)
        ) as geometry, patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell", return_value=True
        ) as apply:
            controller = AlwaysOnTopWindowController(FakeWindow())
            controller.move_to(QPoint(1600, 800))
            controller.handle_show()
            geometry.return_value = QRect(-800, 0, 800, 600)
            controller._layer_shell_screen_changed(FakeScreen(geometry.return_value))
            assert apply.call_args.kwargs["margins"] == QMargins(350, 0, 0, 270)

    def test_removed_output_remaps_visible_window_but_keeps_hidden_window_hidden(self, subtests: pytest.Subtests) -> None:
        app = Mock()
        app.screens.return_value = [FakeScreen(QRect(0, 0, 800, 600), name="remaining")]
        for visible in (True, False):
            with subtests.test(visible=visible), patch.object(
                AlwaysOnTopWindowController, "_detect_backend", return_value=OverlayBackend.WAYLAND_LAYER_SHELL
            ), patch.object(
                AlwaysOnTopWindowController, "_current_screen_geometry", return_value=QRect(0, 0, 800, 600)
            ), patch(
                "axidev_osk.windows.overlay.always_on_top.QGuiApplication.instance", return_value=app
            ), patch(
                "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell", return_value=True
            ):
                window = FakeWindow()
                window._visible = visible
                controller = AlwaysOnTopWindowController(window)
                controller._mapped_screen_name = "unplugged"
                with patch.object(window, "show", wraps=window.show) as show:
                    controller.refresh_screen_configuration()
                assert show.call_count == int(visible)
                assert window.isVisible() == visible

    def test_wayland_layer_shell_move_by_clamps_margins_to_screen(self) -> None:
        window = FakeWindow()
        calls: list[tuple[int, QMargins]] = []

        def record_apply_wayland_layer_shell(*args: object, **kwargs: object) -> bool:
            del args
            calls.append((int(kwargs["anchors"]), kwargs["margins"]))
            return True

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch.object(
            AlwaysOnTopWindowController,
            "_current_screen_geometry",
            return_value=QRect(100, 200, 800, 600),
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell",
            side_effect=record_apply_wayland_layer_shell,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.update_wayland_layer_shell_margins",
            side_effect=lambda _window, margins: calls.append(
                (layer_shell.ANCHOR_LEFT | layer_shell.ANCHOR_BOTTOM, margins)
            )
            or True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.QTimer.singleShot",
            side_effect=lambda _delay, callback: callback(),
        ):
            controller = AlwaysOnTopWindowController(
                window,
                config=AlwaysOnTopWindowConfig(manage_position=False),
            )
            controller.move_to(QPoint(100, 200), screen_geometry=QRect(100, 200, 800, 600))
            controller.move_by(-25, 30)
            controller.move_by(1000, -1000)

        assert len(calls) >= 3
        assert calls[-2][1] == QMargins(0, 0, 0, 0)
        anchors, margins = calls[-1]
        assert anchors == layer_shell.ANCHOR_LEFT | layer_shell.ANCHOR_BOTTOM
        assert margins == QMargins(700, 0, 0, 540)

    def test_wayland_layer_shell_applies_each_aggregated_pointer_delta(self) -> None:
        window = FakeWindow()
        calls: list[QMargins] = []

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch.object(
            AlwaysOnTopWindowController,
            "_current_screen_geometry",
            return_value=QRect(0, 0, 800, 600),
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.update_wayland_layer_shell_margins",
            side_effect=lambda _window, margins: calls.append(margins) or True,
        ):
            controller = AlwaysOnTopWindowController(window)
            controller.move_by(2, 3)
            controller.move_by(4, -1)

        assert calls == [QMargins(686, 0, 0, 521), QMargins(690, 0, 0, 522)]

    def test_wayland_layer_shell_uses_full_screen_geometry_for_initial_position(self) -> None:
        window = FakeWindow()
        window.resize(100, 60)

        calls: list[tuple[int, QMargins]] = []

        def record_apply_wayland_layer_shell(*args: object, **kwargs: object) -> bool:
            del args
            calls.append((int(kwargs["anchors"]), kwargs["margins"]))
            return True

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.AlwaysOnTopWindowController._current_screen_geometry",
            return_value=QRect(0, 0, 1920, 1080),
        ) as current_screen_geometry, patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell",
            side_effect=record_apply_wayland_layer_shell,
        ):
            controller = AlwaysOnTopWindowController(window)
            controller.handle_show()

        assert any(call.kwargs.get("for_layer_shell") is True for call in current_screen_geometry.call_args_list)
        anchors, margins = calls[-1]
        assert anchors == layer_shell.ANCHOR_LEFT | layer_shell.ANCHOR_BOTTOM
        assert margins == QMargins(1804, 0, 0, 1004)

    def test_wayland_layer_shell_show_refreshes_visible_surface_once(self) -> None:
        window = FakeWindow()
        window.show()

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell",
            return_value=True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.QTimer.singleShot",
            side_effect=lambda _delay, callback: callback(),
        ) as single_shot:
            controller = AlwaysOnTopWindowController(window)
            controller.handle_show()
            controller.handle_show()

        single_shot.assert_called_once()
        assert window.isVisible()

    def test_wayland_layer_shell_move_by_initializes_position_before_delta(self) -> None:
        window = FakeWindow()
        window.resize(100, 60)

        calls: list[tuple[int, QMargins]] = []

        def record_apply_wayland_layer_shell(*args: object, **kwargs: object) -> bool:
            del args
            calls.append((int(kwargs["anchors"]), kwargs["margins"]))
            return True

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.AlwaysOnTopWindowController._current_screen_geometry",
            return_value=QRect(0, 0, 1920, 1080),
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.apply_wayland_layer_shell",
            side_effect=record_apply_wayland_layer_shell,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.update_wayland_layer_shell_margins",
            side_effect=lambda _window, margins: calls.append(
                (layer_shell.ANCHOR_LEFT | layer_shell.ANCHOR_BOTTOM, margins)
            )
            or True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.QTimer.singleShot",
            side_effect=lambda _delay, callback: callback(),
        ):
            controller = AlwaysOnTopWindowController(window)
            controller.move_by(10, 20)

        anchors, margins = calls[-1]
        assert anchors == layer_shell.ANCHOR_LEFT | layer_shell.ANCHOR_BOTTOM
        assert margins == QMargins(1814, 0, 0, 984)

    def test_windows_native_overlay_keeps_native_chrome(self) -> None:
        window = FakeWindow()

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WINDOWS_NATIVE,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top._set_windows_taskbar_style",
        ) as set_taskbar_style:
            controller = AlwaysOnTopWindowController(window)
            controller.configure_window()

        assert not controller.uses_custom_chrome
        assert (Qt.WindowType.WindowStaysOnTopHint, True) in window.flags
        assert (Qt.WindowType.WindowDoesNotAcceptFocus, True) in window.flags
        assert (Qt.WidgetAttribute.WA_ShowWithoutActivating, True) in window.attributes
        assert (Qt.WindowType.FramelessWindowHint, True) not in window.flags
        set_taskbar_style.assert_called_once_with(1)

    def test_windows_native_overlay_resets_chrome_inactive_after_show(self) -> None:
        window = FakeWindow()
        window.show()

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WINDOWS_NATIVE,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.QTimer.singleShot",
            side_effect=lambda _delay, callback: callback(),
        ), patch(
            "axidev_osk.windows.overlay.always_on_top._set_windows_native_chrome_inactive",
        ) as set_chrome_inactive:
            controller = AlwaysOnTopWindowController(
                window,
                config=AlwaysOnTopWindowConfig(manage_position=False),
            )
            controller.handle_show()

        set_chrome_inactive.assert_called_once_with(1)


class TestLayerShellPluginDiscovery:
    def test_find_qt_platform_plugin_root_detects_pyinstaller_bundle_plugins(self) -> None:
        with TemporaryDirectory() as temp_dir:
            bundle_root = Path(temp_dir)
            plugin_root = bundle_root / "_internal" / "PySide6" / "Qt" / "plugins"
            platform_dir = plugin_root / "platforms"
            platform_dir.mkdir(parents=True)
            (platform_dir / "libqxcb.so").write_bytes(b"")

            with patch.object(layer_shell.QLibraryInfo, "path", return_value=""), patch.dict(
                "os.environ",
                {},
                clear=True,
            ), patch.object(
                layer_shell,
                "_COMMON_QT_PLUGIN_ROOTS",
                (),
            ), patch.object(
                layer_shell.sys,
                "executable",
                str(bundle_root / "axidev-osk"),
            ):
                assert layer_shell.find_qt_platform_plugin_root() == plugin_root


class TestOverlayBackendSelection:
    def test_kwin_input_method_connection_selects_input_panel(self) -> None:
        with patch(
            "axidev_osk.windows.overlay.always_on_top.sys.platform",
            "linux",
        ), patch.dict(
            "os.environ",
            {"WAYLAND_SOCKET": "12"},
            clear=True,
        ):
            backend = prepare_always_on_top_window_environment()
            selected_backend = os.environ["AXIDEV_OSK_OVERLAY_BACKEND"]
            qt_platform = os.environ["QT_QPA_PLATFORM"]
            bypass_hint = os.environ["QT_WAYLAND_USE_BYPASSWINDOWMANAGERHINT"]

        assert backend == OverlayBackend.WAYLAND_INPUT_PANEL
        assert selected_backend == "wayland-input-panel"
        assert qt_platform == "wayland"
        assert bypass_hint == "1"

    def test_input_panel_controller_assigns_role_before_show(self) -> None:
        window = FakeWindow()
        window.screen = lambda: FakeScreen(QRect(0, 0, 1920, 1080))
        attachment = Mock()
        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_INPUT_PANEL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.attach_kwin_input_panel",
            side_effect=lambda *_args, **_kwargs: (
                window.lifecycle.append("attach") or attachment
            ),
        ) as attach_input_panel:
            controller = AlwaysOnTopWindowController(window)
            controller.configure_window()

        assert (Qt.WindowType.BypassWindowManagerHint, True) in window.flags
        attach_input_panel.assert_called_once_with(1, output_name="Virtual-1")
        assert window.lifecycle.index("flag:FramelessWindowHint") < window.lifecycle.index("win-id")
        assert window.lifecycle.index("win-id") < window.lifecycle.index("attach")
        controller.release_resources()
        attachment.close.assert_called_once_with()

    def test_wayland_without_layer_shell_falls_back_to_x11_bridge_with_warning(self) -> None:
        with patch(
            "axidev_osk.windows.overlay.always_on_top.sys.platform",
            "linux",
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.is_wayland_session",
            return_value=True,
        ), patch.dict(
            "os.environ",
            {},
            clear=True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.wayland_layer_shell_available",
            return_value=False,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top._configure_x11_bridge_environment",
            return_value=True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top._warn_wayland_fallback",
        ) as warn_wayland_fallback:
            backend = prepare_always_on_top_window_environment()

        assert backend == OverlayBackend.X11_UTILITY_BRIDGE
        warn_wayland_fallback.assert_called_once()

    def test_wayland_without_layer_shell_raises_if_x11_bridge_unavailable(self) -> None:
        with patch(
            "axidev_osk.windows.overlay.always_on_top.sys.platform",
            "linux",
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.is_wayland_session",
            return_value=True,
        ), patch.dict(
            "os.environ",
            {},
            clear=True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.wayland_layer_shell_available",
            return_value=False,
        ):
            with patch(
                "axidev_osk.windows.overlay.always_on_top._configure_x11_bridge_environment",
                return_value=False,
            ):
                with pytest.raises(RuntimeError, match="X11/XWayland fallback backend could not be enabled"):
                    prepare_always_on_top_window_environment()

    def test_wayland_platform_with_xcb_fallback_uses_layer_shell(self) -> None:
        with patch(
            "axidev_osk.windows.overlay.always_on_top.sys.platform",
            "linux",
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.is_wayland_session",
            return_value=True,
        ), patch.dict(
            "os.environ",
            {"QT_QPA_PLATFORM": "wayland;xcb"},
            clear=True,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.wayland_layer_shell_available",
            return_value=True,
        ):
            backend = prepare_always_on_top_window_environment()
            selected_backend = os.environ["AXIDEV_OSK_OVERLAY_BACKEND"]

        assert backend == OverlayBackend.WAYLAND_LAYER_SHELL
        assert selected_backend == "wayland-layer-shell"

    def test_wayland_controller_accepts_x11_bridge_backend(self) -> None:
        window = FakeWindow()

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.X11_UTILITY_BRIDGE,
        ):
            controller = AlwaysOnTopWindowController(window)

        assert controller.backend == OverlayBackend.X11_UTILITY_BRIDGE

    def test_wayland_controller_rejects_non_layer_shell_backend(self) -> None:
        window = FakeWindow()

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            side_effect=RuntimeError("Wayland overlay backend was initialized without layer-shell support."),
        ):
            with pytest.raises(RuntimeError, match="without layer-shell support"):
                AlwaysOnTopWindowController(window)


class TestLayerShellAttach:
    def test_overlay_windows_ask_for_a_layer_surface_before_their_first_show(self) -> None:
        window = FakeWindow()
        visible_when_attached: list[bool] = []

        with patch.object(
            AlwaysOnTopWindowController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.windows.overlay.always_on_top.attach_wayland_layer_shell",
            side_effect=lambda target: visible_when_attached.append(target.isVisible()) or True,
        ) as attach:
            controller = AlwaysOnTopWindowController(window)  # type: ignore[arg-type]
            controller.configure_window()

        attach.assert_called_once_with(window)
        assert visible_when_attached == [False]

    def test_a_window_that_cannot_become_a_layer_surface_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        window = FakeWindow()

        with patch.object(layer_shell, "is_wayland_session", return_value=True), patch.object(
            layer_shell, "_layer_shell_window", return_value=None
        ), expect_logs(caplog, "WARNING", "axidev_osk.platform.layer_shell"):
            attached = layer_shell.attach_wayland_layer_shell(window)  # type: ignore[arg-type]

        assert not attached

    def test_detection_uses_the_per_window_api_without_changing_how_qt_makes_windows(self, subtests: pytest.Subtests) -> None:
        for has_window_get in (True, False):
            with subtests.test(has_window_get=has_window_get), patch.dict("os.environ", {}, clear=True), patch.object(
                layer_shell, "is_wayland_session", return_value=True
            ), patch.object(layer_shell, "_find_layer_shell_plugin_root", return_value=Path("/plugins")), patch.object(
                layer_shell, "_compositor_supports_layer_shell", return_value=True
            ), patch.object(layer_shell, "_layer_shell_plugin_is_compatible", return_value=True), patch.object(
                layer_shell, "layer_shell_interface_path", return_value=Path("/lib/libLayerShellQtInterface.so.6")
            ), patch.object(
                layer_shell, "layer_shell_interface_has_window_get", return_value=has_window_get
            ):
                assert layer_shell.wayland_layer_shell_available() is has_window_get
                assert "QT_WAYLAND_SHELL_INTEGRATION" not in os.environ


class TestHotCornerController:
    @pytest.fixture(autouse=True)
    def _app(self) -> Iterator[None]:
        self.app = qt_app()
        yield
        self.app.closeAllWindows()
        self.app.processEvents()

    @pytest.fixture(autouse=True)
    def _set_up(self) -> None:
        self.dispatcher = Dispatcher()

    def test_initial_fullscreen_configure_preserves_sensor_and_indicator_corner_margins(self, subtests: pytest.Subtests) -> None:
        geometry = QRect(-1920, 100, 1920, 1200)
        for size, margin in ((20, 0), (52, 14)):
            for corner in ScreenCorner:
                with subtests.test(size=size, corner=corner), patch.object(
                    HotCornerOverlayController, "_detect_backend", return_value=OverlayBackend.WAYLAND_LAYER_SHELL
                ), patch("axidev_osk.hot_corner.controller.apply_wayland_layer_shell", return_value=True) as apply:
                    window = FakeWindow()
                    window._minimum_size = window._maximum_size = QSize(size, size)
                    # Reproduce the compositor's first, screen-sized configure.
                    window.resize(1920, 1200)
                    anchors = HotCornerWindowToggleController._corner_anchors(corner)
                    x = geometry.left() + margin if anchors & ANCHOR_LEFT else geometry.right() - size - margin + 1
                    y = geometry.top() + margin if anchors & ANCHOR_TOP else geometry.bottom() - size - margin + 1
                    overlay = HotCornerOverlayController(window)
                    overlay.move_to_anchored(QPoint(x, y), anchors=anchors, screen_geometry=geometry)
                    assert apply.call_args.kwargs["margins"] == QMargins(
                        margin if anchors & ANCHOR_LEFT else 0,
                        margin if anchors & ANCHOR_TOP else 0,
                        margin if anchors & ANCHOR_RIGHT else 0,
                        margin if anchors & ANCHOR_BOTTOM else 0,
                    )

    def test_wayland_helper_uses_explicit_corner_anchors(self) -> None:
        window = FakeWindow()
        with patch.object(
            HotCornerOverlayController,
            "_detect_backend",
            return_value=OverlayBackend.WAYLAND_LAYER_SHELL,
        ), patch(
            "axidev_osk.hot_corner.controller.apply_wayland_layer_shell",
            return_value=True,
        ) as apply_layer_shell:
            overlay = HotCornerOverlayController(window)
            overlay.move_to_anchored(
                QPoint(800, 200),
                anchors=ANCHOR_RIGHT | ANCHOR_TOP,
                screen_geometry=QRect(100, 200, 800, 600),
            )

        assert window.moves[-1] == (800, 200)
        assert apply_layer_shell.call_args.kwargs["anchors"] == ANCHOR_RIGHT | ANCHOR_TOP
        assert apply_layer_shell.call_args.kwargs["margins"] == QMargins(0, 0, 0, 0)
        assert not apply_layer_shell.call_args.kwargs["wants_to_be_on_active_screen"]

    def test_show_indicator_uses_overlay_controller_for_manual_position(self) -> None:
        overlay = FakeOverlayController()
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            screen = FakeScreen(
                QRect(100, 200, 800, 600),
                available_geometry=QRect(100, 240, 800, 560),
            )
            move_count = len(overlay.moves)
            with patch.object(
                controller._indicator,
                "show",
                wraps=controller._indicator.show,
            ) as show_indicator, patch(
                "axidev_osk.hot_corner.controller.QGuiApplication.screenAt",
                return_value=screen,
            ):
                controller._show_indicator(ScreenCorner.TOP_RIGHT, QPoint(899, 200), 0.5)

            assert len(overlay.moves) == move_count + 1
            position, geometry = overlay.moves[-1]
            assert position == QPoint(834, 254)
            assert geometry == QRect(100, 240, 800, 560)
            assert overlay.anchored_moves[-1][1] == ANCHOR_RIGHT | ANCHOR_TOP
            assert overlay.prepare_show_calls == 0
            assert overlay.handle_show_calls == 1
            show_indicator.assert_called_once()
        finally:
            controller.stop()
            controller._indicator.close()

    def test_sensor_position_uses_corner_size(self) -> None:
        overlay = FakeOverlayController()
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(
                self.dispatcher,
                config=hot_corner_config(corner_size_px=24),
            )

        try:
            geometry = QRect(100, 200, 800, 600)
            assert controller._sensor_position(geometry, ScreenCorner.TOP_RIGHT) == QPoint(876, 200)
            assert controller._sensor_position(geometry, ScreenCorner.BOTTOM_LEFT) == QPoint(100, 776)
        finally:
            controller.stop()
            controller._indicator.close()

    def test_cursor_polling_uses_available_screen_corners(self) -> None:
        overlay = FakeOverlayController()
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            screen = FakeScreen(
                QRect(100, 200, 800, 600),
                available_geometry=QRect(100, 240, 800, 560),
            )
            with patch(
                "axidev_osk.hot_corner.controller.QGuiApplication.screenAt",
                return_value=screen,
            ):
                assert controller._detect_corner(QPoint(899, 200)) is None
                assert controller._detect_corner(QPoint(899, 240)) == ScreenCorner.TOP_RIGHT
        finally:
            controller.stop()
            controller._indicator.close()

    def test_cursor_polling_ignores_corners_the_profile_left_out(self) -> None:
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=FakeOverlayController(),
        ):
            controller = HotCornerWindowToggleController(
                self.dispatcher, config=hot_corner_config(), corners=frozenset({"top_left"})
            )

        try:
            screen = FakeScreen(QRect(0, 0, 800, 600))
            with patch("axidev_osk.hot_corner.controller.QGuiApplication.screenAt", return_value=screen):
                assert controller._detect_corner(QPoint(0, 0)) == ScreenCorner.TOP_LEFT
                assert controller._detect_corner(QPoint(799, 0)) is None
                assert controller._detect_corner(QPoint(799, 599)) is None
        finally:
            controller.stop()
            controller._indicator.close()

    def test_x11_hot_corners_use_cursor_polling_without_sensor_windows(self) -> None:
        overlay = FakeOverlayController(backend=OverlayBackend.X11_UTILITY)
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(
                self.dispatcher,
                config=hot_corner_config(corner_size_px=24),
            )

        try:
            assert not controller._use_sensor_windows
            assert controller._sensor_handles == []
        finally:
            controller.stop()
            controller._indicator.close()

    def test_wayland_hot_corners_create_sensor_windows(self) -> None:
        overlay = FakeOverlayController(backend=OverlayBackend.WAYLAND_LAYER_SHELL)
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            assert len(controller._sensor_handles) == len(self.app.screens()) * len(ScreenCorner)
            assert controller._use_sensor_windows
        finally:
            controller.stop()
            controller._indicator.close()

    def test_sensor_windows_use_overlay_controller_for_positions(self) -> None:
        overlay = FakeOverlayController(backend=OverlayBackend.WAYLAND_LAYER_SHELL)
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            assert len(overlay.anchored_moves) == len(self.app.screens()) * len(ScreenCorner)
            assert len(overlay.moves) == len(self.app.screens()) * len(ScreenCorner)
            assert controller._sensor_handles
            assert {anchors for _position, anchors, _geometry in overlay.anchored_moves} == {
                ANCHOR_LEFT | ANCHOR_TOP,
                ANCHOR_RIGHT | ANCHOR_TOP,
                ANCHOR_LEFT | ANCHOR_BOTTOM,
                ANCHOR_RIGHT | ANCHOR_BOTTOM,
            }
            for handle in controller._sensor_handles:
                assert handle.overlay is overlay
        finally:
            controller.stop()
            controller._indicator.close()

    def test_available_geometry_change_repositions_x11_bridge_sensors(self) -> None:
        overlay = FakeOverlayController(backend=OverlayBackend.X11_UTILITY_BRIDGE)
        screen = FakeScreen(
            QRect(100, 200, 800, 600),
            available_geometry=QRect(100, 240, 800, 560),
        )
        app = Mock()
        app.screens.return_value = [screen]
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ), patch(
            "axidev_osk.hot_corner.controller.QGuiApplication.instance",
            return_value=app,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            assert len(overlay.anchored_moves) == len(ScreenCorner)
            screen._available_geometry = QRect(120, 260, 760, 520)

            with patch("axidev_osk.hot_corner.controller.QGuiApplication.instance", return_value=app):
                controller.refresh_screen_configuration()

            changed_moves = overlay.anchored_moves[-len(ScreenCorner) :]
            assert {geometry for _position, _anchors, geometry in changed_moves} == {QRect(120, 260, 760, 520)}
        finally:
            controller.stop()
            controller._indicator.close()

    def test_x11_bridge_hot_corners_create_sensor_windows(self) -> None:
        overlay = FakeOverlayController(backend=OverlayBackend.X11_UTILITY_BRIDGE)
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            assert len(controller._sensor_handles) == len(self.app.screens()) * len(ScreenCorner)
        finally:
            controller.stop()
            controller._indicator.close()

    def test_unplug_replug_reconciles_sensors_and_cancels_active_dwell(self) -> None:
        first = FakeScreen(QRect(0, 0, 1920, 1080), name="first")
        second = FakeScreen(QRect(1920, 0, 800, 600), name="second")
        app = Mock()
        app.screens.return_value = [first, second]
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            side_effect=lambda _window: FakeOverlayController(OverlayBackend.WAYLAND_LAYER_SHELL),
        ), patch("axidev_osk.hot_corner.controller.QGuiApplication.instance", return_value=app):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())
            try:
                controller.start()
                first_handles = [h for h in controller._sensor_handles if h.screen is first]
                second_handles = [h for h in controller._sensor_handles if h.screen is second]
                controller._sensor_entered(second_handles[0])
                assert controller._active_screen_name == "second"
                assert controller._indicator_overlay.screen is second

                app.screens.return_value = [first]
                controller.refresh_screen_configuration()

                assert controller._sensor_handles == first_handles
                assert controller._active_screen_name is None
                assert not controller._indicator.isVisible()
                for handle in second_handles:
                    assert handle.overlay.released
                    assert not handle.window.isVisible()
                for handle in first_handles:
                    assert handle.window.isVisible()
                    assert handle.overlay.screen is first

                # A reconnected connector is a new QScreen, even with the same name.
                reconnected = FakeScreen(QRect(-800, 0, 800, 600), name="second")
                app.screens.return_value = [first, reconnected]
                controller.refresh_screen_configuration()
                assert len(controller._sensor_handles) == 8
                assert controller._sensor_handles[:4] == first_handles
                for handle in controller._sensor_handles[4:]:
                    assert handle.screen is reconnected
                    assert handle.overlay.screen is reconnected
                    assert handle.window.isVisible()

                controller.stop()
                app.screens.return_value = []
                controller.refresh_screen_configuration()
                assert controller._sensor_handles == []
                app.screens.return_value = [first]
                controller.refresh_screen_configuration()
                assert len(controller._sensor_handles) == 4
                assert all(not h.window.isVisible() for h in controller._sensor_handles)
            finally:
                controller.stop()
                for handle in controller._sensor_handles:
                    handle.window.deleteLater()
                controller._indicator.deleteLater()

    def test_a_screen_replaced_under_the_same_name_gets_new_sensors(self) -> None:
        app = Mock()
        app.screenRemoved = FakeSignal()
        app.screens.return_value = [old := FakeScreen(QRect(0, 0, 800, 600), name="only")]
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            side_effect=lambda _window: FakeOverlayController(OverlayBackend.WAYLAND_LAYER_SHELL),
        ), patch("axidev_osk.hot_corner.controller.QGuiApplication.instance", return_value=app):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())
            try:
                controller.start()
                before = list(controller._sensor_handles)

                # Both changes reach the controller as one notification, after the replacement is connected.
                app.screenRemoved.emit(old)
                app.screens.return_value = [FakeScreen(QRect(0, 0, 800, 600), name="only")]
                controller.refresh_screen_configuration()

                assert len(controller._sensor_handles) == len(ScreenCorner)
                assert not any(handle in before for handle in controller._sensor_handles)
                assert all(handle.window.isVisible() for handle in controller._sensor_handles)
            finally:
                controller.stop()
                controller._indicator.deleteLater()

    def test_sensor_window_polling_uses_active_sensor(self) -> None:
        overlay = FakeOverlayController(backend=OverlayBackend.X11_UTILITY_BRIDGE)
        with patch(
            "axidev_osk.hot_corner.controller.configure_hot_corner_overlay",
            return_value=overlay,
        ):
            controller = HotCornerWindowToggleController(self.dispatcher, config=hot_corner_config())

        try:
            with patch.object(controller, "_poll_active_sensor") as poll_active_sensor, patch.object(
                controller,
                "_poll_cursor",
            ) as poll_cursor:
                controller._poll()

            poll_active_sensor.assert_called_once()
            poll_cursor.assert_not_called()
        finally:
            controller.stop()
            controller._indicator.close()

    def test_configure_hot_corner_window_requests_shadowless_flags(self) -> None:
        indicator_window = FakeWindow()
        sensor_window = FakeWindow()

        _configure_hot_corner_window(indicator_window, accepts_input=False)
        _configure_hot_corner_window(sensor_window, accepts_input=True)

        assert (Qt.WindowType.FramelessWindowHint, True) in indicator_window.flags
        assert (Qt.WindowType.NoDropShadowWindowHint, True) in indicator_window.flags
        assert (Qt.WindowType.WindowTransparentForInput, True) in indicator_window.flags

        assert (Qt.WindowType.FramelessWindowHint, True) in sensor_window.flags
        assert (Qt.WindowType.NoDropShadowWindowHint, True) in sensor_window.flags
        assert (Qt.WindowType.WindowTransparentForInput, True) not in sensor_window.flags
