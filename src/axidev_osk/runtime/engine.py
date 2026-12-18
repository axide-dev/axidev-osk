"""Assemble the profile-facing engine pieces around one dispatcher."""

from __future__ import annotations

from dataclasses import dataclass

from ..attachments import AttachmentKindRegistry, register_builtin_attachments
from ..config.profile import ConfigDecoder
from ..function_registry import FunctionRegistry
from ..messages import MessageResult
from ..nodes import NodeBuilder, NodeKindRegistry, register_builtin_nodes
from ..nodes.pointer import register_pointer_events
from .app_messages import register_app_events
from .dispatcher import Dispatcher
from .engine_messages import KeyboardEffects, ProcessEffects, StdioEffects, install_engine_handlers, register_engine_events
from .profile_runtime import (
    STATE_SAVE,
    BindingTracker,
    ProfileRuntime,
    SavedStateEffects,
    StateSaveArguments,
    decode_state_save,
    register_profile_events,
)
from .state import StateTree
from .timers import Timers


@dataclass(frozen=True, slots=True)
class Engine:
    """The queue, state, profile functions, node kinds, and attachment kinds shared by every subsystem."""

    dispatcher: Dispatcher
    functions: FunctionRegistry
    profile: ProfileRuntime
    nodes: NodeKindRegistry
    node_builder: NodeBuilder
    attachments: AttachmentKindRegistry
    bindings: BindingTracker

    def decoder(self) -> ConfigDecoder:
        """Return a decoder for root configs using this engine's registered kinds."""

        return ConfigDecoder(
            node_kinds=self.nodes,
            attachment_kinds=self.attachments,
            functions=self.functions,
            check_profile=self.profile.check,
            load_state=self.profile.load_state,
        )


def build_engine(
    dispatcher: Dispatcher,
    *,
    keyboard: KeyboardEffects,
    processes: ProcessEffects,
    saved_state: SavedStateEffects | None = None,
    stdio: StdioEffects | None = None,
) -> Engine:
    """Register every built-in event on ``dispatcher`` and return the engine pieces.

    This is the one place that registers event names, for the app and for
    tests alike. Observation handlers are installed here, before any profile
    starts, so they record state before profile callbacks for the same event
    run. The application registers the actions that need objects it owns.
    Without ``saved_state``, variables declared ``saved`` live only in memory.
    """

    def save(arguments: StateSaveArguments) -> MessageResult:
        if saved_state is not None:
            saved_state.save(arguments.profile, arguments.path, arguments.value)
        return []

    register_profile_events(dispatcher)
    register_engine_events(dispatcher)
    register_app_events(dispatcher)
    register_pointer_events(dispatcher)
    functions = FunctionRegistry()
    profile = ProfileRuntime(dispatcher, functions, StateTree())
    install_engine_handlers(dispatcher, profile_runtime=profile, keyboard=keyboard, processes=processes, stdio=stdio)
    dispatcher.register_action(STATE_SAVE, decode_state_save, save)
    timers = Timers(dispatcher)
    timers.register()
    profile.when_stopped(timers.cancel_all)
    profile.when_stopped(lambda: processes.end_conversations())
    bindings = BindingTracker(dispatcher, functions, profile.state)
    nodes = NodeKindRegistry(dispatcher)
    register_builtin_nodes(nodes)
    attachments = AttachmentKindRegistry()
    register_builtin_attachments(attachments)
    return Engine(
        dispatcher=dispatcher,
        functions=functions,
        profile=profile,
        nodes=nodes,
        node_builder=NodeBuilder(nodes, dispatcher, bindings),
        attachments=attachments,
        bindings=bindings,
    )
