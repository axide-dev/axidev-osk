"""Keep the state variables declared ``saved``, and the last profile used, in one JSON file.

The file holds ``{"profile": id, "shared": {...}, "profiles": {id: {...}}}``,
with each variable's value at its state path. The desktop keyboard and the
lock-screen keyboard run as separate processes of one user and share it, so a
write reads the file again and replaces only what this process changed.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QIODevice, QObject, QSaveFile, QStandardPaths, QTimer

from ..config.variables import StatePath
from ..messages import DataMap, DataValue
from ..runtime.profile_runtime import SavedValues

if TYPE_CHECKING:
    from ..runtime.dispatcher import Dispatcher

_logger = logging.getLogger(__name__)
_WRITE_DELAY_MS = 500


def saved_state_path() -> Path:
    """The current user's file: under ``~/.local/state`` on Linux and ``%LOCALAPPDATA%`` on Windows."""

    root = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericStateLocation)
    return Path(root) / "axidev-osk" / "state.json"


class SavedStateService(QObject):
    """Read the saved values once, and write each change shortly after it happens and when the app stops.

    A file that cannot be read counts as empty, and a write that fails is
    logged and tried again with the next change, so neither stops the keyboard.
    """

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = path
        self._content = _read(path)
        self._changes: dict[StatePath, DataValue] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_WRITE_DELAY_MS)
        self._timer.timeout.connect(self._write)

    def start(self, dispatcher: Dispatcher) -> None:
        """Nothing to observe: values are asked for when a profile starts, and changes arrive as actions."""

        del dispatcher

    def stop(self) -> None:
        self._timer.stop()
        self._write()

    @property
    def profile(self) -> str | None:
        """The last profile saved, which the root config may no longer have."""

        profile = self._content.get("profile")
        return profile if isinstance(profile, str) else None

    def values(self, profile: str) -> SavedValues:
        return SavedValues(shared=_branch(self._content, "shared"), own=_branch(_branch(self._content, "profiles"), profile))

    def save(self, profile: str | None, path: StatePath, value: DataValue) -> None:
        """Save the variable at ``path`` of ``profile``, or of the shared state when ``profile`` is ``None``."""

        self._change(("shared", *path) if profile is None else ("profiles", profile, *path), value)

    def save_profile(self, profile: str) -> None:
        self._change(("profile",), profile)

    def _change(self, where: StatePath, value: DataValue) -> None:
        _put(self._content, where, value)
        self._changes[where] = value
        # Not restarted by later changes, so a long slider drag is still written as it goes.
        if not self._timer.isActive():
            self._timer.start()

    def _write(self) -> None:
        if not self._changes:
            return
        content = _read(self._path)
        for where, value in self._changes.items():
            _put(content, where, value)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            _logger.warning("Cannot save state to %s: %s", self._path, error)
            return
        # Replaces the file in one step, so a crash never leaves half of it.
        file = QSaveFile(str(self._path))
        data = json.dumps(content, ensure_ascii=False, indent=2).encode("utf-8")
        if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
            _logger.warning("Cannot save state to %s: %s", self._path, file.errorString())
            return
        self._changes.clear()


def _read(path: Path) -> DataMap:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        _logger.warning("Ignoring the saved state in %s: %s", path, error)
        return {}
    if not isinstance(content, dict):
        _logger.warning("Ignoring the saved state in %s: it is not a map", path)
        return {}
    return content


def _branch(content: DataMap, name: str) -> DataMap:
    branch = content.get(name)
    return branch if isinstance(branch, dict) else {}


def _put(content: DataMap, where: StatePath, value: DataValue) -> None:
    for segment in where[:-1]:
        child = content.get(segment)
        if not isinstance(child, dict):
            child = content[segment] = {}
        content = child
    content[where[-1]] = value
