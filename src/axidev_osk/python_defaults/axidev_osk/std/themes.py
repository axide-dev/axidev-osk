"""Themes built only from ``axidev_osk`` primitives: a name, colors by what they color, and optional drawing.

A theme is a plain map that ``theme`` builds and checks, so a config keeps its
themes in a list and may import each from its own file::

    themes.theme("Forest", window="#10201a", button="#1c3328", text="#e8f5ee", accent="#4fd18b")

``system`` is a theme in the system's colors, and ``native`` one whose keys an
installed Qt style draws. ``chosen`` gives the theme a state value names, and
``look``, ``pointer_locator``, and ``hot_corners`` turn it into the fields a
profile passes to the engine.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from string import Template
from typing import Any

from ... import axidev_osk
from .styles import resolve

REQUIRED_COLORS = ("window", "button", "text", "accent")
"""The colors every theme gives: the window, the keys, what is written on both, and what is pressed or chosen."""

_Colors = dict[str, str]

DERIVED_COLORS: dict[str, Callable[[_Colors], str]] = {
    "raised": lambda c: _mix(c["window"], c["button"], 0.5),
    "hover": lambda c: _mix(c["button"], c["accent"], 0.15),
    "pressed": lambda c: _mix(c["button"], c["accent"], 0.55),
    "latched": lambda c: _mix(c["button"], c["accent"], 0.35),
    "disabled": lambda c: c["window"],
    "border": lambda c: _mix(c["window"], c["text"], 0.25),
    "edge": lambda c: _mix(c["window"], c["text"], 0.15),
    "muted": lambda c: _mix(c["text"], c["window"], 0.25),
    "title_hover": lambda c: _mix(c["window"], c["text"], 0.08),
    "veil": lambda c: c["text"],
    "gap": lambda c: c["edge"],
}
"""The colors a theme may leave out, and how each is made from those before it.

``raised`` is the lighter end of a shaded surface, ``border`` goes around keys
and ``edge`` around windows, ``muted`` is secondary text, ``veil`` lightens
what is under it, and ``gap`` glows between keys near the pointer.
"""

Themes = Sequence[axidev_osk.Map] | Callable[[Any], Sequence[axidev_osk.Map]]
"""A list of themes, or a binding giving one, for themes that depend on the machine."""

STRIP_STYLE = {"object_name": "settingsStrip"}
"""The style that gives a ``controls.strip`` its place in these themes."""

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
    background-color: ${latched};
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
        stop: 0 ${latched},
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
        stop: 0 ${latched},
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
        stop: 1 rgba(${latched_rgb}, 153)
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
        stop: 0 rgba(${latched_rgb}, 153),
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
    background-color: ${latched};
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
    background-color: ${latched};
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
QWidget#settingsStrip QLabel[classes~="menuTitle"] {
    color: ${text};
    font-weight: 700;
}
QWidget#settingsStrip QLabel[classes~="separator"] {
    background: ${border};
}
QWidget#settingsStrip QWidget[classes~="menuPanel"] {
    background: rgba(${veil_rgb}, 12);
    border: 1px solid ${border};
    border-radius: 8px;
}
QWidget#settingsStrip QPushButton[classes~="menuChoice"] {
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 3px;
    padding: 2px 8px;
    text-align: left;
}
QWidget#settingsStrip QPushButton[classes~="menuChoice"]:hover {
    background: rgba(${veil_rgb}, 24);
}
QWidget#settingsStrip QPushButton[classes~="menuChoice"][latched="true"] {
    background: rgba(${accent_rgb}, 48);
    border-left-color: ${accent};
    font-weight: 700;
}
QWidget#settingsStrip QScrollArea,
QWidget#settingsStrip QScrollArea > QWidget,
QWidget#settingsStrip QScrollArea > QWidget > QWidget {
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


def theme(name: str, **fields: Any) -> axidev_osk.Map:
    """Build a theme called ``name``.

    It needs ``REQUIRED_COLORS`` and may set any of ``DERIVED_COLORS``; each is
    ``"#rrggbb"`` or a binding. The other fields are optional:

    - ``id``: what a setting saves, ``name`` by default
    - ``font``: the profile theme's font; the system's by default
    - ``style``: an installed Qt style that draws the keys
    - ``palette``: the Qt palette, or a binding giving it; made from the colors by default
    - ``qss``: rules added after the others, which may name a color as ``${accent}`` or ``${accent_rgb}``
    """

    missing = [color for color in REQUIRED_COLORS if fields.get(color) is None]
    if missing:
        raise ValueError(f"Theme {name!r} needs a color for {', '.join(missing)}")
    colors = {color: fields.pop(color) for color in (*REQUIRED_COLORS, *DERIVED_COLORS) if fields.get(color) is not None}
    for color, value in colors.items():
        if not callable(value):
            _check_color(name, color, value)
    built: axidev_osk.Map = {"id": name, "name": name, "colors": colors, "font": None, "style": None, "palette": None, "qss": ""}
    unknown = sorted(set(fields) - {"id", "font", "style", "palette", "qss", *DERIVED_COLORS})
    if unknown:
        raise ValueError(f"Theme {name!r} has no field {', '.join(unknown)}")
    built.update({field: value for field, value in fields.items() if value is not None and field not in DERIVED_COLORS})
    try:
        _stylesheet(built["qss"], dict.fromkeys((*REQUIRED_COLORS, *DERIVED_COLORS), "#000000"))
    except (KeyError, ValueError) as error:
        raise ValueError(f"Theme {name!r} has a qss that names no color: {error}") from None
    return built


def system(name: str, **fields: Any) -> axidev_osk.Map:
    """A theme in the system's colors, with any field replaced by ``fields``."""

    defaults: axidev_osk.Map = {
        "window": lambda state: state.system.palette.window,
        "button": lambda state: state.system.palette.button,
        "text": lambda state: state.system.palette.window_text,
        "accent": lambda state: state.system.palette.highlight,
        "palette": {},
    }
    return theme(name, **axidev_osk.merge(defaults, fields))


