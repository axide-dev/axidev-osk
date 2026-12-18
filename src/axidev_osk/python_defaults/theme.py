"""The default profiles' looks, as plain data and the stylesheets made from it.

``axidev`` is the keyboard's own look. ``system`` keeps its shapes in the
system's colors. Any other name is an installed Qt style, which draws the keys
itself, in the system's colors. Every look uses the system's font.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Any

from . import axidev_osk

DEFAULT_PALETTE = {
    "window": "#0B0B10",
    "base": "#0B0B10",
    "alternate_base": "#12121A",
    "window_text": "#F5F6FA",
    "text": "#F5F6FA",
    "button": "#151520",
    "button_text": "#F5F6FA",
    "highlight": "#E61E8C",
    "highlighted_text": "#0B0B10",
    "placeholder_text": "#B9BBC7",
}

POINTER_LOCATOR = {"gap_color": "#242424"}

HOT_CORNER_INDICATOR = {
    "indicator_background": "#DC0B0B10",
    "indicator_track": "#B4242433",
    "indicator_progress": "#EBE61E8C",
    "indicator_center": "#C32A1421",
}

COLORS = {
    "window": "#0b0b10",
    "raised": "#12121a",
    "button": "#151520",
    "title_hover": "#171723",
    "hover": "#1d1a27",
    "pressed": "#101018",
    "lit": "#2a1421",
    "disabled": "#0f0f16",
    "edge": "#242433",
    "border": "#2e2a3f",
    "text": "#f5f6fa",
    "muted": "#b9bbc7",
    "accent": "#e61e8c",
    "veil": "#ffffff",
}
"""The colors the stylesheets below use, by what they color; ``veil`` lightens what is under it."""

_FRAME = """
QMainWindow {
    background: transparent;
}
QWidget {
    color: ${text};
    font-size: 14px;
}
QWidget#rootSurface {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${window},
        stop: 0.74 ${window},
        stop: 1 ${raised}
    );
    border: 1px solid ${edge};
    border-radius: 14px;
}
QFrame#layerShellTitleBar {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${raised},
        stop: 0.8 ${raised},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    border: 1px solid ${edge};
    border-radius: 10px;
    padding: 8px 8px 8px 10px;
    qproperty-spacing: 8;
}
QFrame#layerShellTitleBar:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${title_hover},
        stop: 0.76 ${title_hover},
        stop: 1 rgba(${accent_rgb}, 48)
    );
}
QLabel#layerShellTitleLabel {
    color: ${text};
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
}
QPushButton#layerShellCloseButton {
    background-color: ${button};
    border: 1px solid ${border};
    border-radius: 10px;
    padding: 0px;
    font-size: 13px;
    font-weight: 700;
    min-width: 28px;
    max-width: 28px;
}
QPushButton#layerShellCloseButton:hover {
    background-color: rgba(${accent_rgb}, 32);
    border-color: rgba(${accent_rgb}, 110);
}
QPushButton#layerShellCloseButton:pressed {
    background-color: ${lit};
    border-color: ${accent};
}
QLabel#statusLabel {
    color: ${muted};
    font-size: 13px;
}
QFrame#layerShellResizeHandle {
    background-color: qlineargradient(
        x1: 0,
        y1: 1,
        x2: 1,
        y2: 0,
        stop: 0 ${raised},
        stop: 0.45 ${raised},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    border: 1px solid ${border};
    border-radius: 8px;
}
QWidget#keyboard {
    background: transparent;
    border: none;
}
"""

_KEYS = """QPushButton {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${raised},
        stop: 1 ${button}
    );
    border: 1px solid ${border};
    border-radius: 8px;
    padding: 3px 4px;
    text-align: center;
    font-size: 16px;
    font-weight: 600;
    color: ${text};
}
QPushButton:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${hover},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    border-color: rgba(${accent_rgb}, 110);
}
QPushButton:pressed {
    background-color: ${pressed};
    border-color: ${accent};
}
QPushButton[interactionState="pressed"],
QPushButton[interactionState="latched_pressed"] {
    background-color: ${pressed};
    border-color: ${accent};
}
QPushButton[latched="true"] {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${lit},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    color: ${text};
    border-color: ${accent};
}
QPushButton[latched="true"]:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${lit},
        stop: 1 rgba(${accent_rgb}, 48)
    );
}
QPushButton:disabled {
    color: ${muted};
    background-color: ${disabled};
    border-color: ${edge};
}
QWidget[pointerLocatorEnabled="true"] QPushButton {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 rgba(${raised_rgb}, 153),
        stop: 1 rgba(${button_rgb}, 153)
    );
}
QWidget[pointerLocatorEnabled="true"] QPushButton:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 rgba(${hover_rgb}, 153),
        stop: 1 rgba(${lit_rgb}, 153)
    );
}
QWidget[pointerLocatorEnabled="true"] QPushButton:pressed,
QWidget[pointerLocatorEnabled="true"] QPushButton[interactionState="pressed"],
QWidget[pointerLocatorEnabled="true"] QPushButton[interactionState="latched_pressed"] {
    background-color: rgba(${pressed_rgb}, 153);
}
QWidget[pointerLocatorEnabled="true"] QPushButton[latched="true"] {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 rgba(${lit_rgb}, 153),
        stop: 1 rgba(${hover_rgb}, 153)
    );
}
QWidget[pointerLocatorEnabled="true"] QPushButton:disabled {
    background-color: rgba(${disabled_rgb}, 153);
}
"""

# Padding replaces the wide smallest size a Qt style gives its buttons, and leaves the drawing to the style.
_STYLE_KEYS = """
QPushButton {
    padding: 3px 4px;
    font-size: 16px;
    font-weight: 600;
}
QPushButton[interactionState="pressed"],
QPushButton[interactionState="latched_pressed"] {
    background-color: ${pressed};
    border: 2px solid ${accent};
    border-radius: 5px;
}
QPushButton[interactionState="latched"] {
    background-color: ${lit};
    border: 1px solid ${accent};
    border-radius: 5px;
}
"""

# A slice is cut to the wheel's shape, which no Qt style draws, so the stylesheet draws it.
_STYLE_WHEEL = """
QPushButton[wheelItem] {
    background-color: rgba(${button_rgb}, 153);
    border: 1px solid ${border};
}
QPushButton[wheelItem]:hover {
    background-color: ${hover};
}
QPushButton[wheelItem]:pressed,
QPushButton[wheelItem][interactionState="pressed"],
QPushButton[wheelItem][interactionState="latched_pressed"] {
    background-color: ${pressed};
    border-color: ${accent};
}
QPushButton[wheelItem][interactionState="latched"] {
    background-color: ${lit};
    border-color: ${accent};
}
"""

_WHEEL = """
QPushButton[wheelItem] {
    border-radius: 0px;
    padding: 0px;
}
QPushButton[wheelItem="key"] {
    font-size: 22px;
}
QPushButton[wheelItem="menu"] {
    font-size: 13px;
    font-weight: 500;
    color: ${muted};
}
QPushButton[wheelItem="empty"] {
    background: transparent;
}
QPushButton[wheelItem="center"] {
    font-size: 11px;
    font-weight: 600;
}
"""

# Apart from the strip: a corner radius makes Qt draw the button instead of the style.
_STRIP_CORNERS = """
QWidget#settingsStrip QPushButton {
    border-radius: 6px;
}
"""

_STRIP = """
QWidget#settingsStrip QPushButton {
    font-size: 11px;
    font-weight: 500;
    padding: 2px 6px;
    min-height: 18px;
}
QWidget#settingsStrip QPushButton#stripToggle {
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-height: 20px;
    font-size: 14px;
    font-weight: 700;
    color: ${muted};
}
QWidget#settingsStrip QPushButton#stripToggle:hover {
    background: rgba(${veil_rgb}, 18);
}
QWidget#settingsStrip QPushButton#stripToggle[latched="true"] {
    color: ${accent};
}
QWidget#settingsStrip QLabel {
    color: ${muted};
    font-size: 11px;
}
QWidget#settingsStrip QScrollArea {
    background: transparent;
}
QWidget#settingsStrip QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 0px 0px 0px 2px;
}
QWidget#settingsStrip QScrollBar::handle:vertical {
    background: rgba(${veil_rgb}, 60);
    border-radius: 3px;
    min-height: 24px;
}
QWidget#settingsStrip QScrollBar::add-line:vertical,
QWidget#settingsStrip QScrollBar::sub-line:vertical,
QWidget#settingsStrip QScrollBar::add-page:vertical,
QWidget#settingsStrip QScrollBar::sub-page:vertical {
    background: transparent;
    height: 0px;
}
"""


def _channels(color: str) -> list[int]:
    return [int(color[index : index + 2], 16) for index in (1, 3, 5)]


def _mix(color: str, other: str, amount: float) -> str:
    """``color`` moved by ``amount``, from 0 to 1, toward ``other``."""

    return "#" + "".join(f"{round(a + (b - a) * amount):02x}" for a, b in zip(_channels(color), _channels(other)))


def _stylesheet(parts: str, colors: Mapping[str, str]) -> str:
    channels = {f"{name}_rgb": ", ".join(str(channel) for channel in _channels(color)) for name, color in colors.items()}
    return Template(parts).substitute(colors, **channels)


def _system_colors(palette: Any) -> dict[str, str]:
    """``COLORS`` made from the system's palette."""

    window, button, text, accent = palette["window"], palette["button"], palette["window_text"], palette["highlight"]
    return {
        "window": window,
        "raised": _mix(window, button, 0.5),
        "button": button,
        "title_hover": _mix(window, text, 0.08),
        "hover": _mix(button, accent, 0.15),
        "pressed": _mix(button, accent, 0.55),
        "lit": _mix(button, accent, 0.35),
        "disabled": window,
        "edge": _mix(window, text, 0.15),
        "border": _mix(window, text, 0.25),
        "text": text,
        "muted": _mix(text, window, 0.25),
        "accent": accent,
        "veil": text,
    }


