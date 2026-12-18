"""Messages exchanged with real programs: the one that started the app, and those a profile starts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from axidev_osk.config.reader import ConfigError
from axidev_osk.config_check import check_config
from axidev_osk.messages import DataMap
from axidev_osk.python_defaults import axidev_osk
from axidev_osk.python_defaults.axidev_osk import std
from axidev_osk.runtime.app_messages import app_activated
from axidev_osk.runtime.application import ApplicationRuntime
from axidev_osk.runtime.dispatcher import Dispatcher
from axidev_osk.runtime.engine import build_engine
from axidev_osk.runtime.qt_wake import QtDispatcherWake
from axidev_osk.runtime.registries import ServiceRegistry
from axidev_osk.services.keyboard import KeyboardService
from axidev_osk.services.process import ProcessService
from support import RecordingBackend, expect_logs, make_test_engine, qt_app, start_test_profile, wait_until

# The whole app, whose profile prints, starts a program that prints, answers each message, and quits at the end of input.
APP = """
import sys
from PySide6.QtWidgets import QApplication
from axidev_osk.python_defaults import axidev_osk
from axidev_osk.runtime.application import ApplicationRuntime
from axidev_osk.runtime.registries import ServiceRegistry
from axidev_osk.services.keyboard import KeyboardService
from support import RecordingBackend

def on_received(ctx, event):
    print("stray output", flush=True)
    return [axidev_osk.stdio.send(event["message"])]

def on_closed(ctx, event):
    return [axidev_osk.process.spawn([sys.executable, "-c", "print('child output')"], "child", detached=True), axidev_osk.app.quit(7)]

