"""Engine actions, observation events, and the handlers that record observations.

Observations arrive as events. The handlers here copy them into runtime-owned
state (``input.*``, ``keyboard.*``, ``windows.*``, ``nodes.*``) before profile callbacks
for the same event run, so profiles always read up-to-date state.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Protocol

from ..config.variables import ListOf, MapOf, Record, Scalar, StatePath, Variable, record_default
from ..messages import MESSAGE_FORMATS, DataMap, DataValue, MessageResult, RuntimeAction, RuntimeEvent
from .decoding import (
    bool_value,
    decode_empty,
    int_value,
    map_value,
    non_empty_string_value,
    optional_string_value,
    require_keys,
    string_list_value,
    string_value,
    validated_action,
    validated_event,
)
from .dispatcher import Dispatcher
from .event_fields import profile_node, profile_window, samples
from .profile_runtime import ProfileRuntime

_profile_logger = logging.getLogger("axidev_osk.profile")

INPUT_KEY = "input.key"
KEYBOARD_STATUS_CHANGED = "keyboard.status_changed"
KEYBOARD_PERMISSION_REQUIRED = "keyboard.permission_required"
KEYBOARD_RESET = "keyboard.reset"
PROCESS_EXITED = "process.exited"
PROCESS_RECEIVED = "process.received"
STDIO_RECEIVED = "stdio.received"
STDIO_CLOSED = "stdio.closed"
WINDOW_STATE_CHANGED = "window.state_changed"
DISPLAY_CONFIGURATION_CHANGED = "display.configuration_changed"
NODE_GEOMETRY_CHANGED = "node.geometry_changed"
SYSTEM_THEME_CHANGED = "system.theme_changed"

KEYBOARD_DOWN = "keyboard.down"
KEYBOARD_UP = "keyboard.up"
KEYBOARD_TAP = "keyboard.tap"
KEYBOARD_TYPE_TEXT = "keyboard.type_text"
PROCESS_SPAWN = "process.spawn"
PROCESS_SEND = "process.send"
PROCESS_STOP = "process.stop"
STDIO_SEND = "stdio.send"
LOG_INFO = "log.info"
LOG_WARN = "log.warn"
LOG_ERROR = "log.error"

_LOCKS = ("capslock", "numlock")

_SYSTEM_COLORS: dict[str, DataValue] = {
    "window": "#efefef",
    "base": "#ffffff",
    "alternate_base": "#f7f7f7",
    "window_text": "#000000",
    "text": "#000000",
    "button": "#efefef",
    "button_text": "#000000",
    "highlight": "#308cc6",
    "highlighted_text": "#ffffff",
    "placeholder_text": "#808080",
}
"""The system's colors until the app reads the real ones, so a theme made from them decodes before it starts."""


def _boolean(default: bool = False) -> Variable:
    return Variable(Scalar("boolean"), default)


def _integer() -> Variable:
    return Variable(Scalar("integer"), 0)


def _string(default: str = "") -> Variable:
    return Variable(Scalar("string"), default)


def _record(**fields: Variable) -> Variable:
    record = Record(fields)
    return Variable(record, record_default(record))


def running_profile(profiles: Sequence[str], profile: str, context: Sequence[str] = ()) -> dict[StatePath, DataValue]:
    """What the engine records when a profile starts: every profile's ID, the one now running, and the launch context."""

    return {("app", "profiles"): list(profiles), ("app", "profile"): profile, ("app", "context"): list(context)}


