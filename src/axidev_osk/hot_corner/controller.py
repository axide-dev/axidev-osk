"""Hot-corner sensing, and the built-in rest-then-fire trigger, reported as runtime events.

A profile's ``hot_corners`` attachment configures which corners are
watched and how the indicator looks. The pointer reaching and leaving a
watched corner is reported as ``hot_corner.entered`` and ``hot_corner.left``.
With ``fires_on_rest``, the built-in trigger also reports
``hot_corner.triggered`` once the pointer rested there for ``dwell_ms``,
showing its progress on the indicator; a profile can turn it off and decide
from the entered and left reports instead. The controller only drives its own
sensors and indicator overlays.

Sensing is a built-in because only the engine can watch screen corners on
every platform: on Wayland a client cannot read the pointer outside its own
surfaces, so each corner gets a small layer-shell sensor surface.

Internally, the controller picks one of two strategies based on the
detected overlay backend:

- A polling strategy that samples the cursor position (X11 native /
  fallback paths).
- A sensor-window strategy that places small layer-shell or X11 utility
  windows in each corner of every screen and reacts to enter/leave
  events (Wayland layer-shell or X11 utility-bridge backends).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol, cast

from PySide6.QtCore import QMargins, QObject, QPoint, QRect, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPaintEvent, QPen, QScreen
from PySide6.QtWidgets import QWidget

from ..config.models import HotCornerConfig
from ..platform.layer_shell import (
    ANCHOR_BOTTOM,
    ANCHOR_LEFT,
    ANCHOR_RIGHT,
    ANCHOR_TOP,
    KEYBOARD_INTERACTIVITY_NONE,
    LAYER_OVERLAY,
    apply_wayland_layer_shell,
    attach_wayland_layer_shell,
)
from ..platform.overlay import OverlayBackend, qt_platform_name, read_selected_overlay_backend
from ..runtime.app_messages import hot_corner_entered, hot_corner_left, hot_corner_triggered
from ..runtime.dispatcher import Dispatcher
from ..runtime.names import ScreenCorner


def _configure_hot_corner_window(window: QWidget, *, accepts_input: bool) -> None:
    window.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    window.setWindowFlag(Qt.WindowType.Tool, True)
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
    window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
    if not accepts_input:
        window.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)


def configure_hot_corner_overlay(window: QWidget) -> "HotCornerOverlayController":
    """Configure ``window`` for hot-corner overlay behavior."""

    controller = HotCornerOverlayController(window)
    controller.configure_window()
    return controller


class HotCornerOverlayController:
    """Platform-specific overlay controller for hot-corner helper windows."""

    def __init__(self, window: QWidget) -> None:
        self._window = window
        self._backend = self._detect_backend()
        self._layer_shell_attempts = 0
        self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_BOTTOM
        self._layer_shell_margins = QMargins(0, 0, 0, 0)
        self._layer_shell_position_initialized = False
        self._released = False

    @property
    def backend(self) -> OverlayBackend:
        """Overlay backend selected for the managed helper window."""

        return self._backend

    def configure_window(self) -> None:
        """Apply non-activating overlay window flags."""

        self._window.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._window.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)

        if self._backend in {
            OverlayBackend.WAYLAND_LAYER_SHELL,
            OverlayBackend.X11_UTILITY,
            OverlayBackend.X11_UTILITY_BRIDGE,
        }:
            self._window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)

        if self._backend in {OverlayBackend.X11_UTILITY, OverlayBackend.X11_UTILITY_BRIDGE}:
            self._window.setWindowFlag(Qt.WindowType.Tool, True)
            self._window.setAttribute(Qt.WidgetAttribute.WA_X11DoNotAcceptFocus, True)

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            attach_wayland_layer_shell(self._window)

    def set_screen(self, screen: QScreen) -> None:
        """Bind a helper to its corner's output rather than the active output."""

        if self._window.screen() is not screen:
            self._window.setScreen(screen)

    def release_resources(self) -> None:
        """Cancel pending setup retries before deleting a sensor window."""

        self._released = True

    def move_to(self, position: QPoint, *, screen_geometry: QRect | None = None) -> None:
        """Move the helper window to an absolute screen position."""

        target = QPoint(position)
        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            geometry = QRect(screen_geometry) if screen_geometry is not None else self._current_screen_geometry()
            self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_TOP
            self._layer_shell_margins = QMargins(
                target.x() - geometry.x(),
                target.y() - geometry.y(),
                0,
                0,
            )
            self._layer_shell_position_initialized = True
            self._window.move(target)
            self._sync_wayland_layer_shell()
            return

        self._window.move(target)

    def move_to_anchored(
        self,
        position: QPoint,
        *,
        anchors: int,
        screen_geometry: QRect | None = None,
    ) -> None:
        """Move the helper relative to explicit layer-shell edges when available."""

        if self._backend != OverlayBackend.WAYLAND_LAYER_SHELL:
            self.move_to(position, screen_geometry=screen_geometry)
            return

        target = QPoint(position)
        geometry = QRect(screen_geometry) if screen_geometry is not None else self._current_screen_geometry()
        # The initial layer-shell configure can temporarily resize a fixed-size
        # helper to the whole output. Use its declared bounds while Qt settles
        # that configure, otherwise right/bottom margins become negative.
        size = QSize(self._window.width(), self._window.height()).boundedTo(
            self._window.maximumSize()
        ).expandedTo(self._window.minimumSize())
        left_margin = target.x() - geometry.x() if anchors & ANCHOR_LEFT else 0
        top_margin = target.y() - geometry.y() if anchors & ANCHOR_TOP else 0
        right_margin = geometry.right() - target.x() - size.width() + 1 if anchors & ANCHOR_RIGHT else 0
        bottom_margin = geometry.bottom() - target.y() - size.height() + 1 if anchors & ANCHOR_BOTTOM else 0

        self._layer_shell_anchors = anchors
        self._layer_shell_margins = QMargins(left_margin, top_margin, right_margin, bottom_margin)
        self._layer_shell_position_initialized = True
        self._window.move(target)
        self._sync_wayland_layer_shell()

    def handle_show(self) -> bool:
        """Apply backend-specific show-time configuration."""

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            return self._apply_wayland_layer_shell_if_needed()
        return True

    def _detect_backend(self) -> OverlayBackend:
        platform = qt_platform_name()
        selected = read_selected_overlay_backend()
        if platform == "wayland" and selected == OverlayBackend.WAYLAND_LAYER_SHELL:
            return selected
        if platform == "xcb":
            return OverlayBackend.X11_UTILITY_BRIDGE if selected == OverlayBackend.X11_UTILITY_BRIDGE else OverlayBackend.X11_UTILITY
        return selected or OverlayBackend.NATIVE

    def _apply_wayland_layer_shell_if_needed(self) -> bool:
        if self._released:
            return False
        if self._sync_wayland_layer_shell():
            return True
        if self._layer_shell_attempts < 5:
            self._layer_shell_attempts += 1
            QTimer.singleShot(50, self._apply_wayland_layer_shell_if_needed)
        return False

    def _sync_wayland_layer_shell(self) -> bool:
        if not self._layer_shell_position_initialized:
            self._layer_shell_position_initialized = True
        return apply_wayland_layer_shell(
            self._window,
            anchors=self._layer_shell_anchors,
            layer=LAYER_OVERLAY,
            keyboard_interactivity=KEYBOARD_INTERACTIVITY_NONE,
            activate_on_show=False,
            wants_to_be_on_active_screen=False,
            exclusion_zone=0,
            margins=self._layer_shell_margins,
        )

    def _current_screen_geometry(self) -> QRect:
        screen = self._window.screen()
        if screen is None:
            app = cast("QGuiApplication | None", QGuiApplication.instance())
            screen = app.primaryScreen() if app is not None else None
        if screen is None:
            return QRect(0, 0, 1920, 1080)
        return screen.geometry()


