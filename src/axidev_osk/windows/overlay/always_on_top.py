"""Cross-platform "always on top" overlay backend dispatch.

Selects an overlay strategy per platform/session — Wayland layer-shell,
X11 utility windows (or the bridge variant), native Windows flags, and a generic Qt fallback — behind a single
``OverlayBackend`` enum. Platform-specific branching is contained here
so callers stay platform-agnostic.

Per the project's architectural rules, platform branching lives only in
leaf intent-named functions; higher-level callers should pick a backend
from ``OverlayBackend`` and let this module map to the right primitive.
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import sys
from collections.abc import Callable
from typing import TypeVar, cast

from PySide6.QtCore import QMargins, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QWidget

# AlwaysOnTopWindowConfig is a pure data record and lives in the config layer
# so config files (and a future Lua config) can build it without importing
# Qt-bound modules. It is re-exported here for the overlay's callers.
from ...config.models import AlwaysOnTopWindowConfig
from ...platform.overlay import (
    OVERLAY_BACKEND_ENV,
    OVERLAY_DEBUG_ENV,
    OverlayBackend,
    qt_platform_name,
    read_selected_overlay_backend,
)

from ...platform.layer_shell import (
    ANCHOR_BOTTOM,
    ANCHOR_LEFT,
    ANCHOR_RIGHT,
    ANCHOR_TOP,
    KEYBOARD_INTERACTIVITY_NONE,
    LAYER_OVERLAY,
    apply_wayland_layer_shell,
    attach_wayland_layer_shell,
    find_qt_platform_plugin_root,
    is_wayland_session,
    prepend_plugin_root,
    update_wayland_layer_shell_margins,
    wayland_layer_shell_available,
)
from ...platform.kwin_input_panel import attach_kwin_input_panel


TWindow = TypeVar("TWindow", bound=QWidget)


_logger = logging.getLogger(__name__)

_GWL_EXSTYLE = -20
_WM_NCACTIVATE = 0x0086
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_NOACTIVATE = 0x08000000


def _set_windows_taskbar_style(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    get_window_long_ptr = ctypes.windll.user32.GetWindowLongPtrW
    get_window_long_ptr.argtypes = [ctypes.c_void_p, ctypes.c_int]
    get_window_long_ptr.restype = ctypes.c_ssize_t
    set_window_long_ptr = ctypes.windll.user32.SetWindowLongPtrW
    set_window_long_ptr.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    set_window_long_ptr.restype = ctypes.c_ssize_t
    current_style = get_window_long_ptr(hwnd, _GWL_EXSTYLE)
    taskbar_style = (current_style | _WS_EX_APPWINDOW | _WS_EX_NOACTIVATE) & ~_WS_EX_TOOLWINDOW
    if taskbar_style != current_style:
        set_window_long_ptr(hwnd, _GWL_EXSTYLE, taskbar_style)


def _set_windows_native_chrome_inactive(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    send_message = ctypes.windll.user32.SendMessageW
    send_message.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send_message.restype = ctypes.c_ssize_t
    send_message(hwnd, _WM_NCACTIVATE, 0, 0)


def prepare_always_on_top_window_environment(
    *,
    prefer_layer_shell: bool = True,
    prefer_x11_bridge: bool = True,
) -> OverlayBackend:
    """Select and configure the best overlay backend for the current session."""

    if sys.platform == "win32":
        return _set_overlay_backend(OverlayBackend.WINDOWS_NATIVE)

    if not sys.platform.startswith("linux"):
        return _set_overlay_backend(OverlayBackend.NATIVE)

    forced_platforms = _qt_platform_entries(os.environ.get("QT_QPA_PLATFORM", ""))
    if forced_platforms[:1] == ["xcb"]:
        if is_wayland_session():
            return _set_overlay_backend(OverlayBackend.X11_UTILITY_BRIDGE)
        return _set_overlay_backend(OverlayBackend.X11_UTILITY)

    if forced_platforms and "wayland" not in forced_platforms:
        return _set_overlay_backend(OverlayBackend.NATIVE)

    if os.environ.get("WAYLAND_SOCKET"):
        os.environ["QT_QPA_PLATFORM"] = "wayland"
        os.environ["QT_WAYLAND_USE_BYPASSWINDOWMANAGERHINT"] = "1"
        return _set_overlay_backend(OverlayBackend.WAYLAND_INPUT_PANEL)

    if not is_wayland_session():
        if os.environ.get("DISPLAY"):
            return _set_overlay_backend(OverlayBackend.X11_UTILITY)
        return _set_overlay_backend(OverlayBackend.NATIVE)

    if os.environ.get("QT_WAYLAND_SHELL_INTEGRATION") == "layer-shell":
        return _set_overlay_backend(OverlayBackend.WAYLAND_LAYER_SHELL)

    if prefer_layer_shell and wayland_layer_shell_available():
        return _set_overlay_backend(OverlayBackend.WAYLAND_LAYER_SHELL)

    if prefer_x11_bridge and _configure_x11_bridge_environment():
        _warn_wayland_fallback(
            "Wayland layer-shell support is unavailable; falling back to the X11/XWayland overlay backend."
        )
        return _set_overlay_backend(OverlayBackend.X11_UTILITY_BRIDGE)

    raise RuntimeError(
        "Wayland overlay support requires a compatible Qt layer-shell plugin, and the X11/XWayland fallback backend could not be enabled."
    )


def configure_always_on_top_window(
    window: QWidget,
    *,
    config: AlwaysOnTopWindowConfig | None = None,
) -> "AlwaysOnTopWindowController":
    """Configure ``window`` as an always-on-top overlay."""

    controller = AlwaysOnTopWindowController(window, config=config)
    controller.configure_window()
    return controller


def configure_plain_window(window: QWidget) -> "PlainWindowController":
    """Configure ``window`` with normal desktop window behavior."""

    controller = PlainWindowController(window)
    controller.configure_window()
    return controller


def create_always_on_top_window(
    window_factory: Callable[[], TWindow],
    *,
    config: AlwaysOnTopWindowConfig | None = None,
) -> tuple[TWindow, "AlwaysOnTopWindowController"]:
    """Create a window and configure it as an always-on-top overlay."""

    window = window_factory()
    controller = configure_always_on_top_window(window, config=config)
    return window, controller


class AlwaysOnTopWindowController:
    """Backend-aware controller for a managed overlay window."""

    def __init__(
        self,
        window: QWidget,
        *,
        config: AlwaysOnTopWindowConfig | None = None,
    ) -> None:
        self._window = window
        self._config = config or AlwaysOnTopWindowConfig()
        self._backend = self._detect_backend()
        self._layer_shell_attempts = 0
        self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_BOTTOM
        self._layer_shell_margins = QMargins(0, 0, 0, 0)
        self._layer_shell_left_margin = 0
        self._layer_shell_bottom_margin = 0
        self._layer_shell_position_initialized = False
        self._layer_shell_pending_move_x = 0
        self._layer_shell_pending_move_y = 0
        self._layer_shell_move_scheduled = False
        self._floating_position_initialized = False
        # Where a resize moved the window to keep it on its screen, and the corner it left.
        self._displaced: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._show_adjustments_applied = False
        self._layer_shell_startup_refresh_applied = False
        self._input_panel_attachment = None
        self._screen_handle = None
        self._mapped_screen_name: str | None = None

    @property
    def backend(self) -> OverlayBackend:
        """Overlay backend selected for the managed window."""

        return self._backend

    @property
    def uses_custom_chrome(self) -> bool:
        """Whether this backend requires app-provided frameless chrome."""

        return self._backend in {
            OverlayBackend.WAYLAND_INPUT_PANEL,
            OverlayBackend.WAYLAND_LAYER_SHELL,
            OverlayBackend.X11_UTILITY,
            OverlayBackend.X11_UTILITY_BRIDGE,
        }

    @property
    def uses_runtime_pointer_drag(self) -> bool:
        """Whether title-bar movement comes from compositor pointer events."""

        return self._backend == OverlayBackend.WAYLAND_LAYER_SHELL

    def configure_window(self) -> None:
        """Apply base Qt flags and attributes for overlay behavior."""

        self._window.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._window.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)

        if self._backend == OverlayBackend.WAYLAND_INPUT_PANEL:
            self._window.setWindowFlag(Qt.WindowType.BypassWindowManagerHint, True)

        if self.uses_custom_chrome:
            self._window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)

        if self._backend in {OverlayBackend.X11_UTILITY, OverlayBackend.X11_UTILITY_BRIDGE}:
            self._window.setWindowFlag(Qt.WindowType.Tool, True)
            self._window.setAttribute(Qt.WidgetAttribute.WA_X11DoNotAcceptFocus, True)

        if self._backend == OverlayBackend.WINDOWS_NATIVE:
            _set_windows_taskbar_style(int(self._window.winId()))

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            attach_wayland_layer_shell(self._window)

        if self._backend == OverlayBackend.WAYLAND_INPUT_PANEL:
            screen = self._window.screen()
            output_name = screen.name() if screen is not None else ""
            self._input_panel_attachment = attach_kwin_input_panel(
                int(self._window.winId()),
                output_name=output_name,
            )

        self._debug_log(
            "configure-window",
            backend=self._backend.value,
            manage_position=self._config.manage_position,
            placement=(self._config.placement.x, self._config.placement.y),
            screen_margin=self._config.screen_margin,
        )

    def release_resources(self) -> None:
        """Release native resources owned by this overlay controller."""

        if self._input_panel_attachment is not None:
            self._input_panel_attachment.close()
            self._input_panel_attachment = None

    def handle_show(self) -> bool:
        """Apply backend-specific adjustments after the window is shown."""

        if self._backend == OverlayBackend.WINDOWS_NATIVE:
            self._position_floating_window_if_needed()
            QTimer.singleShot(0, self._set_windows_chrome_inactive)
            return True

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            self._watch_layer_shell_screen()
            self._recover_layer_shell_position()
            applied = self._apply_wayland_layer_shell_if_needed()
            self._refresh_wayland_layer_shell_surface_after_startup()
            return applied

        if self._backend == OverlayBackend.WAYLAND_INPUT_PANEL:
            return True

        if self._backend in {OverlayBackend.X11_UTILITY, OverlayBackend.X11_UTILITY_BRIDGE, OverlayBackend.NATIVE}:
            self._position_floating_window_if_needed()
            return True

        if self._show_adjustments_applied:
            return False

        if self._qt_platform() in {"wayland", "xcb"}:
            self._show_adjustments_applied = True
            self._window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self._window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
            self._window.show()

        return False

    def prepare_show(self) -> bool:
        """Apply backend-specific adjustments before showing the window."""

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            self._recover_layer_shell_position()
            return self._sync_wayland_layer_shell()
        if self._backend == OverlayBackend.WAYLAND_INPUT_PANEL:
            return True
        if self._backend in {OverlayBackend.WINDOWS_NATIVE, OverlayBackend.X11_UTILITY, OverlayBackend.X11_UTILITY_BRIDGE, OverlayBackend.NATIVE}:
            self._position_floating_window_if_needed()
            return True
        return False

    def refresh_screen_configuration(self) -> None:
        """Recover a layer surface after its output disappears or changes size."""

        if self._backend != OverlayBackend.WAYLAND_LAYER_SHELL:
            return
        app = cast("QGuiApplication | None", QGuiApplication.instance())
        screens = app.screens() if app is not None else []
        if not screens:
            return
        output_removed = self.has_removed_output()
        if output_removed and self._window.isVisible():
            # A dismissed layer surface cannot be reused; showing again lets
            # the compositor choose the active output for the same Qt window.
            self._window.hide()
            self.prepare_show()
            self._window.show()
        else:
            self._recover_layer_shell_position()
            self._sync_wayland_layer_shell()

    def has_removed_output(self) -> bool:
        """Identify a dismissed layer surface without treating it as app quit."""

        if self._backend != OverlayBackend.WAYLAND_LAYER_SHELL or self._mapped_screen_name is None:
            return False
        app = cast("QGuiApplication | None", QGuiApplication.instance())
        screens = app.screens() if app is not None else []
        return all(screen.name() != self._mapped_screen_name for screen in screens)

    def _watch_layer_shell_screen(self) -> None:
        handle = self._window.windowHandle()
        if handle is not None and handle is not self._screen_handle:
            handle.screenChanged.connect(self._layer_shell_screen_changed)
            self._screen_handle = handle
        screen = self._window.screen()
        if screen is not None:
            self._mapped_screen_name = screen.name()

    def _layer_shell_screen_changed(self, screen: QScreen | None) -> None:
        app = cast("QGuiApplication | None", QGuiApplication.instance())
        screens = app.screens() if app is not None else []
        # Retain the old identity until runtime recovery has remapped a
        # surface whose output was removed.
        if screen is not None and (
            self._mapped_screen_name is None
            or any(item.name() == self._mapped_screen_name for item in screens)
        ):
            self._mapped_screen_name = screen.name()
        self._recover_layer_shell_position()
        self._sync_wayland_layer_shell()

    def _recover_layer_shell_position(self) -> None:
        if not self._layer_shell_position_initialized:
            self._initialize_layer_shell_position()
        geometry = self._current_screen_geometry(for_layer_shell=True)
        if geometry.isEmpty():
            return
        width, height = self._window.width(), self._window.height()
        margins = self._layer_shell_margins
        anchors = self._layer_shell_anchors
        left = margins.left() if anchors & ANCHOR_LEFT else geometry.width() - margins.right() - width
        top = margins.top() if anchors & ANCHOR_TOP else geometry.height() - margins.bottom() - height
        if QRect(0, 0, geometry.width(), geometry.height()).contains(QRect(left, top, width, height)):
            return
        self._layer_shell_left_margin = (geometry.width() - width) // 2
        self._layer_shell_bottom_margin = (geometry.height() - height) // 2
        self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_BOTTOM
        self._layer_shell_margins = QMargins(
            self._layer_shell_left_margin, 0, 0, self._layer_shell_bottom_margin
        )

    def move_to(self, position: QPoint, *, screen_geometry: QRect | None = None) -> None:
        """Move the overlay to an absolute screen position."""

        target = QPoint(position)
        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            geometry = QRect(screen_geometry) if screen_geometry is not None else self._current_screen_geometry(for_layer_shell=True)
            self._layer_shell_left_margin = target.x() - geometry.x()
            self._layer_shell_bottom_margin = 0
            self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_TOP
            self._layer_shell_margins = QMargins(
                self._layer_shell_left_margin,
                target.y() - geometry.y(),
                0,
                0,
            )
            self._layer_shell_position_initialized = True
            self._window.move(target)
            self._debug_log(
                "move-to-layer-shell",
                target=target,
                screen_geometry=geometry,
                anchors=self._layer_shell_anchors,
                margins=self._layer_shell_margins,
            )
            self._sync_wayland_layer_shell_with(
                anchors=self._layer_shell_anchors,
                margins=self._layer_shell_margins,
            )
            return

        self._window.move(target)
        self._floating_position_initialized = True

    def move_to_anchored(
        self,
        position: QPoint,
        *,
        anchors: int,
        screen_geometry: QRect | None = None,
    ) -> None:
        """Move the overlay using explicit layer-shell anchors when available."""

        if self._backend != OverlayBackend.WAYLAND_LAYER_SHELL:
            self.move_to(position, screen_geometry=screen_geometry)
            return

        target = QPoint(position)
        geometry = QRect(screen_geometry) if screen_geometry is not None else self._current_screen_geometry(for_layer_shell=True)
        left_margin = target.x() - geometry.x() if anchors & ANCHOR_LEFT else 0
        top_margin = target.y() - geometry.y() if anchors & ANCHOR_TOP else 0
        right_margin = geometry.right() - target.x() - self._window.width() + 1 if anchors & ANCHOR_RIGHT else 0
        bottom_margin = geometry.bottom() - target.y() - self._window.height() + 1 if anchors & ANCHOR_BOTTOM else 0

        self._layer_shell_left_margin = left_margin
        self._layer_shell_bottom_margin = bottom_margin
        self._layer_shell_anchors = anchors
        self._layer_shell_margins = QMargins(left_margin, top_margin, right_margin, bottom_margin)
        self._layer_shell_position_initialized = True
        self._window.move(target)
        self._debug_log(
            "move-to-anchored-layer-shell",
            target=target,
            screen_geometry=geometry,
            anchors=self._layer_shell_anchors,
            margins=self._layer_shell_margins,
        )
        self._sync_wayland_layer_shell_with(
            anchors=self._layer_shell_anchors,
            margins=self._layer_shell_margins,
        )

    def position(self) -> tuple[int, int]:
        """Return the window's top-left corner in screen coordinates.

        A layer surface is placed by margins from the screen's left and bottom
        edges, so Qt does not know its position; it is computed from them.
        """

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL and self._layer_shell_position_initialized:
            screen = self._current_screen_geometry(for_layer_shell=True)
            return (
                screen.x() + self._layer_shell_left_margin,
                screen.y() + screen.height() - self._layer_shell_bottom_margin - self._window.height(),
            )
        position = self._window.pos()
        return (position.x(), position.y())

    def restore_position(self, x: int, y: int) -> None:
        """Put the window's top-left corner back at ``(x, y)``, as ``position`` reported it.

        A layer surface is anchored to the screen's left and bottom edges like
        every drag leaves it, so a later drag continues from there, and stays
        inside the screen as a drag does: a compositor may refuse margins that
        reach past it. KWin places the input panel itself, so it ignores the
        request.
        """

        if self._backend == OverlayBackend.WAYLAND_INPUT_PANEL:
            return
        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            geometry = self._current_screen_geometry(for_layer_shell=True)
            corner = QPoint(
                max(geometry.x(), min(x, geometry.x() + max(0, geometry.width() - self._window.width()))),
                max(geometry.y(), min(y, geometry.y() + max(0, geometry.height() - self._window.height()))),
            )
            self.move_to_anchored(corner, anchors=ANCHOR_LEFT | ANCHOR_BOTTOM, screen_geometry=geometry)
            return
        self._window.move(*self._kept_on_screen(x, y))
        self._floating_position_initialized = True

    def move_by(self, dx: int, dy: int) -> None:
        """Move the overlay, kept inside its screen when ``keep_on_screen`` asks.

        A layer-shell window always stays inside: it is placed by margins, and
        a compositor may refuse margins that reach past the screen.
        """

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            self._move_layer_shell_by(dx, dy)
            return
        # One move to the kept position, so a drag against the edge never moves the window out and back.
        self._window.move(*self._kept_on_screen(self._window.x() + dx, self._window.y() + dy))
        self._floating_position_initialized = True

    def keep_corner(self, x: int, y: int) -> None:
        """After a resize, put the window's top-left corner back at ``(x, y)``, or as near as its screen allows.

        A window that had to move to fit returns to the corner it left once it
        fits there again, unless it was moved in the meantime. KWin places the
        input panel itself, so it does not change here.
        """

        if self._backend == OverlayBackend.WAYLAND_INPUT_PANEL:
            return
        layer_shell = self._backend == OverlayBackend.WAYLAND_LAYER_SHELL
        if layer_shell and not self._layer_shell_position_initialized:
            return
        wanted = (x, y)
        if self._displaced is not None and self._displaced[0] == wanted:
            wanted = self._displaced[1]
        if layer_shell:
            self.restore_position(*wanted)
        else:
            self._window.move(*self._kept_on_screen(*wanted))
        kept = self.position()
        self._displaced = (kept, wanted) if kept != wanted else None

    def _kept_on_screen(self, x: int, y: int) -> tuple[int, int]:
        """Where a floating window's corner at ``(x, y)`` stays: inside its screen unless ``keep_on_screen`` is off."""

        if not self._config.keep_on_screen:
            return x, y
        geometry = self._current_screen_geometry()
        max_x = geometry.x() + max(0, geometry.width() - self._window.width())
        max_y = geometry.y() + max(0, geometry.height() - self._window.height())
        return max(geometry.x(), min(x, max_x)), max(geometry.y(), min(y, max_y))

    def resize_by(self, dx: int, dy: int) -> None:
        """Resize the overlay, never below its minimum size, and within its screen when ``keep_on_screen`` asks.

        A layer-shell window always stays inside, for the same reason as in ``move_by``.
        """

        if self._backend == OverlayBackend.WAYLAND_LAYER_SHELL:
            self._resize_layer_shell_by(dx, dy)
            return

        next_width = max(self._window.minimumWidth(), self._window.width() + dx)
        next_height = max(self._window.minimumHeight(), self._window.height() + dy)
        if self._config.keep_on_screen:
            geometry = self._current_screen_geometry()
            next_width = min(next_width, max(self._window.minimumWidth(), geometry.right() + 1 - self._window.x()))
            next_height = min(next_height, max(self._window.minimumHeight(), geometry.bottom() + 1 - self._window.y()))
        self._window.resize(next_width, next_height)
        self._floating_position_initialized = True

    def _detect_backend(self) -> OverlayBackend:
        if sys.platform == "win32":
            return OverlayBackend.WINDOWS_NATIVE

        platform = self._qt_platform()
        if platform == "wayland":
            selected = _read_selected_backend()
            if selected is not None and selected in {
                OverlayBackend.WAYLAND_INPUT_PANEL,
                OverlayBackend.WAYLAND_LAYER_SHELL,
            }:
                return selected
            raise RuntimeError(
                "Wayland overlay backend was initialized without input-panel or layer-shell support."
            )

        if platform == "xcb":
            selected = _read_selected_backend()
            if selected == OverlayBackend.X11_UTILITY_BRIDGE:
                return selected
            return OverlayBackend.X11_UTILITY

        return _read_selected_backend() or OverlayBackend.NATIVE

    def _apply_wayland_layer_shell_if_needed(self) -> bool:
        if self._backend != OverlayBackend.WAYLAND_LAYER_SHELL:
            return False

        if self._sync_wayland_layer_shell():
            return True

        if self._layer_shell_attempts < 5:
            self._layer_shell_attempts += 1
            QTimer.singleShot(50, self._apply_wayland_layer_shell_if_needed)

        return False

    def _refresh_wayland_layer_shell_surface_after_startup(self) -> None:
        if self._layer_shell_startup_refresh_applied:
            return
        self._layer_shell_startup_refresh_applied = True
        QTimer.singleShot(0, self._refresh_wayland_layer_shell_surface)

    def _refresh_wayland_layer_shell_surface(self) -> None:
        if self._backend != OverlayBackend.WAYLAND_LAYER_SHELL:
            return
        if not self._window.isVisible():
            return
        self._window.hide()
        self._sync_wayland_layer_shell()
        self._window.show()

    def _sync_wayland_layer_shell(self) -> bool:
        if not self._layer_shell_position_initialized:
            self._initialize_layer_shell_position()

        return self._sync_wayland_layer_shell_with(
            anchors=self._layer_shell_anchors,
            margins=self._layer_shell_margins,
        )

    def _sync_wayland_layer_shell_with(self, *, anchors: int, margins: QMargins) -> bool:
        self._debug_log(
            "apply-layer-shell",
            anchors=anchors,
            margins=margins,
            window_size=(self._window.width(), self._window.height()),
            screen_geometry=self._current_screen_geometry(for_layer_shell=True),
        )
        return apply_wayland_layer_shell(
            self._window,
            anchors=anchors,
            layer=LAYER_OVERLAY,
            keyboard_interactivity=KEYBOARD_INTERACTIVITY_NONE,
            activate_on_show=False,
            wants_to_be_on_active_screen=True,
            exclusion_zone=0,
            margins=margins,
        )

    def _move_layer_shell_by(self, dx: int, dy: int) -> None:
        self._layer_shell_pending_move_x += dx
        self._layer_shell_pending_move_y += dy
        self._flush_layer_shell_move()

    def _flush_layer_shell_move(self) -> None:
        self._layer_shell_move_scheduled = False
        dx = self._layer_shell_pending_move_x
        dy = self._layer_shell_pending_move_y
        self._layer_shell_pending_move_x = 0
        self._layer_shell_pending_move_y = 0
        if dx == 0 and dy == 0:
            return

        if not self._layer_shell_position_initialized:
            self._initialize_layer_shell_position()

        screen_size = self._current_screen_geometry(for_layer_shell=True).size()
        max_left_margin = max(0, screen_size.width() - self._window.width())
        max_bottom_margin = max(0, screen_size.height() - self._window.height())
        self._layer_shell_left_margin = max(
            0,
            min(self._layer_shell_left_margin + dx, max_left_margin),
        )
        self._layer_shell_bottom_margin = max(
            0,
            min(self._layer_shell_bottom_margin - dy, max_bottom_margin),
        )
        self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_BOTTOM
        self._layer_shell_margins = QMargins(self._layer_shell_left_margin, 0, 0, self._layer_shell_bottom_margin)
        self._layer_shell_position_initialized = True
        self._debug_log(
            "move-by-layer-shell",
            delta=(dx, dy),
            anchors=self._layer_shell_anchors,
            margins=self._layer_shell_margins,
        )
        update_wayland_layer_shell_margins(self._window, self._layer_shell_margins)

    def _resize_layer_shell_by(self, dx: int, dy: int) -> None:
        if not self._layer_shell_position_initialized:
            self._initialize_layer_shell_position()

        screen_size = self._current_screen_geometry(for_layer_shell=True).size()
        top_offset = max(0, screen_size.height() - self._layer_shell_bottom_margin - self._window.height())
        max_width = max(self._window.minimumWidth(), screen_size.width() - self._layer_shell_left_margin)
        max_height = max(self._window.minimumHeight(), screen_size.height() - top_offset)

        next_width = max(self._window.minimumWidth(), min(self._window.width() + dx, max_width))
        next_height = max(self._window.minimumHeight(), min(self._window.height() + dy, max_height))
        self._layer_shell_bottom_margin = max(
            0,
            min(screen_size.height() - top_offset - next_height, screen_size.height()),
        )
        self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_BOTTOM
        self._layer_shell_margins = QMargins(self._layer_shell_left_margin, 0, 0, self._layer_shell_bottom_margin)
        self._layer_shell_position_initialized = True
        self._window.resize(next_width, next_height)
        self._debug_log(
            "resize-layer-shell",
            delta=(dx, dy),
            window_size=(next_width, next_height),
            anchors=self._layer_shell_anchors,
            margins=self._layer_shell_margins,
        )
        self._sync_wayland_layer_shell()

    def _initialize_layer_shell_position(self) -> None:
        screen_size = self._current_screen_geometry(for_layer_shell=True).size()

        # A layer-shell window is placed by edges and margins, so the anchor becomes left and bottom margins.
        anchor = self._config.placement
        margin = self._config.screen_margin
        free_width = screen_size.width() - self._window.width() - 2 * margin
        free_height = screen_size.height() - self._window.height() - 2 * margin
        self._layer_shell_left_margin = margin + math.floor(anchor.x * free_width)
        self._layer_shell_bottom_margin = margin + math.floor((1 - anchor.y) * free_height)

        self._layer_shell_anchors = ANCHOR_LEFT | ANCHOR_BOTTOM
        self._layer_shell_margins = QMargins(self._layer_shell_left_margin, 0, 0, self._layer_shell_bottom_margin)
        self._layer_shell_position_initialized = True
        self._debug_log(
            "initialize-layer-shell-position",
            anchors=self._layer_shell_anchors,
            margins=self._layer_shell_margins,
            screen_size=(screen_size.width(), screen_size.height()),
        )

    def _position_floating_window_if_needed(self) -> None:
        if self._floating_position_initialized:
            return
        if not self._config.manage_position:
            return

        geometry = self._current_screen_geometry()
        anchor = self._config.placement
        margin = self._config.screen_margin
        free_width = geometry.width() - self._window.width() - 2 * margin
        free_height = geometry.height() - self._window.height() - 2 * margin
        target_x = geometry.x() + max(0, margin + math.floor(anchor.x * free_width))
        target_y = geometry.y() + max(0, margin + math.floor(anchor.y * free_height))

        self._window.move(target_x, target_y)
        self._floating_position_initialized = True

    def _set_windows_chrome_inactive(self) -> None:
        if self._backend != OverlayBackend.WINDOWS_NATIVE:
            return
        if not self._window.isVisible():
            return
        _set_windows_native_chrome_inactive(int(self._window.winId()))

    def _current_screen_geometry(self, *, for_layer_shell: bool = False) -> QRect:
        screen = self._window.screen()
        if screen is None:
            app = cast("QGuiApplication | None", QGuiApplication.instance())
            screen = app.primaryScreen() if app is not None else None
        if screen is None:
            geometry = None
        elif for_layer_shell:
            geometry = screen.geometry()
        else:
            geometry = screen.availableGeometry()
        if geometry is None:
            return QRect(0, 0, 1920, 1080)
        return geometry

    def _debug_log(self, message: str, **context: object) -> None:
        if not _overlay_debug_enabled():
            return
        details = ", ".join(f"{key}={value!r}" for key, value in context.items())
        _logger.warning("overlay %s: %s", message, details)

    @staticmethod
    def _qt_platform() -> str:
        app = QGuiApplication.instance()
        if app is None:
            return ""
        return QGuiApplication.platformName().lower()