# Variables the engine writes from observations; profiles read them but cannot set them. A value a
# binding can set, such as a window's opacity, has no setter action and no copy here: the variable
# its binding reads is its only source.
OBSERVED_VARIABLES: dict[StatePath, Variable] = {
    ("input", "keys"): Variable(MapOf(Scalar("boolean")), {}),
    ("input", "locks"): _record(**{lock: _boolean() for lock in _LOCKS}),
    ("keyboard",): _record(
        ready=_boolean(),
        status=_string(),
        needs_permission_setup=_boolean(),
        permission_setup_text=_string(),
    ),
    ("system",): _record(
        style=_string("Fusion"),
        styles=Variable(ListOf(Scalar("string")), ["Fusion"]),
        palette=_record(**{role: _string(str(color)) for role, color in _SYSTEM_COLORS.items()}),
    ),
    ("app",): _record(
        profile=_string(),
        profiles=Variable(ListOf(Scalar("string")), []),
        context=Variable(ListOf(Scalar("string")), []),
    ),
    ("windows",): Variable(
        MapOf(
            Record(
                {
                    "visible": _boolean(),
                    "minimized": _boolean(),
                    "position": _record(x=_integer(), y=_integer()),
                    "size": _record(width=_integer(), height=_integer()),
                    "content_size": _record(width=_integer(), height=_integer()),
                }
            )
        ),
        {},
    ),
    ("screens",): Variable(
        ListOf(
            Record(
                {
                    "name": _string(),
                    "primary": _boolean(),
                    "x": _integer(),
                    "y": _integer(),
                    "width": _integer(),
                    "height": _integer(),
                    "available": _record(x=_integer(), y=_integer(), width=_integer(), height=_integer()),
                }
            )
        ),
        [],
    ),
    ("nodes",): Variable(
        MapOf(
            Record(
                {
                    "position": _record(x=_integer(), y=_integer()),
                    "size": _record(width=_integer(), height=_integer()),
                }
            )
        ),
        {},
    ),
}
"""What the engine observes: keys and locks, keyboard output status, the system's look, the running and available profiles, each built
window, and each node built with ``report_geometry``."""


@dataclass(frozen=True, slots=True)
class InputKeyArguments:
    key: str = samples("A")
    text: str | None = samples("a")
    modifiers: tuple[str, ...] = samples([])
    pressed: bool = samples(False, True)


@dataclass(frozen=True, slots=True)
class KeyboardStatusArguments:
    ready: bool = samples(False, True)
    status: str = samples("")
    needs_permission_setup: bool = samples(False, True)
    permission_setup_text: str = samples("")


@dataclass(frozen=True, slots=True)
class ProcessExitedArguments:
    tag: str = samples("example")
    code: int = samples(0)
    error: str | None = samples("example error")


@dataclass(frozen=True, slots=True)
class ProcessMessageArguments:
    """One message from or to a program started with ``stdio``."""

    tag: str = samples("example")
    message: DataValue = samples("example", {"example": 1})


@dataclass(frozen=True, slots=True)
class StdioMessageArguments:
    message: DataValue = samples("example", {"example": 1})


@dataclass(frozen=True, slots=True)
class WindowStateArguments:
    window_id: str = profile_window(key="window")
    visible: bool = samples(False, True)
    minimized: bool = samples(False, True)
    x: int = samples(0)
    y: int = samples(0)
    width: int = samples(100)
    height: int = samples(100)
    content_width: int = samples(100)
    content_height: int = samples(100)


@dataclass(frozen=True, slots=True)
class DisplayConfigurationArguments:
    """Every connected screen, as ``display_configuration_changed`` describes it."""

    screens: tuple[DataMap, ...] = samples(
        [],
        [
            {
                "name": "screen",
                "primary": True,
                "x": 0,
                "y": 0,
                "width": 1920,
                "height": 1080,
                "available": {"x": 0, "y": 0, "width": 1920, "height": 1040},
            }
        ],
    )


@dataclass(frozen=True, slots=True)
class NodeGeometryArguments:
    node: str = profile_node()
    x: int = samples(0)
    y: int = samples(0)
    width: int = samples(100)
    height: int = samples(100)


@dataclass(frozen=True, slots=True)
class SystemThemeArguments:
    """The system's Qt style, every installed style, and the system's colors by palette role."""

    style: str = samples("Fusion")
    styles: tuple[str, ...] = samples(["Fusion"])
    palette: DataMap = samples(_SYSTEM_COLORS)


@dataclass(frozen=True, slots=True)
class KeyboardDownArguments:
    key: str
    mods: tuple[str, ...]
    repeat: bool


@dataclass(frozen=True, slots=True)
class KeyboardKeyArguments:
    key: str


@dataclass(frozen=True, slots=True)
class KeyboardTapArguments:
    key: str
    mods: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TextArguments:
    text: str


@dataclass(frozen=True, slots=True)
class ProcessSpawnArguments:
    argv: tuple[str, ...]
    tag: str
    detached: bool
    stdio: str | None


@dataclass(frozen=True, slots=True)
class ProcessStopArguments:
    tag: str


@dataclass(frozen=True, slots=True)
class LogArguments:
    message: str


