"""One Lua state, and the conversion of values between it and the engine.

A Lua value reaches the engine as plain data: a table with the keys 1 to n is
a list, any other table a map with string keys, and a hole in a list is
``None``. An empty table is an empty map, which every decoder that expects a
list accepts as an empty one. A function becomes a ``LuaFunction``.

The engine's plain data reaches Lua as tables, where a map leaves out a key
whose value is ``None``. State reaches it as a read-only table that looks each
value up when it is read, so the engine still knows which paths a function
read.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

from lupa import lua54

from ..runtime.functions import CallbackContext
from ..runtime.state import StateView

_logger = logging.getLogger(__name__)

_SHARED_TYPES = frozenset({str, int, float, bool, type(None)})
"""Types both languages hold as they are."""


class LuaError(Exception):
    """Lua code failed, or gave a value the engine cannot read."""


class LuaFunction:
    """A Lua function the engine calls with its own values and gets plain data from."""

    __slots__ = ("_runtime", "_function")

    def __init__(self, runtime: LuaRuntime, function: Any) -> None:
        self._runtime = runtime
        self._function = function

    def __call__(self, *arguments: object) -> object:
        """Return the first value the function returns."""

        results = self._runtime.call(self._function, *arguments)
        return results[0] if results else None


class LuaRuntime:
    """A Lua state whose ``require`` finds ``modules`` by name, then searches ``folders``, the first one first."""

    def __init__(self, folders: Sequence[Path], modules: Mapping[str, Path] | None = None) -> None:
        self._folders = tuple(folders)
        self._modules = dict(modules or {})
        runtime_type: Any = lua54.LuaRuntime
        self._lua: Any = runtime_type(register_eval=False, register_builtins=False, unpack_returned_tuples=True)
        engine = self._lua.table_from(
            {
                "read_state": lambda view, name: self.to_lua(view[name]),
                "state_names": lambda view: self.to_lua(list(view)),
                "find_module": self._find_module,
                "log": lambda message: _logger.info("%s", message),
            }
        )
        prelude = files("axidev_osk.lua").joinpath("prelude.lua").read_text(encoding="utf-8")
        bridge = self._lua.execute(prelude, engine)
        self._describe = bridge["describe"]
        self._load = bridge["load"]
        self._mark_list = bridge["mark_list"]
        self._new_context = bridge["new_context"]
        self._new_state_view = bridge["new_state_view"]
        self._new_table = bridge["new_table"]
        self._null = bridge["null"]

    def run_file(self, path: Path) -> object:
        """Run the Lua file at ``path`` and return the value it returns, as plain data."""

        return self._run(_read_source(path), path.name)

    def require(self, module: str) -> Any:
        """The Lua value of a module, as a config's ``require`` gives it."""

        return self._protected(self._lua.globals()["require"], module)[0]

    def call(self, function: Any, *arguments: object) -> tuple[object, ...]:
        """Call a Lua function with engine values and return everything it returns, as plain data."""

        return tuple(self.to_engine(value) for value in self._protected(function, *map(self.to_lua, arguments)))

    def to_lua(self, value: object) -> Any:
        if type(value) in _SHARED_TYPES:
            return value
        if isinstance(value, StateView):
            return self._new_state_view(value)
        if isinstance(value, CallbackContext):
            return self._new_context(value, self.to_lua(value.state))
        if isinstance(value, Mapping):
            table = self._new_table()
            for key, item in value.items():
                if item is not None:
                    table[key] = self.to_lua(item)
            return table
        if isinstance(value, (list, tuple)):
            table = self._new_table()
            for index, item in enumerate(value, start=1):
                table[index] = self._null if item is None else self.to_lua(item)
            return self._mark_list(table)
        return value

    def to_engine(self, value: Any) -> object:
        """The engine's form of a Lua value; a state table stays a live ``StateView``."""

        if lua54.lua_type(value) == "table":
            kind, original = self._kind(value)
            if kind == "original":
                return original
        try:
            return self._plain(value, "")
        except RecursionError:
            raise LuaError("a table contains itself, or is nested too deeply") from None
        except UnicodeDecodeError as error:
            raise LuaError(f"a text is not UTF-8: {error}") from error

    def _plain(self, value: Any, path: str) -> object:
        if type(value) in _SHARED_TYPES:
            return value
        lua_type = lua54.lua_type(value)
        if lua_type is None:
            return value
        if lua_type == "function":
            return LuaFunction(self, value)
        if lua_type != "table":
            raise LuaError(f"{path or 'the value'} is a {lua_type}, which a config cannot hold")
        kind, original = self._kind(value)
        if kind == "null":
            return None
        if kind == "original":
            return original.to_data() if isinstance(original, StateView) else original
        items = list(value.items())
        if not items:
            return [] if kind == "list" else {}
        if all(isinstance(key, str) for key, _item in items):
            # Lua keeps no order, so names are sorted for the same config to always decode the same way.
            return {key: self._plain(item, f"{path}.{key}" if path else key) for key, item in sorted(items, key=_key)}
        if all(isinstance(key, int) and not isinstance(key, bool) and key > 0 for key, _item in items):
            found: list[object] = [None] * max(key for key, _item in items)
            for key, item in items:
                found[key - 1] = self._plain(item, f"{path}[{key}]")
            return found
        raise LuaError(f"{path or 'the table'} must be either a list or a map with string keys")

    def _kind(self, table: Any) -> tuple[str, Any]:
        described = self._describe(table)
        return described if isinstance(described, tuple) else (described, None)

    def _run(self, source: str, name: str) -> object:
        chunk = self._protected(self._load, source, name)[0]
        results = self.call(chunk)
        return results[0] if results else None

    def _protected(self, function: Callable[..., Any], *arguments: object) -> tuple[Any, ...]:
        """Call into Lua; an engine error raised below it comes out unchanged, a Lua one as ``LuaError``."""

        try:
            result = function(*arguments)
        except lua54.LuaError as error:
            # The whole traceback stays on the cause, which the log shows.
            message = str(error).partition("\nstack traceback:")[0]
            raise LuaError(message or "the code raised an error that is not a text") from error
        except UnicodeDecodeError as error:
            raise LuaError(f"a text is not UTF-8: {error}") from error
        if result is None:
            return ()
        return result if isinstance(result, tuple) else (result,)

    def _find_module(self, module: str) -> tuple[str | None, str]:
        if module in self._modules:
            path = self._modules[module]
            return _read_source(path), f"{path.parent.name}/{path.name}"
        relative = Path(*module.split("."))
        tried: list[str] = []
        for folder in self._folders:
            for candidate in (relative.with_name(f"{relative.name}.lua"), relative / "init.lua"):
                path = folder / candidate
                if path.is_file():
                    return _read_source(path), candidate.as_posix()
                tried.append(f"\n\tno file '{path}'")
        return None, "".join(tried)


def _read_source(path: Path) -> str:
    # Some Windows editors start a UTF-8 file with a byte order mark, which Lua refuses.
    return path.read_text(encoding="utf-8-sig")


def _key(item: tuple[str, object]) -> str:
    return item[0]