class PlainWindowController:
    """Controller for ordinary windows, which the window manager frames and the person moves.

    A profile may still move and resize one. Wayland lets an ordinary window
    ask for a size but gives it no way to choose its position, so a move
    there raises instead of being silently dropped, and the profile receives
    ``action.failed``.
    """

    def __init__(self, window: QWidget) -> None:
        self._window = window

    @property
    def backend(self) -> OverlayBackend:
        """Return the native backend marker for plain windows."""

        return OverlayBackend.NATIVE

    @property
    def uses_custom_chrome(self) -> bool:
        """Plain windows use platform-provided chrome."""

        return False

    def configure_window(self) -> None:
        """Apply normal focus, background, and window flag behavior."""

        self._window.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self._window.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, False)
        self._window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self._window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
        self._window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, False)
        self._window.setWindowFlag(Qt.WindowType.FramelessWindowHint, False)
        self._window.setWindowFlag(Qt.WindowType.Tool, False)

    def handle_show(self) -> bool:
        """Return false because plain windows need no show adjustment."""

        return False

    def prepare_show(self) -> bool:
        """Return false because plain windows need no pre-show adjustment."""

        return False

    def position(self) -> tuple[int, int]:
        """Return the window's top-left corner in screen coordinates."""

        position = self._window.pos()
        return (position.x(), position.y())

    def restore_position(self, x: int, y: int) -> None:
        """Put the window's top-left corner back at ``(x, y)``."""

        self._window.move(x, y)

    def keep_corner(self, x: int, y: int) -> None:
        """Leave plain windows where the window manager put them."""

        del x, y

    def move_by(self, dx: int, dy: int) -> None:
        """Move the window, or raise on Wayland, where an ordinary window cannot place itself."""

        if qt_platform_name().startswith("wayland"):
            raise RuntimeError("Wayland does not let an ordinary window move itself; only overlays can be moved")
        self._window.move(self._window.x() + dx, self._window.y() + dy)

    def resize_by(self, dx: int, dy: int) -> None:
        """Resize the window; it never gets smaller than its minimum size."""

        self._window.resize(self._window.width() + dx, self._window.height() + dy)

def _configure_x11_bridge_environment() -> bool:
    if not os.environ.get("DISPLAY"):
        return False

    plugin_root = find_qt_platform_plugin_root()
    if plugin_root is None:
        return False

    prepend_plugin_root(plugin_root)
    os.environ["QT_QPA_PLATFORM"] = "xcb"
    return True


def _qt_platform_entries(raw_value: str) -> list[str]:
    return [entry.strip().lower() for entry in raw_value.split(";") if entry.strip()]


def _set_overlay_backend(backend: OverlayBackend) -> OverlayBackend:
    os.environ[OVERLAY_BACKEND_ENV] = backend.value
    return backend


def _read_selected_backend() -> OverlayBackend | None:
    return read_selected_overlay_backend()


def _overlay_debug_enabled() -> bool:
    return os.environ.get(OVERLAY_DEBUG_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _warn_wayland_fallback(message: str) -> None:
    _logger.warning(message)