class KeyboardEffects(Protocol):
    def press(self, key: str, mods: tuple[str, ...], repeat: bool) -> None: ...

    def release(self, key: str) -> None: ...

    def tap(self, key: str, mods: tuple[str, ...]) -> None: ...

    def type_text(self, text: str) -> None: ...


class ProcessEffects(Protocol):
    def spawn(self, argv: tuple[str, ...], tag: str, detached: bool, stdio: str | None) -> None: ...

    def send(self, tag: str, message: DataValue) -> None: ...

    def terminate(self, tag: str) -> None: ...

    def end_conversations(self) -> None: ...


class StdioEffects(Protocol):
    def send(self, message: DataValue) -> None: ...


def input_key(key: str, text: str | None, modifiers: tuple[str, ...], pressed: bool) -> RuntimeEvent:
    return validated_event(
        INPUT_KEY,
        {"key": key, "text": text, "modifiers": list(modifiers), "pressed": pressed},
        decode_input_key,
    )


def keyboard_status_changed(
    ready: bool,
    status: str,
    needs_permission_setup: bool,
    permission_setup_text: str,
) -> RuntimeEvent:
    return validated_event(
        KEYBOARD_STATUS_CHANGED,
        {
            "ready": ready,
            "status": status,
            "needs_permission_setup": needs_permission_setup,
            "permission_setup_text": permission_setup_text,
        },
        decode_keyboard_status,
    )


def keyboard_permission_required() -> RuntimeEvent:
    return validated_event(KEYBOARD_PERMISSION_REQUIRED, {}, decode_empty)


def keyboard_reset() -> RuntimeEvent:
    return validated_event(KEYBOARD_RESET, {}, decode_empty)


def process_exited(tag: str, code: int, error: str | None = None) -> RuntimeEvent:
    """``error`` is left out when the program ran, as Lua leaves out ``nil``."""

    arguments: DataMap = {"tag": tag, "code": code}
    if error is not None:
        arguments["error"] = error
    return validated_event(PROCESS_EXITED, arguments, decode_process_exited)


def process_received(tag: str, message: DataValue) -> RuntimeEvent:
    return validated_event(PROCESS_RECEIVED, {"tag": tag, "message": message}, decode_process_message)


def stdio_received(message: DataValue) -> RuntimeEvent:
    return validated_event(STDIO_RECEIVED, {"message": message}, decode_stdio_message)


def stdio_closed() -> RuntimeEvent:
    return validated_event(STDIO_CLOSED, {}, decode_empty)


def window_state_changed(
    window_id: str,
    *,
    visible: bool,
    minimized: bool,
    x: int,
    y: int,
    width: int,
    height: int,
    content_width: int,
    content_height: int,
) -> RuntimeEvent:
    """Report what a window looks like on screen; ``x`` and ``y`` are its top-left corner in screen coordinates.

    ``content_width`` and ``content_height`` are the smallest size that holds
    its content, the size ``fit_content`` keeps it at.
    """

    return validated_event(
        WINDOW_STATE_CHANGED,
        {
            "window": window_id,
            "visible": visible,
            "minimized": minimized,
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "content_width": content_width,
            "content_height": content_height,
        },
        decode_window_state,
    )


def keyboard_down(key: str, mods: tuple[str, ...] = (), repeat: bool = True) -> RuntimeAction:
    return validated_action(KEYBOARD_DOWN, {"key": key, "mods": list(mods), "repeat": repeat}, decode_keyboard_down)


def decode_input_key(arguments: DataMap) -> InputKeyArguments:
    require_keys(arguments, ("key", "text", "modifiers", "pressed"))
    return InputKeyArguments(
        key=non_empty_string_value(arguments, "key"),
        text=optional_string_value(arguments, "text"),
        modifiers=string_list_value(arguments, "modifiers"),
        pressed=bool_value(arguments, "pressed"),
    )


def decode_keyboard_status(arguments: DataMap) -> KeyboardStatusArguments:
    require_keys(arguments, ("ready", "status", "needs_permission_setup", "permission_setup_text"))
    return KeyboardStatusArguments(
        ready=bool_value(arguments, "ready"),
        status=string_value(arguments, "status"),
        needs_permission_setup=bool_value(arguments, "needs_permission_setup"),
        permission_setup_text=string_value(arguments, "permission_setup_text"),
    )


