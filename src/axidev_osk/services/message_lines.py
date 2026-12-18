"""One message per line of UTF-8, as JSON or as plain text, read from and written to a byte stream."""

from __future__ import annotations

import json
import logging

from ..messages import DataValue

_logger = logging.getLogger(__name__)


def encode_line(message: DataValue, message_format: str) -> bytes:
    """The line that carries ``message``; as ``text`` it must be a string without a line break."""

    if message_format == "json":
        return json.dumps(message, allow_nan=False).encode("utf-8") + b"\n"
    if not isinstance(message, str) or "\n" in message:
        raise ValueError("A text message must be a string without a line break")
    return message.encode("utf-8", "replace") + b"\n"


class LineReader:
    """Turn the bytes of ``source`` into messages; a line that is not valid JSON is logged and skipped."""

    def __init__(self, message_format: str, source: str) -> None:
        self._format = message_format
        self._source = source
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[DataValue]:
        """The messages ``data`` completes."""

        self._buffer.extend(data)
        *lines, rest = self._buffer.split(b"\n")
        self._buffer = rest
        return [message for line in lines for message in self._decode(line)]

    def finish(self) -> list[DataValue]:
        """The message left without a line break when the stream ends."""

        rest, self._buffer = self._buffer, bytearray()
        return self._decode(rest) if rest else []

    def _decode(self, line: bytearray) -> list[DataValue]:
        text = line.decode("utf-8", "replace").removesuffix("\r")
        if self._format == "text":
            return [text]
        if not text.strip():
            return []
        try:
            return [json.loads(text, parse_constant=_refuse_constant)]
        except (ValueError, RecursionError) as error:
            _logger.warning("Ignoring a line from %s that is not JSON: %s", self._source, error)
            return []


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not a JSON number")
