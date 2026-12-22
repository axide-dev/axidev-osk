Written by inayayousfi, typed by gpt-5.6-sol running in OpenCode and by Claude Opus 5.5 running in Claude Code.
Every call here is inayayousfi's, and no agent acted on its own.

# AGENTS.md

This file is a map of the codebase for coding agents and humans: where things belong and which rules hold everywhere. What a module does is written in its docstrings, not here.

## Intent

Axidev OSK is an engine for on-screen input surfaces, and this codebase is the engine. The engine is a set of services that talk only through one queue and its dispatcher: events report what happened, actions request an effect, and no service calls another directly. Follow this strictly. It keeps every part replaceable, which is what lets this accessibility tool be customized as far as possible, and it keeps platform-specific details inside the services, out of every profile.

Every interaction reaches the profile. The widget, attachment, or service that sees one reports it as an event carrying everything it observed, such as which mouse button pressed a key, how far a title bar was dragged, or where a dwell came to rest, and decides nothing about what it means. The profile decides, usually through the standard library's defaults, and asks for effects with actions, so any interaction can be given another meaning, or none, without changing the engine.

The keyboard you see when you start it is not built into the engine: it is the default profile, an ordinary configuration. Anything a profile can express with the engine's building blocks must be possible without changing the engine.

Configs are written in Lua 5.4. `src/axidev_osk/lua_library/` holds the `axidev_osk` helpers and the standard library, which any config may use, and `src/axidev_osk/default_config/` holds the bundled config. The engine must not depend on any of them, so `config_files.py` loads the bundled config from there the way it loads a user's. Only `config_files.py`, which finds the files, and `lua/`, which runs them, handle Lua. The rest of the engine receives plain data and functions.

## The Three Layers

- The engine is everything under `src/axidev_osk/` except `lua_library/` and `default_config/`. It owns windows, widgets, the message queue, central state, platform integration, keyboard output, and process lifecycle. It knows no layout, no key behavior, and no profile policy.
- The standard library, `lua_library/axidev_osk/std/`, holds keyboard conventions built only from the `axidev_osk` builders and actions. It is ordinary profile code that ships with the engine.
- A config is a root config map that holds one or more profiles. The bundled one is `default_config/config.lua`, and `tests/test_default_config.py` holds its keyboard to the expected measurements.

When you add something, ask whether a profile author should be able to change it. If yes, it belongs in a profile or in the standard library, not in the engine. Add to the engine only what a profile cannot build from the existing events, actions, and options, and add it in its most general form: an event that reports, an action that causes one effect, or an option with a default.

A feature starts in a profile. One that most profiles need is promoted to the standard library, which may be opinionated. One that needs speed, native access, or a platform detail only the engine can hide is promoted to an engine built-in, such as dwell, hot corners, or window anchors. A promotion only adds: every built-in can be turned off, and the engine still reports the raw interactions it is built from, so a profile can replace it with its own. A built-in states in its code the platform or performance reason that keeps it in the engine.

## Rules

