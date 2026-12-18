"""Apply a profile's theme to the application, and follow the look the system gives it.

The engine owns no colors or font families. It maps the profile's names onto
Qt, keeps rendering-quality font settings, and falls back to the system's
style, colors, and font for what a theme does not name. The system's look is
read here because only the engine can ask each platform for it.
"""

from __future__ import annotations

import gc
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette, QWindow
from PySide6.QtWidgets import QApplication, QStyleFactory

from ..config.profile import PALETTE_ROLES, ThemeConfig

_logger = logging.getLogger(__name__)

_EMPTY_QSS = " "
"""A stylesheet without rules, which Qt still counts as one."""


def qt_enum_name(name: str) -> str:
    """Turn a profile name such as ``alternate_base`` into Qt's ``AlternateBase``."""

    return "".join(part.capitalize() for part in name.split("_"))


@dataclass(frozen=True, slots=True)
class SystemLook:
    """The Qt style, colors, and font the system gives the app."""

    style: str
    palette: QPalette
    font: QFont

    def colors(self) -> dict[str, str]:
        """The color of every palette role a theme can name."""

        return {role: self.palette.color(getattr(QPalette.ColorRole, qt_enum_name(role))).name() for role in sorted(PALETTE_ROLES)}


def installed_styles() -> list[str]:
    """Every Qt style this machine can draw with."""

    return QStyleFactory.keys()


def _current_style(app: QApplication) -> str:
    """The style in use, spelled as ``installed_styles`` spells it."""

    name = app.style().name()
    return next((style for style in installed_styles() if style.lower() == name.lower()), name)


@contextmanager
def widgets_kept() -> Iterator[None]:
    """Keep every widget alive while Qt goes through all of them to change the app's look.

    Qt crashes when a widget it listed is gone before its turn, which Python's
    garbage collector would cause if it ran in between.
    """

    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


class AppTheme(QObject):
    """Own the application's look: the running profile's theme on top of the system's own look."""

    changed = Signal()
    """The system's look changed, and the theme was applied again on top of it."""

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self._app = app
        self._theme: ThemeConfig | None = None
        self.system = SystemLook(_current_style(app), QPalette(app.palette()), QFont(app.font()))
        self._style = self.system.style
        # One change reaches several windows; it is read once they all know.
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._read_system)
        self._watcher = _ThemeWatcher(self._timer)

    @widgets_kept()
    def apply(self, theme: ThemeConfig) -> None:
        """Apply ``theme``; a style, color role, or font it does not name is the system's."""

        self._theme = theme
        style = theme.style or self.system.style
        if style.lower() not in (name.lower() for name in installed_styles()):
            _logger.warning("Qt style %r is not installed; using %s", style, self.system.style)
            style = self.system.style
        if style.lower() != self._style.lower():
            self._app.setStyle(style)
            self._style = style
        palette = QPalette(self.system.palette)
        for role, color in theme.palette.items():
            palette.setColor(getattr(QPalette.ColorRole, qt_enum_name(role)), QColor(color))
        self._app.setPalette(palette)
        # Qt puts the desktop's font back when the app goes from no stylesheet to one, and a widget
        # keeps the font the app had when its stylesheet was set, so the font goes between the two.
        if not self._app.styleSheet():
            self._app.setStyleSheet(_EMPTY_QSS)
        self._app.setFont(_font(theme) or self.system.font)
        self._app.setStyleSheet(theme.qss or _EMPTY_QSS)

    @widgets_kept()
    def _read_system(self) -> None:
        """Read the system's look again: an empty palette makes Qt go back to the system's colors."""

        # A stylesheet hides the name of the style under it.
        self._app.setStyleSheet("")
        style = _current_style(self._app)
        if style.lower() != self._style.lower():
            # The desktop replaced the app's style with its new one.
            self.system = replace(self.system, style=style)
            self._style = style
        self._app.setPalette(QPalette())
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
        self.system = replace(self.system, palette=QPalette(self._app.palette()), font=font)
        if self._theme is not None:
            self.apply(self._theme)
        self.changed.emit()


class _ThemeWatcher(QWindow):
    """A window never shown: Qt tells windows, not the application, when the system's theme changes."""

    def __init__(self, timer: QTimer) -> None:
        super().__init__()
        self._timer = timer

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ThemeChange:
            self._timer.start()
        return super().event(event)


def _font(theme: ThemeConfig) -> QFont | None:
    if theme.font is None:
        return None
    font = QFont()
    font.setFamilies(list(theme.font.families))
    font.setPixelSize(theme.font.pixel_size)
    font.setWeight(getattr(QFont.Weight, qt_enum_name(theme.font.weight)))
    font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    font.setKerning(True)
    return font