def _connected_screens() -> list[QScreen]:
    app = cast("QGuiApplication | None", QGuiApplication.instance())
    return app.screens() if app is not None else []


def _connected_screen(name: str | None) -> QScreen | None:
    """Look a screen up by name each time it is used.

    PySide ties a ``QScreen`` object to the first window whose ``screen()``
    returned it, and invalidates that object with the window while the screen
    stays connected. Never keep a ``QScreen`` between events.
    """

    return next((screen for screen in _connected_screens() if screen.name() == name), None)


class HotCornerOverlay(Protocol):
    """Overlay operations used by indicator and sensor windows."""

    @property
    def backend(self) -> OverlayBackend: ...

    def handle_show(self) -> bool: ...

    def move_to(self, position: QPoint, *, screen_geometry: QRect | None = None) -> None: ...

    def move_to_anchored(
        self,
        position: QPoint,
        *,
        anchors: int,
        screen_geometry: QRect | None = None,
    ) -> None: ...

    def set_screen(self, screen: QScreen) -> None: ...

    def release_resources(self) -> None: ...


@dataclass(slots=True)
class HotCornerSensorHandle:
    """Runtime objects owned for a single hot-corner sensor window.

    Attributes:
        corner: Corner observed by the sensor window.
        screen_name: Name of the screen that hosts the sensor window.
        window: Input sensor widget.
        overlay: Platform overlay controller for the sensor widget.
    """

    corner: ScreenCorner
    screen_name: str
    window: "HotCornerSensorWindow"
    overlay: HotCornerOverlay

    @property
    def screen(self) -> QScreen | None:
        """The hosting screen, or ``None`` once it is disconnected."""

        return _connected_screen(self.screen_name)