def decode_process_exited(arguments: DataMap) -> ProcessExitedArguments:
    require_keys(arguments, ("tag", "code"), optional=("error",))
    return ProcessExitedArguments(
        tag=string_value(arguments, "tag"),
        code=int_value(arguments, "code"),
        error=optional_string_value(arguments, "error") if "error" in arguments else None,
    )


def decode_process_message(arguments: DataMap) -> ProcessMessageArguments:
    require_keys(arguments, ("tag", "message"))
    return ProcessMessageArguments(tag=string_value(arguments, "tag"), message=arguments["message"])


def decode_process_stop(arguments: DataMap) -> ProcessStopArguments:
    require_keys(arguments, ("tag",))
    return ProcessStopArguments(tag=string_value(arguments, "tag"))


def decode_stdio_message(arguments: DataMap) -> StdioMessageArguments:
    require_keys(arguments, ("message",))
    return StdioMessageArguments(message=arguments["message"])


def decode_window_state(arguments: DataMap) -> WindowStateArguments:
    require_keys(arguments, ("window", "visible", "minimized", "x", "y", "width", "height", "content_width", "content_height"))
    return WindowStateArguments(
        window_id=non_empty_string_value(arguments, "window"),
        visible=bool_value(arguments, "visible"),
        minimized=bool_value(arguments, "minimized"),
        x=int_value(arguments, "x"),
        y=int_value(arguments, "y"),
        width=int_value(arguments, "width"),
        height=int_value(arguments, "height"),
        content_width=int_value(arguments, "content_width"),
        content_height=int_value(arguments, "content_height"),
    )


def display_configuration_changed(screens: Sequence[DataMap]) -> RuntimeEvent:
    """Report the connected screens once Qt has finished changing them.

    Each screen is ``{name, primary, x, y, width, height, available}`` in
    screen coordinates, where ``available`` is the ``{x, y, width, height}``
    that panels and docks leave free.
    """

    return validated_event(
        DISPLAY_CONFIGURATION_CHANGED, {"screens": [dict(screen) for screen in screens]}, decode_display_configuration
    )


def decode_display_configuration(arguments: DataMap) -> DisplayConfigurationArguments:
    require_keys(arguments, ("screens",))
    screens = arguments["screens"]
    if not isinstance(screens, list):
        raise ValueError("screens must be a list")
    return DisplayConfigurationArguments(screens=tuple(_decode_screen(screen) for screen in screens))


def _decode_screen(screen: object) -> DataMap:
    if not isinstance(screen, dict):
        raise ValueError("each screen must be a map")
    require_keys(screen, ("name", "primary", "x", "y", "width", "height", "available"))
    available = map_value(screen, "available")
    require_keys(available, ("x", "y", "width", "height"))
    area = ("x", "y", "width", "height")
    return {
        "name": string_value(screen, "name"),
        "primary": bool_value(screen, "primary"),
        **{key: int_value(screen, key) for key in area},
        "available": {key: int_value(available, key) for key in area},
    }


def node_geometry_changed(node_id: str, x: int, y: int, width: int, height: int) -> RuntimeEvent:
    """Report where a node built with ``report_geometry`` now is: ``x`` and ``y`` are its top-left corner
    in its window's content, in pixels."""

    arguments = {"node": node_id, "x": x, "y": y, "width": width, "height": height}
    return validated_event(NODE_GEOMETRY_CHANGED, arguments, decode_node_geometry)


def decode_node_geometry(arguments: DataMap) -> NodeGeometryArguments:
    require_keys(arguments, ("node", "x", "y", "width", "height"))
    return NodeGeometryArguments(
        node=non_empty_string_value(arguments, "node"),
        x=int_value(arguments, "x"),
        y=int_value(arguments, "y"),
        width=int_value(arguments, "width"),
        height=int_value(arguments, "height"),
    )


def system_theme_changed(style: str, styles: Sequence[str], palette: Mapping[str, str]) -> RuntimeEvent:
    return validated_event(
        SYSTEM_THEME_CHANGED, {"style": style, "styles": list(styles), "palette": dict(palette)}, decode_system_theme
    )


def decode_system_theme(arguments: DataMap) -> SystemThemeArguments:
    require_keys(arguments, ("style", "styles", "palette"))
    palette = map_value(arguments, "palette")
    require_keys(palette, tuple(_SYSTEM_COLORS))
    return SystemThemeArguments(
        style=string_value(arguments, "style"), styles=string_list_value(arguments, "styles"), palette=palette
    )


