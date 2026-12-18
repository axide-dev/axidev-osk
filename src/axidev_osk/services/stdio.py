"""Exchange messages with the program that started the app, over its standard input and output."""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
from typing import TYPE_CHECKING

from ..messages import DataValue
from ..runtime.engine_messages import stdio_closed, stdio_received
from .message_lines import LineReader, encode_line

if TYPE_CHECKING:
    from ..runtime.dispatcher import Dispatcher

_logger = logging.getLogger(__name__)
_FLUSH_TIMEOUT_S = 1.0


class StdioService:
    """Report each input line as ``stdio.received`` and the end of input as ``stdio.closed``.

    It does nothing until ``message_format`` is set. Once started it keeps the
    two streams to itself: anything else in the process that reads standard
    input finds it empty, and anything else that prints goes to standard error.
    Reading and writing block, so each has its own thread.
    """

    def __init__(self) -> None:
        self.message_format: str | None = None
        self._outgoing: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._writer: threading.Thread | None = None

    def start(self, dispatcher: Dispatcher) -> None:
        if self.message_format is None:
            return
        if sys.stdin is None or sys.stdout is None:
            _logger.warning("stdio is on, but the app was started without standard input and output")
            return
        incoming, outgoing = _take_streams()
        self._writer = threading.Thread(target=self._write, args=(outgoing,), name="stdio-writer", daemon=True)
        self._writer.start()
        reader = LineReader(self.message_format, "standard input")
        threading.Thread(target=_read, args=(incoming, reader, dispatcher), name="stdio-reader", daemon=True).start()

    def stop(self) -> None:
        """Write what is still waiting, unless the other program has stopped reading."""

        if self._writer is not None:
            self._outgoing.put(None)
            self._writer.join(_FLUSH_TIMEOUT_S)

    def send(self, message: DataValue) -> None:
        if self.message_format is None:
            raise ValueError("stdio is off; the root config's stdio option turns it on")
        if self._writer is None or not self._writer.is_alive():
            raise ValueError("Standard output is not open")
        self._outgoing.put(encode_line(message, self.message_format))

    def _write(self, descriptor: int) -> None:
        with open(descriptor, "wb", buffering=0) as stream:
            while (line := self._outgoing.get()) is not None:
                try:
                    while line:
                        line = line[stream.write(line):]
                except OSError as error:
                    _logger.warning("Cannot write to standard output: %s", error)
                    return


def _read(descriptor: int, reader: LineReader, dispatcher: Dispatcher) -> None:
    while True:
        try:
            data = os.read(descriptor, 65536)
        except OSError as error:
            _logger.warning("Cannot read standard input: %s", error)
            data = b""
        for message in reader.feed(data) if data else reader.finish():
            dispatcher.post(stdio_received(message))
        if not data:
            dispatcher.post(stdio_closed())
            return


def _take_streams() -> tuple[int, int]:
    """Move both streams to descriptors child processes do not inherit, and put harmless ones in their place."""

    incoming, outgoing = os.dup(sys.stdin.fileno()), os.dup(sys.stdout.fileno())
    nothing = os.open(os.devnull, os.O_RDWR)
    os.dup2(nothing, sys.stdin.fileno())
    os.dup2(sys.stderr.fileno() if sys.stderr is not None else nothing, sys.stdout.fileno())
    os.close(nothing)
    return incoming, outgoing
