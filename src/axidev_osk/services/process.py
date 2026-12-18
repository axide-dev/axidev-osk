"""Run external programs for profiles, exchange messages with them, and report their exit through the queue."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QProcess, QTimer

from ..messages import DataValue
from ..runtime.engine_messages import process_exited, process_received
from .message_lines import LineReader, encode_line

if TYPE_CHECKING:
    from ..runtime.dispatcher import Dispatcher

_logger = logging.getLogger(__name__)
_KILL_DELAY_MS = 2000


@dataclass(slots=True)
class _Conversation:
    """The messages exchanged with one program, and its standard error, which goes to the log."""

    message_format: str
    output: LineReader
    errors: LineReader


class ProcessService(QObject):
    """Run programs from an argument list, never through a shell.

    Attached programs report ``process.exited`` when they end, and Qt stops
    them if the app quits first. Detached programs outlive the app and never
    report an exit; a detached start failure still reports one. An attached
    program started with ``stdio`` also exchanges messages, under a tag no
    other such program is using, and ends with the profile that started it.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._dispatcher: Dispatcher | None = None
        self._running: dict[QProcess, str] = {}
        self._conversations: dict[QProcess, _Conversation] = {}

    def start(self, dispatcher: Dispatcher) -> None:
        self._dispatcher = dispatcher

    def stop(self) -> None:
        self._dispatcher = None

    def spawn(self, argv: tuple[str, ...], tag: str, detached: bool, stdio: str | None) -> None:
        program, *arguments = argv
        if detached:
            started, _pid = QProcess.startDetached(program, arguments)
            if not started:
                self._report(tag, -1, f"Could not start {program!r}")
            return
        if stdio is not None and self._talking(tag) is not None:
            raise ValueError(f"A process tagged {tag!r} is already exchanging messages")
        process = QProcess(self)
        process.finished.connect(lambda code, _status, process=process: self._finished(process, code))
        process.errorOccurred.connect(lambda error, process=process: self._failed(process, error))
        self._running[process] = tag
        if stdio is not None:
            self._conversations[process] = _Conversation(stdio, LineReader(stdio, tag), LineReader("text", tag))
            process.readyReadStandardOutput.connect(lambda process=process: self._read(process))
            process.readyReadStandardError.connect(lambda process=process: self._read(process))
        process.start(program, arguments)

    def send(self, tag: str, message: DataValue) -> None:
        process = self._talking(tag)
        if process is None:
            raise ValueError(f"No process tagged {tag!r} is exchanging messages")
        process.write(encode_line(message, self._conversations[process].message_format))

    def terminate(self, tag: str) -> None:
        """Ask every attached program with ``tag`` to end, and kill one that is still there shortly after."""

        processes = [process for process, its_tag in self._running.items() if its_tag == tag]
        if not processes:
            raise ValueError(f"No process tagged {tag!r} is running")
        for process in processes:
            _end(process)

    def end_conversations(self) -> None:
        """End every program exchanging messages, reporting nothing more from it and freeing its tag at once."""

        for process in list(self._conversations):
            del self._conversations[process]
            del self._running[process]
            _end(process)

    def _talking(self, tag: str) -> QProcess | None:
        return next((process for process in self._conversations if self._running[process] == tag), None)

    def _read(self, process: QProcess, *, finished: bool = False) -> None:
        output, errors = bytes(process.readAllStandardOutput().data()), bytes(process.readAllStandardError().data())
        conversation = self._conversations.get(process)
        if conversation is None:
            return
        tag = self._running[process]
        for line in [*conversation.errors.feed(errors), *(conversation.errors.finish() if finished else [])]:
            _logger.info("Process %s: %s", tag, line)
        for message in [*conversation.output.feed(output), *(conversation.output.finish() if finished else [])]:
            if self._dispatcher is not None:
                self._dispatcher.dispatch(process_received(tag, message))

    def _finished(self, process: QProcess, code: int) -> None:
        self._read(process, finished=True)
        self._release(process, code, None)

    def _failed(self, process: QProcess, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._release(process, -1, process.errorString())
        elif error == QProcess.ProcessError.WriteError and process in self._conversations:
            _logger.warning("Process %s did not read a message: %s", self._running[process], process.errorString())

    def _release(self, process: QProcess, code: int, error: str | None) -> None:
        self._conversations.pop(process, None)
        tag = self._running.pop(process, None)
        process.deleteLater()
        if tag is not None:
            self._report(tag, code, error)

    def _report(self, tag: str, code: int, error: str | None) -> None:
        if error is not None:
            _logger.warning("Process %s failed: %s", tag, error)
        if self._dispatcher is not None:
            self._dispatcher.dispatch(process_exited(tag, code, error))


def _end(process: QProcess) -> None:
    process.closeWriteChannel()
    process.terminate()
    # Windows console programs do not receive the request to end.
    timer = QTimer(process)
    timer.setSingleShot(True)
    timer.timeout.connect(process.kill)
    timer.start(_KILL_DELAY_MS)
