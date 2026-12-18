"""Calls to programs that answer, as JSON-RPC 2.0 over ``process`` messages.

Start the program with ``axidev_osk.process.spawn(argv, tag, stdio="json")``.
``request`` gives the actions that call one of its methods, and ``on`` the
handlers that bring each answer to the profile's callbacks. Every request ends
in exactly one callback: its result, or an error when the program refuses,
exits, cannot be reached, or takes too long.

Library state lives under ``std.rpc``: the requests waiting for an answer, by
request ID. A profile switch forgets them.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from ... import axidev_osk

STATE = {
    "rpc": axidev_osk.var(
        axidev_osk.map_of(axidev_osk.record({"process": axidev_osk.var("string", ""), "method": axidev_osk.var("string", "")}))
    )
}
"""The library's waiting requests, merged under ``std`` by ``std.with_state``."""

_TIMER = "std.rpc:"


def request(process: str, method: str, params: Any = None, *, timeout_ms: int = 5000) -> list[axidev_osk.Map]:
    """Call ``method`` of the program tagged ``process``; ``on`` must know both."""

    # Random, because two requests made before state changes would count to the same number.
    request_id = uuid.uuid4().hex
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    return [
        axidev_osk.state.set(["std", "rpc", request_id], {"process": process, "method": method}),
        axidev_osk.timer.start(f"{_TIMER}{request_id}", timeout_ms),
        axidev_osk.process.send(process, message if params is None else {**message, "params": params}),
    ]


def notify(process: str, method: str, params: Any = None) -> list[axidev_osk.Map]:
    """Call ``method`` without asking for an answer."""

    message = {"jsonrpc": "2.0", "method": method}
    return [axidev_osk.process.send(process, message if params is None else {**message, "params": params})]


def on(processes: Mapping[str, Mapping[str, Mapping[str, axidev_osk.Callback]]]) -> axidev_osk.Map:
    """Handlers for ``std.with_handlers(also=[...])`` that run ``processes[tag][method]``'s callbacks.

    ``on_result`` receives ``{process, method, result}``. ``on_error``
    receives ``{process, method, reason, message}``, where ``reason`` is
    ``refused``, ``exited``, ``not_sent``, or ``timeout``, and a refusal also
    has the program's ``code``.
    """

    def finish(ctx: Any, request_id: str, field: str, outcome: axidev_osk.Map) -> list[axidev_osk.Map]:
        waiting = ctx.state.std.rpc[request_id]
        process, method = waiting.process, waiting.method
        callback = processes[process][method][field]
        return [
            axidev_osk.state.set(["std", "rpc", request_id], None),
            axidev_osk.timer.cancel(f"{_TIMER}{request_id}"),
            *(callback(ctx, {"process": process, "method": method, **outcome}) or []),
        ]

    def fail(ctx: Any, request_id: str, reason: str, message: str) -> list[axidev_osk.Map]:
        return finish(ctx, request_id, "on_error", {"reason": reason, "message": message})

    def on_received(ctx: Any, event: Any) -> list[axidev_osk.Map]:
        message = event["message"]
        if not isinstance(message, dict) or not _waits(ctx, message.get("id"), event["tag"]):
            return []
        if "result" in message:
            return finish(ctx, message["id"], "on_result", {"result": message["result"]})
        error = message.get("error")
        if not isinstance(error, dict):
            return []
        outcome = {"reason": "refused", "message": str(error.get("message", "")), "code": error.get("code")}
        return finish(ctx, message["id"], "on_error", outcome)

    def on_exited(ctx: Any, event: Any) -> list[axidev_osk.Map]:
        why = event.get("error") or f"The program ended with code {event['code']}"
        waiting = [request_id for request_id in ctx.state.std.rpc if _waits(ctx, request_id, event["tag"])]
        return [action for request_id in waiting for action in fail(ctx, request_id, "exited", why)]

    def on_fired(ctx: Any, event: Any) -> list[axidev_osk.Map]:
        request_id = event["id"].removeprefix(_TIMER)
        if request_id == event["id"] or not _waits(ctx, request_id):
            return []
        return fail(ctx, request_id, "timeout", "The program did not answer in time")

    def on_failed(ctx: Any, event: Any) -> list[axidev_osk.Map]:
        message = event["arguments"].get("message")
        if event["action"] != "process.send" or not isinstance(message, dict) or not _waits(ctx, message.get("id")):
            return []
        return fail(ctx, message["id"], "not_sent", event["message"])

    return {
        "process.received": on_received,
        "process.exited": on_exited,
        "timer.fired": on_fired,
        "action.failed": on_failed,
    }


def _waits(ctx: Any, request_id: Any, process: str | None = None) -> bool:
    waiting = axidev_osk.read(ctx.state, ["std", "rpc", request_id]) if isinstance(request_id, str) else None
    return waiting is not None and process in (None, waiting.process)
