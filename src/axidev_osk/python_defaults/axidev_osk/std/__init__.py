"""Standard library: keyboard conventions built only from ``axidev_osk`` primitives."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from . import board, context, controls, failures, keys, layouts, locator, prompts, rpc, styles, themes, wheel, windows
from .styles import lit

__all__ = [
    "board",
    "context",
    "controls",
    "failures",
    "keys",
    "layouts",
    "lit",
    "locator",
    "prompts",
    "rpc",
    "styles",
    "themes",
    "wheel",
    "windows",
    "with_handlers",
    "with_state",
]


def with_state(state: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return a profile ``state`` map with the library's variables declared under ``std``."""

    merged: dict[str, Any] = dict(state or {})
    if "std" in merged:
        raise ValueError("Profile state cannot declare std; the library declares it")
    merged["std"] = {**keys.STATE, **windows.STATE, **controls.STATE, **wheel.STATE, **failures.STATE, **locator.STATE, **rpc.STATE}
    return merged


def with_handlers(
    on: Mapping[str, Any] | None = None, also: Sequence[Mapping[str, Any]] = (), *, failure_notice: bool = False
) -> dict[str, Any]:
    """Return a profile ``on`` table with the event handlers the library needs added.

    The library clears its latches on ``keyboard.reset``, moves and resizes a
    window its title bar or resize grip drags with the left mouse button, and
    left-clicks where a dwell completes. With ``failure_notice`` it also shows
    ``failures.notice_window`` on ``callback.failed`` and ``action.failed``;
    the profile must then have that window. ``also`` adds handler tables some
    helpers give, such as ``locator.on`` and ``rpc.on``. A profile handler for the same event
    runs after the library's.
    """

    own: dict[str, Any] = {
        "keyboard.reset": keys.on_reset,
        "window.dragged": windows.on_dragged,
        "window.resize_dragged": windows.on_resize_dragged,
        "dwell.completed": windows.on_dwell_completed,
    }
    if failure_notice:
        own["callback.failed"] = failures.on_callback_failed
        own["action.failed"] = failures.on_action_failed
    library = [own, *also]
    merged: dict[str, Any] = dict(on or {})
    for table in reversed(library):
        for event, handler in table.items():
            existing = merged.get(event)
            if existing is None:
                merged[event] = handler
            else:
                merged[event] = [handler, *(existing if isinstance(existing, list) else [existing])]
    return merged