root = axidev_osk.config(
    active_profile="p",
    stdio=sys.argv[1],
    profiles={"p": axidev_osk.profile(windows=[], on={"stdio.received": on_received, "stdio.closed": on_closed})},
)
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
services = ServiceRegistry()
services.register("keyboard", KeyboardService(RecordingBackend()), autostart=False)
sys.exit(ApplicationRuntime(app, root_config=root, services=services).start())
"""

# Answers JSON-RPC requests, after one line that is not JSON.
SERVER = """
import json, sys
print("starting up", flush=True)
for line in sys.stdin:
    call = json.loads(line)
    method = call["method"]
    if method == "add":
        answer = {"result": sum(call["params"])}
    elif method == "refuse":
        answer = {"error": {"code": -32000, "message": "no"}}
    elif method == "exit":
        sys.exit(4)
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": call["id"], **answer}), flush=True)
"""


def _start_app(message_format: str) -> subprocess.Popen[bytes]:
    here = Path(__file__).parent
    search = os.pathsep.join([str(here), str(here.parent / "src"), *(path for path in sys.path if path)])
    return subprocess.Popen(
        [sys.executable, "-c", APP, message_format],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": search, "QT_QPA_PLATFORM": "offscreen"},
    )


def _run_app(message_format: str, sent: bytes) -> tuple[bytes, bytes, int]:
    """What the app wrote to its output and to its log, and its exit code."""

    with _start_app(message_format) as app:
        output, log = app.communicate(sent, timeout=60)
    return output, log, app.returncode


class TestAppStdio:
    def test_json_messages_go_both_ways_and_nothing_else_reaches_the_output(self) -> None:
        messages = [{"key": "é", "list": [1, 2.5, None, True]}, "text", None, ["x" * 200_000]]
        sent = b"".join(json.dumps(message).encode() + b"\n" for message in messages)

        # The last message has no line break, and the line before it is not JSON.
        output, log, code = _run_app("json", sent + b"not json\n\r\n" + b'"last"')

        assert [json.loads(line) for line in output.splitlines()] == [*messages, "last"]
        assert code == 7
        assert b"stray output" in log
        assert b"Ignoring a line from standard input that is not JSON" in log

    def test_a_message_sent_before_quitting_arrives_whole_when_the_reader_is_late(self) -> None:
        with _start_app("text") as app:
            assert app.stdin is not None and app.stdout is not None and app.stderr is not None
            app.stdin.write(b"x" * 1_000_000)
            app.stdin.close()
            # The app has answered and is quitting; more than a pipe holds is still to be read.
            while b"stray output" not in (line := app.stderr.readline()):
                assert line
            time.sleep(0.3)

            assert len(app.stdout.read()) == 1_000_001

    def test_text_messages_are_whole_lines(self) -> None:
        output, _log, code = _run_app("text", "één\r\n{\"a\": 1}\n\nlast".encode())

        assert output.decode().split("\n") == ["één", '{"a": 1}', "", "last", ""]
        assert code == 7

    def test_the_lock_screen_worker_keeps_its_own_use_of_stdio(self, caplog: pytest.LogCaptureFixture) -> None:
        class Worker:
            def start(self, dispatcher: Dispatcher) -> None: ...

            def stop(self) -> None: ...

        services = ServiceRegistry()
        services.register("keyboard", KeyboardService(RecordingBackend()), autostart=False)
        services.register("secure_input_panel_worker", Worker())
        root = axidev_osk.config(active_profile="p", stdio="json", profiles={"p": axidev_osk.profile(windows=[])})

        with expect_logs(caplog, "WARNING") as logs:
            runtime = ApplicationRuntime(qt_app(), root_config=root, services=services)

        assert logs == ["stdio stays off: the lock screen controls this app over standard input and output"]
        assert runtime._stdio.message_format is None


class Programs:
    """An engine with the real process service, running a profile that records what it hears."""

    def __init__(self, request: pytest.FixtureRequest, on: axidev_osk.Map | None = None) -> None:
        qt_app()
        self.events: list[tuple[str, DataMap]] = []
        self.service = ProcessService()
        self.dispatcher = Dispatcher()
        QtDispatcherWake(self.dispatcher)
        self.engine = build_engine(self.dispatcher, keyboard=KeyboardService(RecordingBackend()), processes=self.service)
        request.addfinalizer(self.service.deleteLater)
        request.addfinalizer(self.engine.profile.stop)
        self.service.start(self.dispatcher)
        self.actions: list[axidev_osk.Map] = []
        names = ("process.received", "process.exited", "action.failed")
        self.root = axidev_osk.config(
            active_profile="p",
            profiles={
                "p": axidev_osk.profile(
                    windows=[],
                    state=std.with_state(),
                    on=std.with_handlers(
                        {"app.activated": lambda ctx, event: self.actions, **{name: self._record(name) for name in names}},
                        also=[on] if on else [],
                    ),
                )
            },
        )
        start_test_profile(self.engine, self.root)

    def _record(self, name: str) -> Callable[[Any, Any], None]:
        return lambda ctx, event: self.events.append((name, event))

    def run(self, *actions: axidev_osk.Map) -> None:
        """Have the profile return ``actions`` from a callback."""

        self.actions = list(actions)
        self.dispatcher.dispatch(app_activated())

    def heard(self, name: str) -> list[DataMap]:
        return [event for heard, event in self.events if heard == name]


def _python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


class TestPrograms:
    def test_text_goes_both_ways_and_the_exit_comes_after_the_last_message(
        self, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture
    ) -> None:
        programs = Programs(request)
        code = "import sys; line = input(); print('to the log', file=sys.stderr); print(line.upper()); sys.stdout.write('end'); sys.exit(3)"

        with expect_logs(caplog, "INFO", "axidev_osk.services.process") as logs:
            programs.run(axidev_osk.process.spawn(_python(code), "echo", stdio="text"), axidev_osk.process.send("echo", "hello"))
            wait_until(lambda: programs.heard("process.exited"), 10_000)

        assert programs.events == [
            ("process.received", {"tag": "echo", "message": "HELLO"}),
            ("process.received", {"tag": "echo", "message": "end"}),
            ("process.exited", {"tag": "echo", "code": 3}),
        ]
        assert logs == ["Process echo: to the log"]

    def test_stop_ends_a_program_that_would_keep_running(self, request: pytest.FixtureRequest) -> None:
        programs = Programs(request)
        programs.run(axidev_osk.process.spawn(_python("import time; print('up', flush=True); time.sleep(60)"), "long", stdio="text"))
        wait_until(lambda: programs.heard("process.received"), 10_000)

        programs.run(axidev_osk.process.stop("long"))

        wait_until(lambda: programs.heard("process.exited"), 10_000)

    def test_a_new_profile_can_start_the_same_program_and_hears_nothing_from_the_old_one(
        self, request: pytest.FixtureRequest
    ) -> None:
        programs = Programs(request)
        spawn = axidev_osk.process.spawn(_python("print(input(), flush=True); input()"), "same", stdio="text")
        programs.run(spawn, axidev_osk.process.send("same", "old"))
        wait_until(lambda: programs.heard("process.received"), 10_000)
        old = next(iter(programs.service._running))
        ended: list[int] = []
        old.finished.connect(lambda code, _status: ended.append(code))

        programs.events.clear()
        start_test_profile(programs.engine, programs.root)
        programs.run(spawn, axidev_osk.process.send("same", "new"))

        wait_until(lambda: programs.heard("process.received") and ended, 10_000)
        assert programs.events == [("process.received", {"tag": "same", "message": "new"})]

    def test_requests_that_cannot_run_are_reported(self, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture) -> None:
        programs = Programs(request)
        wait = _python("input()")

        with expect_logs(caplog, "ERROR"):
            programs.run(
                axidev_osk.process.send("nobody", "hello"),
                axidev_osk.process.stop("nobody"),
                axidev_osk.process.spawn(wait, "twice", stdio="text"),
                axidev_osk.process.spawn(wait, "twice", stdio="text"),
                axidev_osk.process.send("twice", "two\nlines"),
                axidev_osk.process.spawn(wait, "away", detached=True, stdio="text"),
                axidev_osk.process.spawn(wait, "odd", stdio="xml"),
                axidev_osk.stdio.send("hello"),
            )

        assert [event["message"] for event in programs.heard("action.failed")] == [
            "No process tagged 'nobody' is exchanging messages",
            "No process tagged 'nobody' is running",
            "A process tagged 'twice' is already exchanging messages",
            "A text message must be a string without a line break",
            "A detached process cannot exchange messages over stdio",
            "Argument 'stdio' must be one of json, text",
            "This app has no stdio service",
        ]


class TestCalls:
    def _programs(self, request: pytest.FixtureRequest) -> tuple[Programs, list[DataMap]]:
        answers: list[DataMap] = []
        callbacks = {"on_result": lambda ctx, event: answers.append(event), "on_error": lambda ctx, event: answers.append(event)}
        methods = {method: callbacks for method in ("add", "refuse", "exit", "ignore")}
        return Programs(request, std.rpc.on({"server": methods})), answers

    def test_each_request_gets_its_own_answer(self, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture) -> None:
        programs, answers = self._programs(request)

        with expect_logs(caplog, "WARNING") as logs:
            programs.run(
                axidev_osk.process.spawn(_python(SERVER), "server", stdio="json"),
                *std.rpc.notify("server", "ignore"),
                *std.rpc.request("server", "add", [1, 2], timeout_ms=10_000),
                *std.rpc.request("server", "add", [30, 4], timeout_ms=10_000),
                *std.rpc.request("server", "refuse", timeout_ms=10_000),
            )
            wait_until(lambda: len(answers) == 3, 10_000)

        assert answers == [
            {"process": "server", "method": "add", "result": 3},
            {"process": "server", "method": "add", "result": 34},
            {"process": "server", "method": "refuse", "reason": "refused", "message": "no", "code": -32000},
        ]
        assert len(logs) == 1 and logs[0].startswith("Ignoring a line from server that is not JSON")
        assert programs.engine.profile.state.get(("std", "rpc")) == {}

    def test_a_request_without_an_answer_ends_in_one_error(
        self, request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture
    ) -> None:
        programs, answers = self._programs(request)

        with expect_logs(caplog, "ERROR"):
            programs.run(*std.rpc.request("server", "add", [1]))
        programs.run(
            axidev_osk.process.spawn(_python(SERVER), "server", stdio="json"),
            *std.rpc.request("server", "ignore", timeout_ms=50),
        )
        wait_until(lambda: len(answers) == 2, 10_000)
        programs.run(*std.rpc.request("server", "ignore", timeout_ms=60_000), *std.rpc.request("server", "exit", timeout_ms=60_000))
        wait_until(lambda: programs.heard("process.exited"), 10_000)

        assert [(answer["method"], answer["reason"], answer["message"]) for answer in answers] == [
            ("add", "not_sent", "No process tagged 'server' is exchanging messages"),
            ("ignore", "timeout", "The program did not answer in time"),
            ("ignore", "exited", "The program ended with code 4"),
            ("exit", "exited", "The program ended with code 4"),
        ]
        assert programs.engine.profile.state.get(("std", "rpc")) == {}


def _sending_root(**options: Any) -> axidev_osk.Map:
    profile = axidev_osk.profile(windows=[], on={"app.activated": lambda ctx, event: [axidev_osk.stdio.send("hello")]})
    return axidev_osk.config(active_profile="p", profiles={"p": profile}, **options)


def test_the_stdio_option_names_its_choices() -> None:
    with pytest.raises(ConfigError, match="config.stdio must be one of json, text"):
        make_test_engine(RecordingBackend()).decoder().decode_config(_sending_root(stdio="xml"))


def test_the_check_reports_a_send_while_stdio_is_off() -> None:
    assert check_config(_sending_root(stdio="json")).ok
    assert [problem.message for problem in check_config(_sending_root()).problems] == [
        "Action 'stdio.send' needs the root config's stdio option"
    ]
