"""Values, state, errors, and modules as a Lua config and the engine exchange them."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest

from axidev_osk.config.variables import decode_state
from axidev_osk.lua import LuaError, LuaRuntime
from axidev_osk.runtime.functions import CallbackContext
from axidev_osk.runtime.state import ReadRecorder, StateTree


def _run(folder: Path, source: str) -> Any:
    path = folder / "config.lua"
    path.write_text(source, encoding="utf-8")
    return LuaRuntime((folder,)).run_file(path)


def _state(**values: Any) -> StateTree:
    tree = StateTree()
    tree.declare(
        decode_state(
            {
                "count": {"var": "integer", "default": 0},
                "keys": {"var": {"map": "boolean"}},
                "names": {"var": {"list": "string"}},
            },
            "state",
        ),
        "test",
    )
    for name, value in values.items():
        tree.set((name,), value)
    return tree


def _random_value(source: random.Random, depth: int = 0) -> Any:
    """Any value messages can carry, but no empty list or map, which Lua cannot tell apart, and no null in a map."""

    kinds = ["bool", "int", "float", "str"] + (["list", "map"] if depth < 4 else [])
    kind = source.choice(kinds)
    if kind == "bool":
        return source.random() < 0.5
    if kind == "int":
        return source.choice([0, -1, 2**63 - 1, -(2**63), source.randrange(-1000, 1000)])
    if kind == "float":
        return source.choice([0.0, 1.0, -2.5, 1e300, source.random()])
    if kind == "str":
        return source.choice(["", "é", "🙂", "a.b", "1", "line\nbreak", "\0"])
    items = [_random_value(source, depth + 1) for _ in range(source.randrange(1, 5))]
    if kind == "list":
        return [None, *items] if source.random() < 0.3 else items
    return {source.choice(["é", "1", "a b", "key"]) + str(index): item for index, item in enumerate(items)}


def _typed(value: Any) -> Any:
    """``value`` with the type of every number, since ``1 == 1.0 == True`` in Python."""

    if isinstance(value, list):
        return [_typed(item) for item in value]
    if isinstance(value, dict):
        return {key: _typed(item) for key, item in value.items()}
    return type(value), value


def test_a_message_comes_back_from_lua_as_it_went_in(tmp_path: Path) -> None:
    same = _run(tmp_path, "return function(value) return value end")
    rebuilt = _run(
        tmp_path,
        """
        local values = require("axidev_osk.values")
        local function copy(value)
            if type(value) ~= "table" or value == values.null then return value end
            local copied = {}
            for key, item in pairs(value) do copied[key] = copy(item) end
            return copied
        end
        return copy
        """,
    )
    source = random.Random(20)
    for _ in range(500):
        value = _random_value(source)
        assert _typed(same(value)) == _typed(value)
        assert _typed(rebuilt(value)) == _typed(value)


def test_an_empty_table_is_a_map_unless_marked_as_a_list(tmp_path: Path) -> None:
    found = _run(tmp_path, 'return { plain = {}, marked = require("axidev_osk.values").list({}) }')

    assert found == {"plain": {}, "marked": []}


def test_a_function_reads_live_state_and_the_engine_learns_which_paths(tmp_path: Path) -> None:
    fn = _run(
        tmp_path,
        """
        return function(ctx)
            local names = {}
            for name, down in pairs(ctx.state.keys) do names[#names + 1] = name .. tostring(down) end
            return { count = ctx.state.count, first = ctx.state.names[1], size = #ctx.state.keys, names = names }
        end
        """,
    )
    tree = _state(count=3, keys={".": True}, names=["a", "b"])
    recorder = ReadRecorder()

    assert fn(CallbackContext(tree.view(recorder)), {}) == {"count": 3, "first": "a", "size": 1, "names": [".true"]}
    assert recorder.paths >= {("count",), ("keys",), ("names",)}


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("return function(state)\n  state.count = 1\nend", "config.lua:2: State is read only"),
        ("return function(state)\n  return state.missing\nend", "missing"),
        ("return function()\n  local t = {}\n  return t.a.b\nend", "config.lua:3: attempt to index a nil value (field 'a')"),
        ("return function() return { a = { 1, 2, x = 3 } } end", "a must be either a list or a map with string keys"),
        ("return function() return { a = { io.stdout } } end", "a[1] is a userdata, which a config cannot hold"),
        ("return function() local t = {}; t.t = t; return t end", "a table contains itself"),
        ("return function() return '\\xff' end", "UTF-8"),
        ("return function() error({}) end", "an error that is not a text"),
    ],
)
def test_a_failing_function_says_what_went_wrong(tmp_path: Path, source: str, problem: str) -> None:
    fn = _run(tmp_path, source)

    with pytest.raises(Exception) as raised:
        fn(_state().view(None))

    assert problem in str(raised.value)
    assert "traceback" not in str(raised.value)


def test_a_mistake_in_the_file_names_its_line(tmp_path: Path) -> None:
    with pytest.raises(LuaError, match=r"^config\.lua:2: "):
        _run(tmp_path, "local a = 1\nlocal = 2")


def test_a_config_may_be_split_in_files_whatever_their_folder_is_called(tmp_path: Path) -> None:
    folder = tmp_path / "réglages 键盘"
    (folder / "themes").mkdir(parents=True)
    (folder / "colors.lua").write_bytes(b'\xef\xbb\xbfreturn { red = "#ff0000" }')
    (folder / "themes" / "init.lua").write_text('return { night = require("themes.night") }', encoding="utf-8")
    (folder / "themes" / "night.lua").write_text('return require("colors").red', encoding="utf-8")

    assert _run(folder, 'return require("themes")') == {"night": "#ff0000"}
    with pytest.raises(LuaError, match="module 'gone' not found"):
        _run(folder, 'return require("gone")')


def test_print_goes_to_the_log_and_not_to_the_output(tmp_path: Path, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO"):
        _run(tmp_path, 'print("hello", 1, nil)')

    assert "hello\t1\tnil" in caplog.messages
    assert capfd.readouterr().out == ""


def test_lua_code_cannot_reach_python(tmp_path: Path) -> None:
    assert _run(tmp_path, "return python == nil and package.loaded.python == nil") is True