class HotCornerIndicator(QWidget):
    """Small visual progress indicator shown during hot-corner dwell."""

    def __init__(
        self,
        *,
        config: HotCornerConfig,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._progress = 0.0
        self._config = config

        self.setFixedSize(QSize(config.indicator_size_px, config.indicator_size_px))
        _configure_hot_corner_window(self, accepts_input=False)

    def set_progress(self, progress: float) -> None:
        """Set dwell progress as a value clamped between 0.0 and 1.0."""

        clamped_progress = max(0.0, min(progress, 1.0))
        if abs(clamped_progress - self._progress) < 0.001:
            return
        self._progress = clamped_progress
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint the circular dwell progress indicator."""

        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        config = self._config
        whole = QRectF(self.rect())
        disc = config.indicator_disc_inset_px
        ring = config.indicator_ring_inset_px
        center = config.indicator_center_inset_px
        bounds = whole.adjusted(ring, ring, -ring, -ring)
        center_bounds = whole.adjusted(center, center, -center, -center)
        shell_fill = QColor(config.indicator_background)
        shell_edge = QColor(config.indicator_track)
        active_edge = QColor(config.indicator_progress)
        active_fill = QColor(config.indicator_center)
        start = config.indicator_center_start_opacity
        active_fill.setAlpha(round(active_fill.alpha() * (start + (1 - start) * self._progress)))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shell_fill)
        painter.drawEllipse(whole.adjusted(disc, disc, -disc, -disc))

        track_pen = QPen(shell_edge, config.indicator_track_width_px)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(bounds)

        progress_pen = QPen(active_edge, config.indicator_progress_width_px)
        progress_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(progress_pen)
        painter.drawArc(bounds, 90 * 16, int(-360 * self._progress * 16))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(active_fill)
        painter.drawEllipse(center_bounds)


class HotCornerSensorWindow(QWidget):
    """Input sensor window that emits enter/leave signals for one corner."""

    entered = Signal()
    left = Signal()

    def __init__(self, *, size_px: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(QSize(size_px, size_px))
        _configure_hot_corner_window(self, accepts_input=True)

    def enterEvent(self, event: object) -> None:
        """Emit ``entered`` when the pointer enters the sensor."""

        del event
        self.entered.emit()

    def leaveEvent(self, event: object) -> None:
        """Emit ``left`` when the pointer leaves the sensor."""

        del event
        self.left.emit()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Suppress painting; the sensor is input-only."""

        del event


class HotCornerWindowToggleController(QObject):
    """Drives hot-corner dwell timers and emits runtime trigger events.

    TEMPORARY: this controller still owns platform-specific sensor and
    indicator overlays. Dwell completion is routed through the runtime
    dispatcher so application visibility remains a WindowManager concern.

    Side effects:
        Owns timers, indicator/sensor windows, and dispatches
        ``hot_corner.triggered`` when a dwell completes.
    """

    def __init__(
        self,
        dispatcher: Dispatcher,
        *,
        config: HotCornerConfig,
        corners: frozenset[str] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._dispatcher = dispatcher
        self._config = config
        self._corners = frozenset(corner for corner in ScreenCorner if corners is None or corner.value in corners)
        self._active_corner: ScreenCorner | None = None
        self._active_screen_name: str | None = None
        self._entered_at = 0.0
        self._triggered_corner: ScreenCorner | None = None
        self._indicator = HotCornerIndicator(config=self._config)
        self._indicator_overlay = configure_hot_corner_overlay(self._indicator)
        self._sensor_handles: list[HotCornerSensorHandle] = []
        self._use_sensor_windows = self._indicator_overlay.backend in {
            OverlayBackend.WAYLAND_LAYER_SHELL,
            OverlayBackend.X11_UTILITY_BRIDGE,
        }
        if self._use_sensor_windows:
            self._sensor_handles = self._create_sensor_handles()

        self._timer = QTimer(self)
        self._timer.setInterval(self._config.poll_interval_ms)
        self._timer.timeout.connect(self._poll)

    def start(self) -> None:
        """Start hot-corner sensing and dwell polling."""

        app = cast("QGuiApplication | None", QGuiApplication.instance())
        if app is not None:
            app.screenRemoved.connect(self._screen_removed)
        self.refresh_screen_configuration()
        self._show_sensor_windows()
        self._timer.start()

    def stop(self) -> None:
        """Stop sensing, hide helper windows, and clear dwell state."""

        app = cast("QGuiApplication | None", QGuiApplication.instance())
        if app is not None and self._timer.isActive():
            app.screenRemoved.disconnect(self._screen_removed)
        self._timer.stop()
        self._indicator.hide()
        self._hide_sensor_windows()
        self._reset_corner_tracking()

    def release(self) -> None:
        """Delete the stopped controller and its helper windows; it cannot start again."""

        for name in {handle.screen_name for handle in self._sensor_handles}:
            self._release_sensors(name)
        self._indicator_overlay.release_resources()
        self._indicator.deleteLater()
        self.deleteLater()

    def _poll(self) -> None:
        if self._use_sensor_windows:
            self._poll_active_sensor()
            return
        self._poll_cursor()

    def refresh_screen_configuration(self) -> None:
        """Reconcile sensors with current outputs after a runtime notification."""

        self._indicator.hide()
        self._reset_corner_tracking()
        if not self._use_sensor_windows:
            return
        screens = _connected_screens()
        names = {screen.name() for screen in screens}
        for name in {handle.screen_name for handle in self._sensor_handles} - names:
            self._release_sensors(name)
        known = {handle.screen_name for handle in self._sensor_handles}
        self._sensor_handles += self._create_sensor_handles([screen for screen in screens if screen.name() not in known])
        if self._timer.isActive():
            self._show_sensor_windows()
        else:
            for handle in self._sensor_handles:
                self._position_sensor_window(handle)

    def _screen_removed(self, screen: QScreen) -> None:
        # A screen that comes back under the same name is a new output, which the old surfaces cannot use.
        self._release_sensors(screen.name())

    def _release_sensors(self, screen_name: str) -> None:
        released = [handle for handle in self._sensor_handles if handle.screen_name == screen_name]
        self._sensor_handles = [handle for handle in self._sensor_handles if handle.screen_name != screen_name]
        for handle in released:
            handle.overlay.release_resources()
            handle.window.entered.disconnect()
            handle.window.left.disconnect()
            handle.window.hide()
            handle.window.deleteLater()

    def _poll_cursor(self) -> None:
        cursor_pos = QCursor.pos()
        corner = self._detect_corner(cursor_pos)
        if corner is None:
            self._indicator.hide()
            if self._active_corner is not None:
                self._dispatcher.post(hot_corner_left(self._active_corner.value))
            self._reset_corner_tracking()
            return

        now = time.monotonic()
        if corner != self._active_corner:
            if self._active_corner is not None:
                self._dispatcher.post(hot_corner_left(self._active_corner.value))
            self._dispatcher.post(hot_corner_entered(corner.value))
            self._active_corner = corner
            self._entered_at = now
            self._triggered_corner = None
            if self._config.fires_on_rest:
                self._show_indicator(corner, cursor_pos, 0.0)
            return

        if not self._config.fires_on_rest:
            return

        if self._triggered_corner == corner:
            self._indicator.hide()
            return

        elapsed_ms = (now - self._entered_at) * 1000
        progress = elapsed_ms / max(1, self._config.dwell_ms)
        self._show_indicator(corner, cursor_pos, progress)
        if elapsed_ms < self._config.dwell_ms:
            return

        self._triggered_corner = corner
        self._indicator.hide()
        self._emit_hot_corner_triggered(corner)

    def _poll_active_sensor(self) -> None:
        screen = _connected_screen(self._active_screen_name)
        if self._active_corner is None or screen is None or not self._config.fires_on_rest:
            self._indicator.hide()
            return

        now = time.monotonic()
        if self._triggered_corner == self._active_corner:
            self._indicator.hide()
            return

        elapsed_ms = (now - self._entered_at) * 1000
        progress = elapsed_ms / max(1, self._config.dwell_ms)
        self._show_indicator_for_screen(self._active_corner, screen, progress)
        if elapsed_ms < self._config.dwell_ms:
            return

        self._triggered_corner = self._active_corner
        self._indicator.hide()
        self._emit_hot_corner_triggered(self._active_corner)

    def _emit_hot_corner_triggered(self, corner: ScreenCorner) -> None:
        self._dispatcher.dispatch(hot_corner_triggered(corner.value))

    def _reset_corner_tracking(self) -> None:
        self._active_corner = None
        self._active_screen_name = None
        self._entered_at = 0.0
        self._triggered_corner = None

    def _detect_corner(self, cursor_pos: QPoint) -> ScreenCorner | None:
        screen = QGuiApplication.screenAt(cursor_pos)
        if screen is None:
            app = cast("QGuiApplication | None", QGuiApplication.instance())
            screen = app.primaryScreen() if app is not None else None
        if screen is None:
            return None

        geometry = screen.availableGeometry()
        if not geometry.contains(cursor_pos):
            return None
        corner_size = max(1, self._config.corner_size_px)
        x = cursor_pos.x()
        y = cursor_pos.y()

        in_left = x <= geometry.left() + corner_size - 1
        in_right = x >= geometry.right() - corner_size + 1
        in_top = y <= geometry.top() + corner_size - 1
        in_bottom = y >= geometry.bottom() - corner_size + 1

        corner = None
        if in_left and in_top:
            corner = ScreenCorner.TOP_LEFT
        elif in_right and in_top:
            corner = ScreenCorner.TOP_RIGHT
        elif in_left and in_bottom:
            corner = ScreenCorner.BOTTOM_LEFT
        elif in_right and in_bottom:
            corner = ScreenCorner.BOTTOM_RIGHT
        return corner if corner in self._corners else None

    def _show_indicator(
        self,
        corner: ScreenCorner,
        cursor_pos: QPoint,
        progress: float,
    ) -> None:
        screen = QGuiApplication.screenAt(cursor_pos)
        if screen is None:
            app = cast("QGuiApplication | None", QGuiApplication.instance())
            screen = app.primaryScreen() if app is not None else None
        if screen is None:
            self._indicator.hide()
            return

        self._show_indicator_for_screen(corner, screen, progress)

    def _show_indicator_for_screen(
        self,
        corner: ScreenCorner,
        screen: QScreen,
        progress: float,
    ) -> None:
        if self._indicator.screen() is not screen:
            self._indicator.hide()
        self._indicator_overlay.set_screen(screen)
        geometry = self._usable_geometry(screen, self._indicator_overlay)
        self._indicator_overlay.move_to_anchored(
            self._indicator_position(geometry, corner),
            anchors=self._corner_anchors(corner),
            screen_geometry=geometry,
        )
        self._indicator.set_progress(progress)
        if not self._indicator.isVisible():
            self._indicator.show()
        self._indicator_overlay.handle_show()

    def _indicator_position(self, geometry: QRect, corner: ScreenCorner) -> QPoint:
        size = self._config.indicator_size_px
        margin = self._config.indicator_margin_px

        if corner == ScreenCorner.TOP_LEFT:
            return QPoint(geometry.left() + margin, geometry.top() + margin)
        if corner == ScreenCorner.TOP_RIGHT:
            return QPoint(geometry.right() - size - margin + 1, geometry.top() + margin)
        if corner == ScreenCorner.BOTTOM_LEFT:
            return QPoint(geometry.left() + margin, geometry.bottom() - size - margin + 1)
        return QPoint(geometry.right() - size - margin + 1, geometry.bottom() - size - margin + 1)

    def _sensor_position(self, geometry: QRect, corner: ScreenCorner) -> QPoint:
        size = max(1, self._config.corner_size_px)

        if corner == ScreenCorner.TOP_LEFT:
            return QPoint(geometry.left(), geometry.top())
        if corner == ScreenCorner.TOP_RIGHT:
            return QPoint(geometry.right() - size + 1, geometry.top())
        if corner == ScreenCorner.BOTTOM_LEFT:
            return QPoint(geometry.left(), geometry.bottom() - size + 1)
        return QPoint(geometry.right() - size + 1, geometry.bottom() - size + 1)

    @staticmethod
    def _corner_anchors(corner: ScreenCorner) -> int:
        if corner == ScreenCorner.TOP_LEFT:
            return ANCHOR_LEFT | ANCHOR_TOP
        if corner == ScreenCorner.TOP_RIGHT:
            return ANCHOR_RIGHT | ANCHOR_TOP
        if corner == ScreenCorner.BOTTOM_LEFT:
            return ANCHOR_LEFT | ANCHOR_BOTTOM
        return ANCHOR_RIGHT | ANCHOR_BOTTOM

    @staticmethod
    def _usable_geometry(screen: QScreen, overlay: HotCornerOverlay) -> QRect:
        if overlay.backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            # Edge anchors let the compositor account for other surfaces' reserved space.
            return screen.geometry()
        return screen.availableGeometry()

    def _create_sensor_handles(self, screens: list[QScreen] | None = None) -> list[HotCornerSensorHandle]:
        handles: list[HotCornerSensorHandle] = []
        if screens is None:
            screens = _connected_screens()
        for screen in screens:
            for corner in ScreenCorner:
                if corner not in self._corners:
                    continue
                sensor_window = HotCornerSensorWindow(size_px=self._config.corner_size_px)
                overlay = configure_hot_corner_overlay(sensor_window)
                handle = HotCornerSensorHandle(
                    corner=corner,
                    screen_name=screen.name(),
                    window=sensor_window,
                    overlay=overlay,
                )
                sensor_window.entered.connect(lambda handle=handle: self._sensor_entered(handle))
                sensor_window.left.connect(lambda handle=handle: self._sensor_left(handle))
                self._position_sensor_window(handle)
                handles.append(handle)
        return handles

    def _show_sensor_windows(self) -> None:
        for handle in self._sensor_handles:
            self._position_sensor_window(handle)
            if not handle.window.isVisible():
                handle.window.show()
            handle.overlay.handle_show()

    def _hide_sensor_windows(self) -> None:
        for handle in self._sensor_handles:
            handle.window.hide()

    def _position_sensor_window(self, handle: HotCornerSensorHandle) -> None:
        screen = handle.screen
        if screen is None:
            return
        handle.overlay.set_screen(screen)
        geometry = self._usable_geometry(screen, handle.overlay)
        handle.overlay.move_to_anchored(
            self._sensor_position(geometry, handle.corner),
            anchors=self._corner_anchors(handle.corner),
            screen_geometry=geometry,
        )

    def _sensor_entered(self, handle: HotCornerSensorHandle) -> None:
        if self._triggered_corner == handle.corner and self._active_screen_name == handle.screen_name:
            return

        self._dispatcher.post(hot_corner_entered(handle.corner.value))
        self._active_corner = handle.corner
        self._active_screen_name = handle.screen_name
        self._entered_at = time.monotonic()
        self._triggered_corner = None
        screen = handle.screen
        if self._config.fires_on_rest and screen is not None:
            self._show_indicator_for_screen(handle.corner, screen, 0.0)

    def _sensor_left(self, handle: HotCornerSensorHandle) -> None:
        if self._active_corner != handle.corner or self._active_screen_name != handle.screen_name:
            return
        self._dispatcher.post(hot_corner_left(handle.corner.value))
        self._indicator.hide()
        self._reset_corner_tracking()
