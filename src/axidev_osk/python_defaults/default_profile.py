"""Default config: the bundled US ISO keyboard, a small social profile, and a wheel keyboard, written like a Lua config.

Everything here is profile knowledge: where each board position sits on the
grid, which layout is active, which keys latch, the settings strip, the prompts, and how
corners and quit requests behave. The engine knows none of it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import axidev_osk
from .axidev_osk import std
from .axidev_osk.std import board, context, controls, failures, keys, layouts, prompts, themes, wheel, windows

KEYBOARD = "keyboard"
KEYBOARD_OPACITY = 0.85
DWELL = "keyboard-dwell"
QUIT_PROMPT = "quit-prompt"
PERMISSION_PROMPT = "permission-prompt"
LOGOUT_NOTICE = "permission-logout"
TERMINAL_NOTICE = "permission-terminal-opened"
NO_TERMINAL_NOTICE = "permission-no-terminal"

UNIT = 4
NAV_START = 68
KEY_UNIT_PX = 32
GRID_GAP_PX = 4
OVERLAY = {"placement": "center", "screen_margin": 16}
# Closing a prompt cancels it, so the profile hides it instead of the engine asking to quit.
PROMPT_OPTS = {"overlay": OVERLAY, "default_close": False}

# Where each button of the keyboard sits: row, column in quarter units, width
# in key units, then a board position (whose key comes from the active layout)
# or one of the profile's own buttons, "ghost" or "ctrl-space".
SPOTS: list[tuple[int, int, float, str]] = [
    *[(row, column, width, position) for position, row, column, width in board.TKL],
    (0, 64, 1.0, "ctrl-space"),
    (2, 54, 1.0, "ghost"),
]


def _dense_columns(spots: list[tuple[int, int, float, str]]) -> dict[int, int]:
    """Map sparse quarter-unit columns to grid columns, dropping empty ones."""

    occupied = sorted({column + offset for _row, column, width, _ in spots for offset in range(int(width * UNIT))})
    return {column: index for index, column in enumerate(occupied)}


def _cells() -> list[dict[str, int]]:
    body = [spot for spot in SPOTS if spot[0] > 0]
    function_left = [spot for spot in SPOTS if spot[0] == 0 and spot[1] < NAV_START]
    body_columns = _dense_columns(body)
    left_columns = _dense_columns(function_left)
    cells = []
    for row, column, width, _ in SPOTS:
        columns = left_columns if row == 0 and column < NAV_START else body_columns
        cells.append({"row": row, "column": columns[column], "row_span": 1, "column_span": int(width * UNIT)})
    return cells


def _ghost_offered(state: Any) -> bool:
    """Not on login and lock screens, which have no hot corner to bring a ghosted keyboard back, nor with ``no-ghost``."""

    return not any(context.has(state, entry) for entry in ("login", "lock", "no-ghost"))


def _key_node(spot: tuple[int, int, float, str], cell: dict[str, int]) -> axidev_osk.Map:
    _row, _column, width, what = spot
    placement = {
        "cell": cell,
        "min_width": max(KEY_UNIT_PX, round(KEY_UNIT_PX * width)),
        "min_height": KEY_UNIT_PX,
    }
    if what == "ghost":
        return windows.ghost_button(KEYBOARD, {"id": "ghost", "visible": _ghost_offered, **placement})
    if what == "ctrl-space":
        return _ctrl_space_button(placement)
    return keys.at(what, layouts.LAYOUTS, _layout, placement)


THEMES = [
    themes.theme(
        "Axidev",
        id="axidev",
        window="#0b0b10",
        button="#151520",
        text="#f5f6fa",
        accent="#e61e8c",
        raised="#12121a",
        hover="#1d1a27",
        pressed="#101018",
        latched="#2a1421",
        disabled="#0f0f16",
        border="#2e2a3f",
        edge="#242433",
        muted="#b9bbc7",
        title_hover="#171723",
        veil="#ffffff",
        gap="#242424",
    ),
    themes.system("System colors", id="system"),
]
"""The themes the menu offers before the installed Qt styles; the first is the one used when the saved theme is gone."""

NATIVE_ROWS = 14
"""Room in the theme menu for Qt styles; a machine rarely has more than a handful."""

HIDDEN_STYLES = ["windowsvista"]
"""Qt styles the menu leaves out: this one is hard to read on a dark desktop."""

# Settings every profile shares, so they survive a profile switch.
DWELL_SETTINGS: dict[str, tuple[str, Any]] = {
    "enabled": ("boolean", False),
    "delay_ms": ("integer", 200),
    "dead_zone_px": ("integer", 10),
    "full_speed_px_s": ("number", 20),
    "stop_speed_px_s": ("number", 240),
    "maximum_progress_rate": ("number", 1.75),
    "indicator_start_progress": ("number", 0.25),
    "direction_reversal_progress_factor": ("number", 0.5),
    "movement_penalty_px": ("number", 15),
    "distance_curve_full_px": ("number", 200),
    "velocity_release_ms": ("integer", 100),
}
SHARED_STATE = {
    "settings": {
        "layout": axidev_osk.var("string", "us", saved=True),
        "theme": axidev_osk.var("string", "axidev", saved=True),
        "opacity": axidev_osk.var("number", KEYBOARD_OPACITY, saved=True),
        "dwell": {name: axidev_osk.var(var_type, default, saved=True) for name, (var_type, default) in DWELL_SETTINGS.items()},
    }
}


def _setting(*path: str) -> axidev_osk.Binding:
    return lambda state: axidev_osk.read(state, ["settings", *path])


def _layout(state: Any) -> str:
    """The chosen layout, or US when the saved name is one this keyboard no longer has."""

    name = state.settings.layout
    return name if name in layouts.LAYOUTS else "us"


def _themes(state: Any) -> list[axidev_osk.Map]:
    return [*THEMES, *(themes.native(style) for style in state.system.styles if style not in HIDDEN_STYLES)]


_theme = themes.chosen(_themes, lambda state: state.settings.theme)
"""A binding giving the theme in use."""


def _ctrl_space_button(placement: axidev_osk.Map) -> axidev_osk.Map:
    """Ctrl+Space in one press, the shortcut many systems give voice dictation."""

    def ctrl_down(state: Any) -> bool:
        return any(keys.key_down(state, name) for name in ("CtrlLeft", "CtrlRight"))

    def press(ctx: Any, event: Any) -> list[axidev_osk.Map]:
        del event
        # A Ctrl already held, such as a latched one, does the work and stays held after the release.
        mods = [] if ctrl_down(ctx.state) else ["Ctrl"]
        return [axidev_osk.keyboard.down("Space", mods=mods, repeat=False)]

    return axidev_osk.button(
        id="ctrl-space",
        label="Ctrl\nSpace",
        style=std.lit(active=lambda state: ctrl_down(state) and keys.key_down(state, "Space")),
        on_press=press,
        on_release=lambda ctx, event: [axidev_osk.keyboard.up("Space")],
        **placement,
    )


def _key_nodes() -> list[axidev_osk.Map]:
    return [_key_node(spot, cell) for spot, cell in zip(SPOTS, _cells(), strict=True)]


# Dwell option, caption, minimum, maximum, step, unit. Each range holds the
# default and stays inside the dwell validation; the full speed and stop speed
# bounds follow each other so the two never cross.
DWELL_STEPPERS: list[tuple[str, str, Any, Any, Any, str]] = [
    ("delay_ms", "Delay", 50, 2000, 50, " ms"),
    ("dead_zone_px", "Dead zone", 0, 50, 2, " px"),
    (
        "full_speed_px_s",
        "Full speed",
        0,
        lambda state: min(200, axidev_osk.read(state, "settings.dwell.stop_speed_px_s") - 5),
        5,
        " px/s",
    ),
    (
        "stop_speed_px_s",
        "Stop speed",
        lambda state: axidev_osk.read(state, "settings.dwell.full_speed_px_s") + 5,
        1000,
        20,
        " px/s",
    ),
    ("maximum_progress_rate", "Max progress rate", 1.0, 4.0, 0.25, ""),
    ("indicator_start_progress", "Indicator start", 0.0, 1.0, 0.05, ""),
    ("direction_reversal_progress_factor", "Reversal factor", 0.0, 1.0, 0.05, ""),
    ("movement_penalty_px", "Movement penalty", 1, 100, 1, " px"),
    ("distance_curve_full_px", "Distance curve", 10, 1000, 10, " px"),
    ("velocity_release_ms", "Velocity release", 10, 1000, 10, " ms"),
]


def _with_unit(unit: str) -> Any:
    def show(value: float) -> str:
        text = f"{value:.2f}" if isinstance(value, float) and not value.is_integer() else f"{value:g}"
        return f"{text}{unit}"

    return show


def _profile_dropdown(window: str, group: str) -> tuple[axidev_osk.Map, axidev_osk.Map]:
    return controls.dropdown(
        f"{window}:profile-menu",
        [(name, caption) for name, caption, _build in PROFILES],
        value=lambda state: axidev_osk.read(state, "app.profile"),
        on_select=lambda ctx, profile: [axidev_osk.profile.switch(profile)],
        label="Profile",
        group=group,
    )


def _layout_dropdown(window: str, group: str) -> tuple[axidev_osk.Map, axidev_osk.Map]:
    return controls.dropdown(
        f"{window}:layout-menu",
        [(name, name.upper()) for name in layouts.LAYOUTS],
        value=_layout,
        on_select=lambda ctx, name: [axidev_osk.state.set("settings.layout", name)],
        label="Layout",
        group=group,
    )


def _theme_dropdown(window: str, group: str) -> tuple[axidev_osk.Map, axidev_osk.Map]:
    return controls.dropdown(
        f"{window}:theme-menu",
        themes.choices(_themes),
        value=lambda state: _theme(state)["id"],
        on_select=lambda ctx, name: [axidev_osk.state.set("settings.theme", name)],
        label="Theme",
        group=group,
        rows=len(THEMES) + NATIVE_ROWS,
    )


def _dwell_menu(window: str, group: str, columns: int) -> tuple[axidev_osk.Map, axidev_osk.Map]:
    # An empty column between two columns of steppers keeps each caption with its own buttons.
    last = 2 * columns - 2
    items: list[axidev_osk.Map] = [
        controls.checkbox(
            f"{window}:dwell-enabled",
            "Dwell enabled",
            "settings.dwell.enabled",
            {"cell": {"row": 0, "column": 0, "column_span": last + 1}},
        ),
        controls.separator(f"{window}:dwell-separator", cell={"row": 1, "column": 0, "column_span": last + 1}),
    ]
    if columns > 1:
        items.append(axidev_osk.spacer(id=f"{window}:dwell-gap", min_width=16, cell={"row": 2, "column": 1}))
    for index, (name, caption, minimum, maximum, step, unit) in enumerate(DWELL_STEPPERS):
        items.append(
            controls.stepper(
                f"{window}:dwell-{name}",
                f"settings.dwell.{name}",
                minimum=minimum,
                maximum=maximum,
                step=step,
                label=caption,
                format=_with_unit(unit),
                opts={"cell": {"row": 2 + index // columns, "column": 2 * (index % columns)}},
            )
        )
    return controls.menu(
        f"{window}:dwell-menu",
        "Dwell settings",
        items,
        group=group,
        panel=axidev_osk.grid,
        panel_opts={"spacing": 6, "column_stretch": [1, 0, 1][: last + 1]},
    )


def settings_strip(window: str, *, wide: bool) -> axidev_osk.Map:
    """The collapsed settings strip every window carries: profile, layout, theme, keyboard opacity, and dwell settings.

    A ``wide`` window has room for them in one row; the others stack them.
    """

    strip_id = f"{window}:strip"
    group = controls.strip_group(strip_id)
    profile_button, profile_panel = _profile_dropdown(window, group)
    layout_button, layout_panel = _layout_dropdown(window, group)
    theme_button, theme_panel = _theme_dropdown(window, group)
    dwell_button, dwell_panel = _dwell_menu(window, group, columns=2 if wide else 1)
    return controls.strip(
        strip_id,
        [
            profile_button,
            layout_button,
            theme_button,
            controls.stepper(
                f"{window}:opacity",
                "settings.opacity",
                minimum=0.3,
                maximum=1.0,
                step=0.05,
                label="Opacity",
                format=lambda value: f"{value:.2f}",
            ),
            dwell_button,
        ],
        panels=[profile_panel, layout_panel, theme_panel, dwell_panel],
        title="Settings",
        direction="horizontal" if wide else "vertical",
        opts={
            # Closed, the strip's own button leaves room above the window's edge.
            "margins": lambda state: [10, 0, 10, 10 if controls.menu_open(state, strip_id) else 2],
            "style": themes.STRIP_STYLE,
        },
    )


def _status_label() -> axidev_osk.Map:
    """Why keyboard output is unavailable, shown under a keyboard only while it is."""

    return axidev_osk.label(
        id="keyboard-status",
        text=lambda state: axidev_osk.read(state, "keyboard.status") or "",
        visible=lambda state: not axidev_osk.read(state, "keyboard.ready"),
        word_wrap=True,
        style={"object_name": "statusLabel"},
    )


def _with_settings(windows: list[axidev_osk.Map], wide: str | None = None) -> list[axidev_osk.Map]:
    """Give every window the settings strip, which takes the place of its content's bottom margin.

    ``wide`` names the window with room for the settings in one row.
    """

    framed = []
    for window in windows:
        content = window["content"]
        left, top, right, _bottom = content.get("margins", [0, 0, 0, 0])
        window = axidev_osk.merge(window, {"content": axidev_osk.merge(content, {"margins": [left, top, right, 0]})})
        framed.append(controls.with_strip(window, settings_strip(window["id"], wide=window["id"] == wide)))
    return framed


def keyboard_window() -> axidev_osk.Map:
    return axidev_osk.window(
        id=KEYBOARD,
        title="axidev OSK",
        opacity=windows.ghost_opacity(KEYBOARD, _setting("opacity")),
        input_blocked=windows.ghost_blocked(KEYBOARD),
        show_on_start=True,
        default_close=False,
        overlay=OVERLAY,
        chrome={"enabled": True},
        content=axidev_osk.box(
            id="keyboard-surface",
            margins=[10, 10, 10, 10],
            spacing=8,
            children=[
                axidev_osk.grid(
                    id="keyboard-grid",
                    spacing=GRID_GAP_PX,
                    style={"object_name": "keyboard"},
                    children=std.locator.colored(_key_nodes()),
                ),
                _status_label(),
            ],
        ),
    )


def _hide(window: str) -> axidev_osk.Callback:
    return lambda ctx, event: [axidev_osk.window.hide(window)]


def _notice(window: str, title: str, message: str | axidev_osk.Binding) -> axidev_osk.Map:
    return prompts.prompt_window(
        window,
        title=title,
        message=message,
        glyph="i",
        buttons=[prompts.prompt_button(f"{window}:ok", "OK", _hide(window), accept=True)],
        opts=PROMPT_OPTS,
    )


def _quit_prompt(hint: str | None) -> axidev_osk.Map:
    return prompts.prompt_window(
        QUIT_PROMPT,
        title="Close axidev-osk?",
        message="Do you want to close axidev-osk? This will stop OSK input.",
        danger=True,
        hint=hint,
        opts=PROMPT_OPTS,
        buttons=[
            prompts.prompt_button(f"{QUIT_PROMPT}:yes", "Yes", lambda ctx, event: [axidev_osk.app.quit()], accept=True),
            prompts.prompt_button(f"{QUIT_PROMPT}:no", "No", _hide(QUIT_PROMPT), accept=False),
        ],
    )


def prompt_windows() -> list[axidev_osk.Map]:
    return [
        _quit_prompt(
            "Tip: if you only want to hide OSK, move your cursor into "
            "the screen corner; the hot-corner sensor will hide it without "
            "shutting the app down."
        ),
        prompts.prompt_window(
            PERMISSION_PROMPT,
            title="Linux Input Permission",
            message="Keyboard output is blocked by Linux permissions.",
            glyph="?",
            hint=(
                "Choose Open In Terminal to run permission setup where sudo can prompt. "
                "If you already ran setup, this session may just need a log out and back in."
            ),
            opts={**PROMPT_OPTS, "minimum_size": [560, 150]},
            buttons=[
                axidev_osk.button(
                    id=f"{PERMISSION_PROMPT}:open_terminal",
                    label="Open In Terminal",
                    on_release=lambda ctx, event: [
                        axidev_osk.window.hide(PERMISSION_PROMPT),
                        axidev_osk.linux.open_permission_setup(),
                    ],
                ),
                axidev_osk.button(
                    id=f"{PERMISSION_PROMPT}:already_configured",
                    label="Already Configured",
                    on_release=lambda ctx, event: [
                        axidev_osk.window.hide(PERMISSION_PROMPT),
                        axidev_osk.window.show(LOGOUT_NOTICE),
                    ],
                ),
                axidev_osk.button(
                    id=f"{PERMISSION_PROMPT}:cancel",
                    label="Cancel",
                    on_release=_hide(PERMISSION_PROMPT),
                ),
            ],
        ),
        _notice(
            LOGOUT_NOTICE,
            "Log Out Required",
            "The Linux permission setup may already be applied, but this desktop session "
            "does not have the updated group membership yet.\n\n"
            "Log out and back in, then relaunch axidev-osk and test keyboard output again.",
        ),
        _notice(
            TERMINAL_NOTICE,
            "Terminal Opened",
            "A terminal window was opened for Linux permission setup.\n\n"
            "Complete the sudo prompt there. When setup finishes, log out and back in, "
            "then relaunch axidev-osk and test keyboard output again.",
        ),
        _notice(
            NO_TERMINAL_NOTICE,
            "No Terminal Launcher Found",
            lambda state: axidev_osk.read(state, "keyboard.permission_setup_text") or "",
        ),
    ]


def _on_close_requested(ctx: Any, event: Any) -> list[axidev_osk.Map]:
    """Closing the keyboard asks first; closing a prompt or notice hides it, like its cancel button."""

    if event["window"] == KEYBOARD:
        return [axidev_osk.window.show(QUIT_PROMPT)]
    return [axidev_osk.window.hide(event["window"])]


def _on_permission_setup_opened(ctx: Any, event: Any) -> list[axidev_osk.Map]:
    return [axidev_osk.window.show(TERMINAL_NOTICE if event["opened"] else NO_TERMINAL_NOTICE)]


SOCIAL_KEYS = [("↑", "Up"), ("↓", "Down"), ("L", "L"), ("K", "K")]


def _social_keys() -> list[axidev_osk.Map]:
    return [
        keys.key(label, output, {"min_width": KEY_UNIT_PX * 2, "min_height": KEY_UNIT_PX * 2})
        for label, output in SOCIAL_KEYS
    ]


def social_window() -> axidev_osk.Map:
    """A small keyboard for scrolling a feed, opening where the main keyboard was."""

    return axidev_osk.window(
        id=KEYBOARD,
        title="axidev OSK: social",
        opacity=_setting("opacity"),
        show_on_start=True,
        default_close=False,
        overlay=OVERLAY,
        chrome={"enabled": True},
        content=axidev_osk.box(
            id="social-surface",
            margins=[10, 10, 10, 10],
            spacing=8,
            children=[
                axidev_osk.box(
                    id="social-keys",
                    direction="horizontal",
                    spacing=GRID_GAP_PX,
                    children=std.locator.colored(_social_keys()),
                ),
                _status_label(),
            ],
        ),
    )


def social_profile() -> axidev_osk.Map:
    return axidev_osk.profile(
        state=std.with_state(),
        theme=themes.look(_theme),
        windows=_with_settings([social_window(), _quit_prompt(None), failures.notice_window(PROMPT_OPTS)]),
        attachments=[
            axidev_osk.pointer_locator(
                id="keyboard-locator",
                window=KEYBOARD,
                radius_percent=30,
                maximum_opacity_percent=60,
                radius_standard_deviations=3,
                **themes.pointer_locator(_theme),
            ),
        ],
        on=std.with_handlers(
            {
                "window.close_requested": _on_close_requested,
                "app.quit_requested": lambda ctx, event: [axidev_osk.window.show(QUIT_PROMPT)],
                "app.activated": lambda ctx, event: windows.reveal(ctx.state, KEYBOARD),
            },
            also=[std.locator.on(_social_keys())],
            failure_notice=True,
        ),
    )


def _wheel() -> axidev_osk.Map:
    """The 10-slice wheel, each slice and the center glowing their own locator color."""

    canvas = wheel.wheel(
        "wheel",
        wheel.TKL,
        layouts.LAYOUTS,
        _layout,
        {"min_width": 260, "min_height": 260},
        inner=0.34,
        spacing=GRID_GAP_PX,
    )
    return axidev_osk.merge(canvas, {"children": std.locator.colored(canvas["children"])})


def wheel_window() -> axidev_osk.Map:
    """The keyboard as a 10-slice wheel, opening where the main keyboard was."""

    return axidev_osk.window(
        id=KEYBOARD,
        title="axidev OSK: wheel",
        opacity=windows.ghost_opacity(KEYBOARD, _setting("opacity")),
        input_blocked=windows.ghost_blocked(KEYBOARD),
        show_on_start=True,
        default_close=False,
        overlay=OVERLAY,
        chrome={"enabled": True},
        content=axidev_osk.box(
            id="wheel-surface",
            margins=[10, 10, 10, 10],
            spacing=8,
            children=[
                _wheel(),
                _status_label(),
            ],
        ),
    )


def _keyboard_attachments() -> list[axidev_osk.Map]:
    """Dwell, the pointer glow, hot corners, and the lock-screen panel, all on the keyboard window."""

    return [
        axidev_osk.dwell(
            id=DWELL,
            window=KEYBOARD,
            **{name: _setting("dwell", name) for name in DWELL_SETTINGS},
        ),
        axidev_osk.pointer_locator(
            id="keyboard-locator",
            window=KEYBOARD,
            radius_percent=30,
            maximum_opacity_percent=60,
            radius_standard_deviations=3,
            **themes.pointer_locator(_theme),
        ),
        axidev_osk.hot_corners(
            id="hot-corners",
            corners=["top_left", "top_right", "bottom_left", "bottom_right"],
            **themes.hot_corners(_theme),
        ),
        axidev_osk.secure_input_panel(id="lock-screen-panel", window=KEYBOARD),
    ]


def _keyboard_handlers(colored: list[axidev_osk.Map]) -> dict[str, Any]:
    """The keyboard window's handlers, with ``std.locator`` coloring the ``colored`` buttons."""

    return std.with_handlers(
        {
            "hot_corner.triggered": lambda ctx, event: windows.corner_toggle(ctx.state, KEYBOARD),
            "window.close_requested": _on_close_requested,
            "app.quit_requested": lambda ctx, event: [axidev_osk.window.show(QUIT_PROMPT)],
            "app.activated": lambda ctx, event: windows.reveal(ctx.state, KEYBOARD),
            "keyboard.permission_required": lambda ctx, event: [axidev_osk.window.show(PERMISSION_PROMPT)],
            "linux.permission_setup_opened": _on_permission_setup_opened,
        },
        also=[std.locator.on(colored)],
        failure_notice=True,
    )


