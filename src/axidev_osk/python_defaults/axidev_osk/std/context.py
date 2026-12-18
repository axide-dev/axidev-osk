"""Reading what the launch said about where and how the keyboard runs.

``app.context`` holds the entries given with ``--context`` or
``AXIDEV_OSK_CONTEXT``, in order. The engine gives them no meaning. Login
screens give ``login`` and lock screens give ``lock``; any other entry, such
as ``no-ghost`` or ``theme=dark``, is between whoever starts the keyboard and
the profile.
"""

from __future__ import annotations

from typing import Any

from ... import axidev_osk


def has(state: Any, entry: str) -> bool:
    """Whether ``entry`` was given, written exactly so."""

    return entry in (axidev_osk.read(state, "app.context") or ())


def value(state: Any, name: str) -> str | None:
    """What follows ``name=``, from the last entry that gives it, or ``None``."""

    found = None
    for entry in axidev_osk.read(state, "app.context") or ():
        key, equals, given = entry.partition("=")
        if equals and key.strip() == name:
            found = given.strip()
    return found