- A profile is plain data (maps, lists, strings, numbers, booleans, `None`) plus functions, the values Lua tables and functions produce once `lua/` has converted them. A key set to `None` counts as absent, as a Lua table has no key set to `nil`. An empty Lua table may be a list or a map, so a decoder that expects a list reads it with `as_list`.
- The `axidev_osk` helpers only build those maps. The engine decodes them in `config/profile.py`, rejects unknown keys with the full config path, and checks every profile of the root config, not only the active one.
- A binding is `fn(state) -> value`, accepted in place of any value field. Fixed fields (IDs, kinds, references, children, placement such as grid cells, `show_on_start`, `keep_position`, `overlay`, `chrome`) stay plain values and reject a function. Placement a kind reads in `decode_live_placement`, such as a canvas child's `shape` and `anchor`, is a value and may be a binding.
- A callback is `fn(ctx, event) -> [actions]`. It reads `ctx.state`, receives the event as plain data, and returns actions as plain maps. It never touches widgets, services, or backends.
- Functions live in the function registry; messages carry only their IDs.
- Everything that crosses a subsystem boundary goes through the one queue in `runtime/dispatcher.py`. Events report what happened; actions request an effect. Both carry a lowercase dot-separated name and native data only, never Qt objects, backend objects, callables, or dataclass instances.
- Every message name is registered with a decoder before use. A handler returns follow-up messages instead of calling another subsystem directly.
- Handlers run only on the dispatcher's owner thread. Other threads, and Qt event handlers, hand what they observe to `dispatcher.post`.
- A failure is reported, not raised through the queue: a failing action becomes `action.failed`, a failing callback or binding becomes `callback.failed`, and the queue continues.
- Durable state lives in the declared variables of `runtime/state.py`. A variable is declared where its lifetime belongs: the root config's `state` for values every profile shares, a profile's `state` for values that reset when it starts, `std` modules' `STATE` for library values, and `OBSERVED_VARIABLES` for what the engine observes. A variable declared `saved` keeps its value on disk and starts from it instead of its default. Profiles read observed variables but never set them.
- Widgets render state and are never its source of truth. Only momentary visual details, such as a pressed look, stay in Qt.
- The engine fixes nothing about how something looks or behaves that a user may need to change, because each user needs different values: colors, fonts, sizes, timings, and visible text come from a profile's `theme` or stylesheet, or from an option with a default.
- Buttons never take keyboard focus: an on-screen keyboard must not steal typing from the target app.
- The engine promises profiles only what it can keep on every platform. Where a platform cannot honor a building block, the block says so instead of behaving differently: an attachment whose service is missing raises `AttachmentUnavailable`, and the engine draws window chrome only where the window is frameless, because on Windows the system frame stays.
- Only the code that assembles the engine (`runtime/engine.py`, `runtime/application.py`, and the action handlers they register) calls services directly, to start, stop, and reset them and to carry out actions.
- An observation that fires often is reported only for nodes that opt in through a fixed field: pointer presses and drags (`reports_pointer`), hovering (`reports_hover`), wheel turns (`reports_wheel`), and where the node sits in its window (`report_geometry`).
- A widget property the engine sets is listed in `widget_properties.py`, which both sets and reserves it; a profile style cannot set it.
- Profile switching, quit sequencing, the lock-screen panel, and display recovery stay in the engine's lifecycle code; profiles only request them through actions.

## Where Things Live

- `runtime/dispatcher.py`: the queue and `action.failed`.
- `runtime/profile_runtime.py`: state actions, `state.changed`, `callback.failed`, and binding tracking.
- `runtime/engine_messages.py`: messages the engine handles itself: keyboard, processes, stdio, logging, and observations.
- `runtime/timers.py`: timers profiles start and cancel.
- `runtime/app_messages.py`: messages the application runtime handles or sends, and `APP_ACTION_DECODERS`, the one table of its action decoders.
- `runtime/names.py`: the fixed names events use for screen corners and mouse buttons, free of Qt.
- `runtime/application.py`: startup, the running profile, and shutdown. `runtime/event_handlers.py`: the window actions and the Wayland title-bar drag.
- `nodes/`: node kinds and their events. `attachments/`: attachment kinds.
- `windows/`: building windows, their chrome, and dwell. `components/`: the widgets nodes build.
- `services/`, `platform/`, and `hot_corner/`: platform integration behind the queue. `application/`: quit sequencing and Linux permission setup.
- `config/`: decoding of root configs and state declarations.
- `config_check/` and `cli/check.py`: `axidev-osk check`.
- `lua/`: the Lua state, and the conversion of values between it and the engine. `config_files.py`: where configs are looked for, and which one runs.
- `lua_library/`: the `axidev_osk` helpers and the standard library. `default_config/`: the bundled config.

## How To Add Things