def native(style: str, **fields: Any) -> axidev_osk.Map:
    """A theme whose keys the installed Qt ``style`` draws in the system's colors."""

    defaults = {"style": style, "palette": lambda state: {"button": _see_through(state.system.palette.button)}}
    return system(fields.pop("name", style), **axidev_osk.merge(defaults, fields))


def choices(themes: Themes) -> Callable[[Any], list[tuple[str, str]]]:
    """A binding giving each theme's ID and name, as ``controls.dropdown`` takes its choices."""

    return lambda state: [(entry["id"], entry["name"]) for entry in _listed(themes, state)]


def chosen(themes: Themes, name: axidev_osk.Binding) -> Callable[[Any], axidev_osk.Map]:
    """A binding giving the theme whose ID ``name`` gives, or the first theme when none has it."""

    def find(state: Any) -> axidev_osk.Map:
        listed, wanted = _listed(themes, state), name(state)
        return next((entry for entry in listed if entry["id"] == wanted), listed[0])

    return find


def look(current: Callable[[Any], axidev_osk.Map]) -> axidev_osk.Map:
    """The profile ``theme`` that follows the theme ``current`` gives."""

    def qss(state: Any) -> str:
        entry = current(state)
        keys = _KEYS + _WHEEL + _STRIP_CORNERS if entry["style"] is None else _STYLE_KEYS + _WHEEL + _STYLE_WHEEL
        return _stylesheet(_FRAME + keys + _STRIP + entry["qss"], colors(entry, state))

    def palette(state: Any) -> axidev_osk.Map:
        entry = current(state)
        if entry["palette"] is not None:
            return resolve(entry["palette"], state)
        found = colors(entry, state)
        return {
            "window": found["window"],
            "base": found["window"],
            "alternate_base": found["raised"],
            "window_text": found["text"],
            "text": found["text"],
            "button": found["button"] if entry["style"] is None else _see_through(found["button"]),
            "button_text": found["text"],
            "highlight": found["accent"],
            "highlighted_text": found["window"],
            "placeholder_text": found["muted"],
        }

    return {
        "style": lambda state: current(state)["style"],
        "qss": qss,
        "palette": palette,
        "font": lambda state: current(state)["font"],
    }


def pointer_locator(current: Callable[[Any], axidev_osk.Map]) -> axidev_osk.Map:
    """The ``pointer_locator`` colors of the theme ``current`` gives."""

    return {"gap_color": lambda state: colors(current(state), state)["gap"]}


def hot_corners(current: Callable[[Any], axidev_osk.Map]) -> axidev_osk.Map:
    """The ``hot_corners`` indicator colors of the theme ``current`` gives."""

    def see_through(alpha: str, color: str) -> axidev_osk.Binding:
        return lambda state: f"#{alpha}{colors(current(state), state)[color][1:]}"

    return {
        "indicator_background": see_through("dc", "window"),
        "indicator_track": see_through("b4", "edge"),
        "indicator_progress": see_through("eb", "accent"),
        "indicator_center": see_through("c3", "latched"),
    }


def colors(entry: axidev_osk.Map, state: Any) -> dict[str, str]:
    """Every color of a theme, with those it leaves out made from the others."""

    found: _Colors = {}
    for color, value in entry["colors"].items():
        found[color] = _check_color(entry["name"], color, value(state) if callable(value) else value)
    for color, derive in DERIVED_COLORS.items():
        if color not in found:
            found[color] = derive(found)
    return found


def _listed(themes: Themes, state: Any) -> list[axidev_osk.Map]:
    """The themes, without those whose ID an earlier one has, so a config can replace a native style's theme."""

    listed: dict[str, axidev_osk.Map] = {}
    for entry in themes(state) if callable(themes) else themes:
        listed.setdefault(entry["id"], entry)
    return list(listed.values())


def _check_color(name: str, color: str, value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch("#[0-9a-fA-F]{6}", value) is None:
        raise ValueError(f"Theme {name!r} has {value!r} as {color}, which must be a color such as '#1c3328'")
    return value


def _see_through(color: str) -> str:
    """A key color that lets the pointer's glow show under a key a Qt style draws."""

    return "#99" + color[1:]


def _channels(color: str) -> list[int]:
    return [int(color[index : index + 2], 16) for index in (1, 3, 5)]


def _mix(color: str, other: str, amount: float) -> str:
    """``color`` moved by ``amount``, from 0 to 1, toward ``other``."""

    return "#" + "".join(f"{round(a + (b - a) * amount):02x}" for a, b in zip(_channels(color), _channels(other)))


def _stylesheet(rules: str, colors: Mapping[str, str]) -> str:
    channels = {f"{name}_rgb": ", ".join(str(channel) for channel in _channels(color)) for name, color in colors.items()}
    return Template(rules).substitute(colors, **channels)
