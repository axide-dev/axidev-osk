"""The bundled Lua modules as Python objects, so tests build configs with them and write callbacks in Python.

A function takes its Lua arguments by position or by name. Named arguments its
Lua signature does not have go into its last argument, the table of options or
fields. ``None`` inside a map is ``axidev_osk.null``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from lupa import lua54

from axidev_osk.config_files import LIBRARY, MODULES
from axidev_osk.lua import LuaRuntime
from axidev_osk.lua.runtime import LuaFunction

_runtime = LuaRuntime((LIBRARY,), MODULES)
_helpers = _runtime._protected(
    _runtime._lua.execute,
    """
    local sources = setmetatable({}, { __mode = "k" })
    local helpers = {}
    function helpers.wrap(call, source)
        local function wrapped(...) return call(...) end
        sources[wrapped] = source
        return wrapped
    end
    function helpers.source(value) return sources[value] end
    function helpers.callable(value)
        local meta = getmetatable(value)
        return type(value) == "table" and meta and meta.__call or nil
    end
    function helpers.is_module(value)
        if type(value) ~= "table" then return false end
        for _, item in pairs(value) do
            if type(item) == "function" then return true end
        end
        return false
    end
    function helpers.parameters(value)
        local names = {}
        for index = 1, debug.getinfo(value, "u").nparams do
            names[index] = debug.getlocal(value, index)
        end
        return table.concat(names, " ")
    end
    return helpers
    """,
)[0]
_null = _runtime.require("axidev_osk")["null"]


def _into_lua(value: object) -> Any:
    if isinstance(value, LuaFunction):
        return value._function
    if isinstance(value, _Function):
        return value._value
    if isinstance(value, Mapping):
        table = _runtime._new_table()
        for key, item in value.items():
            table[key] = _null if item is None else _into_lua(item)
        return table
    if isinstance(value, (list, tuple)):
        table = _runtime._new_table()
        for index, item in enumerate(value, start=1):
            table[index] = _null if item is None else _into_lua(item)
        return _runtime._mark_list(table)
    if callable(value):
        function = value
        return _helpers["wrap"](lambda *arguments: _into_lua(function(*map(_runtime.to_engine, arguments))), value)
    return _runtime.to_lua(value)


def _from_lua(value: object) -> Any:
    """The engine's form of a Lua value, where a function written in Python is itself again."""

    def restore(found: object) -> Any:
        if isinstance(found, LuaFunction):
            return _helpers["source"](found._function) or found
        if isinstance(found, dict):
            return {key: restore(item) for key, item in found.items()}
        if isinstance(found, list):
            return [restore(item) for item in found]
        return found

    return restore(_runtime.to_engine(value))


class _Function:
    def __init__(self, value: Any) -> None:
        self._value = value
        function = _helpers["callable"](value)
        names = _helpers["parameters"](function or value).split()
        self._parameters = names[1:] if function else names

    def __call__(self, *positional: object, **named: object) -> Any:
        arguments: list[Any] = [None if item is None else _into_lua(item) for item in positional]
        arguments += [None] * (len(self._parameters) - len(arguments))
        others = _runtime._new_table()
        has_others = False
        for name, item in named.items():
            parameter = "repeats" if name == "repeat" else name
            if parameter in self._parameters:
                arguments[self._parameters.index(parameter)] = None if item is None else _into_lua(item)
            elif item is not None:
                others[name] = _into_lua(item)
                has_others = True
        if has_others:
            assert self._parameters[-1] in ("options", "fields"), f"no parameter for {', '.join(named)}"
            assert arguments[-1] is None, "options given both by position and by name"
            arguments[-1] = others
        results = _runtime._protected(self._value, *arguments)
        if len(results) > 1:
            return tuple(_from_lua(result) for result in results)
        return _from_lua(results[0]) if results else None


class _Module:
    """A Lua table of functions and values; assigning an attribute changes the table."""

    def __init__(self, table: Any) -> None:
        object.__setattr__(self, "_table", table)

    def __getattr__(self, name: str) -> Any:
        value = self._table[name]
        if value is None:
            raise AttributeError(name)
        return _view(value)

    def __setattr__(self, name: str, value: object) -> None:
        self._table[name] = _into_lua(value)


class _CallableModule(_Module):
    def __call__(self, *positional: object, **named: object) -> Any:
        return _Function(self._table)(*positional, **named)


def _view(value: Any) -> Any:
    if lua54.lua_type(value) == "function":
        return _Function(value)
    if _helpers["callable"](value) is not None:
        return _CallableModule(value)
    return _Module(value) if _helpers["is_module"](value) else _from_lua(value)


def lua_module(name: str) -> Any:
    """The bundled module ``name``; every call gives the same Lua table."""

    return _Module(_runtime.require(name))


axidev_osk = lua_module("axidev_osk")
default_config = lua_module("axidev_osk.default_config")
std = lua_module("axidev_osk.std")
context, controls, failures, keys, layouts, locator, prompts, themes, wheel, windows = (
    lua_module(f"axidev_osk.std.{name}")
    for name in ("context", "controls", "failures", "keys", "layouts", "locator", "prompts", "themes", "wheel", "windows")
)


def build_default_config() -> dict[str, Any]:
    return default_config.build_default_config()