def decode_keyboard_down(arguments: DataMap) -> KeyboardDownArguments:
    require_keys(arguments, ("key",), optional=("mods", "repeat"))
    return KeyboardDownArguments(
        key=non_empty_string_value(arguments, "key"),
        mods=string_list_value(arguments, "mods") if "mods" in arguments else (),
        repeat=bool_value(arguments, "repeat") if "repeat" in arguments else True,
    )


def decode_keyboard_key(arguments: DataMap) -> KeyboardKeyArguments:
    require_keys(arguments, ("key",))
    return KeyboardKeyArguments(key=non_empty_string_value(arguments, "key"))


def decode_keyboard_tap(arguments: DataMap) -> KeyboardTapArguments:
    require_keys(arguments, ("key",), optional=("mods",))
    return KeyboardTapArguments(
        key=non_empty_string_value(arguments, "key"),
        mods=string_list_value(arguments, "mods") if "mods" in arguments else (),
    )


def decode_text(arguments: DataMap) -> TextArguments:
    require_keys(arguments, ("text",))
    return TextArguments(text=string_value(arguments, "text"))


def decode_process_spawn(arguments: DataMap) -> ProcessSpawnArguments:
    require_keys(arguments, ("argv", "tag"), optional=("detached", "stdio"))
    argv = string_list_value(arguments, "argv")
    if not argv or not argv[0]:
        raise ValueError("Argument 'argv' must start with a program name")
    detached = bool_value(arguments, "detached") if "detached" in arguments else False
    stdio = string_value(arguments, "stdio") if "stdio" in arguments else None
    if stdio is not None and stdio not in MESSAGE_FORMATS:
        raise ValueError(f"Argument 'stdio' must be one of {', '.join(sorted(MESSAGE_FORMATS))}")
    if stdio is not None and detached:
        raise ValueError("A detached process cannot exchange messages over stdio")
    return ProcessSpawnArguments(argv=argv, tag=string_value(arguments, "tag"), detached=detached, stdio=stdio)


def decode_log(arguments: DataMap) -> LogArguments:
    require_keys(arguments, ("message",))
    return LogArguments(message=string_value(arguments, "message"))


def register_engine_events(dispatcher: Dispatcher) -> None:
    dispatcher.register_event(INPUT_KEY, decode_input_key)
    dispatcher.register_event(KEYBOARD_STATUS_CHANGED, decode_keyboard_status)
    dispatcher.register_event(KEYBOARD_PERMISSION_REQUIRED, decode_empty)
    dispatcher.register_event(KEYBOARD_RESET, decode_empty)
    dispatcher.register_event(PROCESS_EXITED, decode_process_exited)
    dispatcher.register_event(PROCESS_RECEIVED, decode_process_message)
    dispatcher.register_event(STDIO_RECEIVED, decode_stdio_message)
    dispatcher.register_event(STDIO_CLOSED, decode_empty)
    dispatcher.register_event(WINDOW_STATE_CHANGED, decode_window_state)
    dispatcher.register_event(DISPLAY_CONFIGURATION_CHANGED, decode_display_configuration)
    dispatcher.register_event(NODE_GEOMETRY_CHANGED, decode_node_geometry)
    dispatcher.register_event(SYSTEM_THEME_CHANGED, decode_system_theme)