DEFAULT_QSS = _stylesheet(_FRAME + _KEYS + _WHEEL + _STRIP_CORNERS + _STRIP, COLORS)


def theme(name: axidev_osk.Binding) -> axidev_osk.Map:
    """The profile theme that follows the look ``name`` gives."""

    def is_axidev(state: Any) -> bool:
        return name(state) == "axidev"

    def style(state: Any) -> str | None:
        return None if name(state) in ("axidev", "system") else name(state)

    def qss(state: Any) -> str:
        if is_axidev(state):
            return DEFAULT_QSS
        keys = _KEYS + _WHEEL + _STRIP_CORNERS if style(state) is None else _STYLE_KEYS + _WHEEL + _STYLE_WHEEL
        return _stylesheet(_FRAME + keys + _STRIP, _system_colors(state.system.palette))

    def palette(state: Any) -> axidev_osk.Map:
        if is_axidev(state):
            return DEFAULT_PALETTE
        if style(state) is None:
            return {}
        # See-through keys, so the pointer's glow shows under them.
        return {"button": "#99" + state.system.palette.button[1:]}

    return {
        "style": style,
        "qss": qss,
        "palette": palette,
    }


def pointer_locator(name: axidev_osk.Binding) -> axidev_osk.Map:
    """The pointer locator's colors in the look ``name`` gives."""

    def gap(state: Any) -> str:
        return POINTER_LOCATOR["gap_color"] if name(state) == "axidev" else _system_colors(state.system.palette)["edge"]

    return {"gap_color": gap}


def hot_corner_indicator(name: axidev_osk.Binding) -> axidev_osk.Map:
    """The hot-corner indicator's colors in the look ``name`` gives."""

    def color(field: str, source: str) -> axidev_osk.Binding:
        default = HOT_CORNER_INDICATOR[field]

        def bound(state: Any) -> str:
            if name(state) == "axidev":
                return default
            # The system's color, as see-through as the default one.
            return default[:3] + _system_colors(state.system.palette)[source][1:]

        return bound

    return {
        "indicator_background": color("indicator_background", "window"),
        "indicator_track": color("indicator_track", "edge"),
        "indicator_progress": color("indicator_progress", "accent"),
        "indicator_center": color("indicator_center", "lit"),
    }
