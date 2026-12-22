"""Where the root config comes from: the user's file, the machine's, or the bundled one.

A config is a Lua file that returns a root config table. The first file found
is used, and replaces the others entirely. ``require`` in it finds the bundled
modules, ``axidev_osk``, those under it, and the bundled config as
``axidev_osk.default_config``, then the files beside the config.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from .config.profile import RootConfig
from .lua import LuaRuntime

_logger = logging.getLogger(__name__)

_PACKAGE = Path(str(files("axidev_osk")))
LIBRARY = _PACKAGE / "lua_library"
FILE_NAME = "config.lua"
DEFAULT_CONFIG = _PACKAGE / "default_config" / FILE_NAME
MODULES = {"axidev_osk.default_config": DEFAULT_CONFIG}


@dataclass(frozen=True, slots=True)
class ConfigSource:
    """One place a root config can come from."""

    name: str
    """What the user knows it by: the path of a file, or ``the bundled config``."""
    load: Callable[[], object]
    """Return the root config as plain data and functions, or raise when it cannot."""


@dataclass(frozen=True, slots=True)
class ConfigFailure:
    """A config that could not be used."""

    source: str
    message: str


@dataclass(frozen=True, slots=True)
class ChosenConfig:
    """The first usable root config, and why those before it were not."""

    root: RootConfig
    source: str
    failures: tuple[ConfigFailure, ...]


def file_source(path: Path) -> ConfigSource:
    return ConfigSource(str(path), lambda: LuaRuntime((LIBRARY, path.parent), MODULES).run_file(path))


def bundled_source() -> ConfigSource:
    return ConfigSource("the bundled config", lambda: LuaRuntime((LIBRARY,), MODULES).run_file(DEFAULT_CONFIG))


def config_sources() -> list[ConfigSource]:
    """The user's file and the machine's when they exist, then the bundled config."""

    paths = [folder / "axidev-osk" / FILE_NAME for folder in _config_folders()]
    return [*(file_source(path) for path in paths if _is_there(path)), bundled_source()]


def _is_there(path: Path) -> bool:
    """Whether something is at ``path``, usable or not, so a config that cannot be read is reported."""

    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def _config_folders() -> Iterable[Path]:
    if sys.platform == "win32":
        return [Path(folder) for folder in (os.environ.get("APPDATA"), os.environ.get("PROGRAMDATA")) if folder]
    user = os.environ.get("XDG_CONFIG_HOME", "")
    # The XDG specification ignores a relative path.
    return [Path(user) if os.path.isabs(user) else Path.home() / ".config", Path("/etc")]


def choose_config(sources: Sequence[ConfigSource], decode: Callable[[object], RootConfig]) -> ChosenConfig:
    """Load and decode the first of ``sources`` that can be; raise the last one's error when none can."""

    failures: list[ConfigFailure] = []
    for source in sources[:-1]:
        try:
            return ChosenConfig(decode(source.load()), source.name, tuple(failures))
        except Exception as error:
            _logger.exception("Cannot use the config %s", source.name)
            failures.append(ConfigFailure(source.name, str(error)))
    last = sources[-1]
    return ChosenConfig(decode(last.load()), last.name, tuple(failures))