def install_engine_handlers(
    dispatcher: Dispatcher,
    *,
    profile_runtime: ProfileRuntime,
    keyboard: KeyboardEffects,
    processes: ProcessEffects,
    stdio: StdioEffects | None = None,
) -> None:
    """Declare the observed variables, then register engine actions and the handlers that record state.

    Call this before a profile starts so observation handlers run before
    profile callbacks for the same event.
    """

    profile_runtime.declare_observed(OBSERVED_VARIABLES)

    def record_input_key(event: InputKeyArguments) -> MessageResult:
        messages = profile_runtime.set_observed(("input", "keys", event.key), event.pressed)
        active = {name.lower() for name in event.modifiers}
        for lock in _LOCKS:
            messages.extend(profile_runtime.set_observed(("input", "locks", lock), lock in active))
        return messages

    def record_keyboard_status(event: KeyboardStatusArguments) -> MessageResult:
        messages: MessageResult = []
        for name, value in asdict(event).items():
            messages.extend(profile_runtime.set_observed(("keyboard", name), value))
        return messages

    def record_window_state(event: WindowStateArguments) -> MessageResult:
        observed: dict[str, DataValue] = {
            "visible": event.visible,
            "minimized": event.minimized,
            "position": {"x": event.x, "y": event.y},
            "size": {"width": event.width, "height": event.height},
            "content_size": {"width": event.content_width, "height": event.content_height},
        }
        messages: MessageResult = []
        for name, value in observed.items():
            messages.extend(profile_runtime.set_observed(("windows", event.window_id, name), value))
        return messages

    def record_screens(event: DisplayConfigurationArguments) -> MessageResult:
        return profile_runtime.set_observed(("screens",), list(event.screens))

    def record_system_theme(event: SystemThemeArguments) -> MessageResult:
        look: DataMap = {"style": event.style, "styles": list(event.styles), "palette": event.palette}
        return profile_runtime.set_observed(("system",), look)

    def record_node_geometry(event: NodeGeometryArguments) -> MessageResult:
        messages = profile_runtime.set_observed(("nodes", event.node, "position"), {"x": event.x, "y": event.y})
        size: dict[str, DataValue] = {"width": event.width, "height": event.height}
        messages.extend(profile_runtime.set_observed(("nodes", event.node, "size"), size))
        return messages

    def press(arguments: KeyboardDownArguments) -> MessageResult:
        keyboard.press(arguments.key, arguments.mods, arguments.repeat)
        return []

    def release(arguments: KeyboardKeyArguments) -> MessageResult:
        keyboard.release(arguments.key)
        return []

    def tap(arguments: KeyboardTapArguments) -> MessageResult:
        keyboard.tap(arguments.key, arguments.mods)
        return []

    def type_text(arguments: TextArguments) -> MessageResult:
        keyboard.type_text(arguments.text)
        return []

    def spawn(arguments: ProcessSpawnArguments) -> MessageResult:
        processes.spawn(arguments.argv, arguments.tag, arguments.detached, arguments.stdio)
        return []

    def send_to_process(arguments: ProcessMessageArguments) -> MessageResult:
        processes.send(arguments.tag, arguments.message)
        return []

    def stop_process(arguments: ProcessStopArguments) -> MessageResult:
        processes.terminate(arguments.tag)
        return []

    def send_to_stdio(arguments: StdioMessageArguments) -> MessageResult:
        if stdio is None:
            raise ValueError("This app has no stdio service")
        stdio.send(arguments.message)
        return []

    def log_at(level: int) -> "Callable[[LogArguments], MessageResult]":
        def log(arguments: LogArguments) -> MessageResult:
            _profile_logger.log(level, "%s", arguments.message)
            return []

        return log

    dispatcher.add_event_handler(INPUT_KEY, record_input_key)
    dispatcher.add_event_handler(KEYBOARD_STATUS_CHANGED, record_keyboard_status)
    dispatcher.add_event_handler(WINDOW_STATE_CHANGED, record_window_state)
    dispatcher.add_event_handler(NODE_GEOMETRY_CHANGED, record_node_geometry)
    dispatcher.add_event_handler(DISPLAY_CONFIGURATION_CHANGED, record_screens)
    dispatcher.add_event_handler(SYSTEM_THEME_CHANGED, record_system_theme)
    dispatcher.register_action(KEYBOARD_DOWN, decode_keyboard_down, press)
    dispatcher.register_action(KEYBOARD_UP, decode_keyboard_key, release)
    dispatcher.register_action(KEYBOARD_TAP, decode_keyboard_tap, tap)
    dispatcher.register_action(KEYBOARD_TYPE_TEXT, decode_text, type_text)
    dispatcher.register_action(PROCESS_SPAWN, decode_process_spawn, spawn)
    dispatcher.register_action(PROCESS_SEND, decode_process_message, send_to_process)
    dispatcher.register_action(PROCESS_STOP, decode_process_stop, stop_process)
    dispatcher.register_action(STDIO_SEND, decode_stdio_message, send_to_stdio)
    dispatcher.register_action(LOG_INFO, decode_log, log_at(logging.INFO))
    dispatcher.register_action(LOG_WARN, decode_log, log_at(logging.WARNING))
    dispatcher.register_action(LOG_ERROR, decode_log, log_at(logging.ERROR))