def wheel_profile() -> axidev_osk.Map:
    return axidev_osk.profile(
        state=std.with_state(),
        theme=themes.look(_theme),
        windows=_with_settings([wheel_window(), *prompt_windows(), failures.notice_window(PROMPT_OPTS)]),
        attachments=_keyboard_attachments(),
        on=_keyboard_handlers(_wheel()["children"]),
    )


def keyboard_profile() -> axidev_osk.Map:
    """The keyboard the app starts with."""

    return axidev_osk.profile(
        state=std.with_state(),
        theme=themes.look(_theme),
        windows=_with_settings([keyboard_window(), *prompt_windows(), failures.notice_window(PROMPT_OPTS)], wide=KEYBOARD),
        attachments=_keyboard_attachments(),
        on=_keyboard_handlers(_key_nodes()),
    )


PROFILES: list[tuple[str, str, Callable[[], axidev_osk.Map]]] = [
    ("default", "Default", keyboard_profile),
    ("social", "Social", social_profile),
    ("wheel", "Wheel", wheel_profile),
]
"""Every bundled profile: its name, its caption in the profile menu, and how it is built."""


def build_default_config() -> axidev_osk.Map:
    """Return the bundled root config: the keyboard the app starts with, the social profile, and the wheel."""

    return axidev_osk.config(
        active_profile="default",
        save_profile=True,
        state=SHARED_STATE,
        profiles={name: build() for name, _caption, build in PROFILES},
    )