A node kind. Register a `NodeKind` in `nodes/kinds.py` with its build and apply functions and its callback fields mapped to event names. Read bindable values in `decode_options`, fixed fields in `decode_structure`, the fields its children are placed with in `decode_child_placement`, child placement that may follow state in `decode_live_placement`, and checks against its children in `check_options`. The builder emits events through `builder.emit` and never decides what a press means; an event whose record carries more than `node`, such as `button.pressed` with its mouse button, gets its decoder in `event_decoders`. Add the `axidev_osk` builder and a test next to `tests/test_nodes.py`.

An attachment. Add its options record, with its defaults, and its decoder in `attachments/__init__.py`, and register it in `register_builtin_attachments` with its `attach` step. Its options are values a profile may bind, so it owns no state and needs no setter action. Set its `limit` when at most one fits a window or a profile. Add the `axidev_osk` builder and a test in `tests/test_attachments.py`.

An action or event. Write an arguments record, a decoder, and a constructor where Python code sends it, and register the name where the owning subsystem registers its messages. An action the application handles also goes in `APP_ACTION_DECODERS`. An event's record marks the values each field takes (`runtime/event_fields.py`), so `axidev-osk check` can call handlers with them. An event that reports an observation writes its observed variables with `set_observed`. Add the `axidev_osk` action builder if profiles should send it.

A standard-library helper. Write it in `lua_library/axidev_osk/std/` using only `axidev_osk` builders and actions. Take an `opts` map and merge it last with `axidev_osk.merge`, so any field can be overridden. Put the arguments a caller names in one last `options` table and read it with `tables.options`, which rejects a name the helper does not take and a required one left out. Declare library state in the module's `STATE`; react to events through `std.with_handlers`. Test it in `tests/test_std_library.py`.

A layout. Write a table from `std.board` positions to `std.layouts` entries, each sending a literal key name, and add it to the layouts the profile passes to `keys.at` and `wheel.wheel`.

A profile change. Edit `default_config/config.lua`. If you change the default keyboard on purpose, update the expected data in `tests/test_default_config.py` in the same change and say so in the PR.

## Avoid

- A widget, attachment, or service deciding what an interaction means, such as moving a window on a drag or treating a right click as a left one, instead of reporting it.
- Layout, legend, latch, or prompt logic anywhere outside `lua_library/` or a config.
- Services, widgets, or backends calling each other directly when a message can carry the request.
- Lua values outside `lua/`, such as a Lua table kept by the engine.
- Callables, Qt objects, or dataclass instances inside queue messages or profile state.
- Engine code that assumes one window, one keyboard, or one profile.
- Shared runtime state hidden in a reusable widget, layout, or closure.
- Compatibility shims for removed APIs; update the callers instead.
- Describing a module's behavior in this file; write it in the module.

## Checks

Run these before pushing. `python -m pip install -e ".[test]"` installs pytest, and the key name tests need the vendored `axidev_io` to be importable:

```text
QT_QPA_PLATFORM=offscreen python -m pytest
python -m flake8 --select=F,E9,W6 src
python -m pyright
```

After changing a bundled profile or the standard library, also run `PYTHONPATH=src python -m axidev_osk check`.

## Contribution Workflow

Prefer landing work through pull requests.

The project is already in a reasonably good state, so contributors and agents should avoid casual direct-to-main style changes unless explicitly asked to do so. Small fixes are still preferred as PRs when practical, because review helps protect architecture, packaging, and cross-platform behavior.

PR guidance:

- keep each PR focused on one problem or one cohesive improvement
- call out architectural impact explicitly when changing the engine, node kinds, attachments, messages, or the default profile
- avoid bundling unrelated cleanup into feature work
- note platform-specific behavior changes clearly when Windows, X11, or Wayland behavior is affected

## Commit Message Style

Prefer the commit style already dominant in the repository:

```text
type(scope): short imperative summary
```

Examples from current history:

- `feat(release): add standalone app packaging`
- `refactor(ci): bump workflows to Python 3.14`

Guidelines:

- keep `type` and `scope` lowercase
- use a concrete scope when possible
- keep the subject line concise and descriptive
- prefer conventional types such as `feat`, `fix`, `refactor`, `docs`, `ci`, `build`, or `test`
