"""In-memory serial transport.

Implements the surface of :class:`serial.Serial` that the connector uses, so a
test can drive the communication loop without a real port. Replies are queued
with :meth:`feed`; ``on_write`` lets a test answer commands like firmware would.
"""

from __future__ import annotations

import queue


class FakeSerial:
    def __init__(self, responses=None, read_timeout=0.05) -> None:
        self.port = "FAKE"
        self.baudrate = 115200
        self.timeout = read_timeout
        self.write_timeout = read_timeout
        self.is_open = True
        self.written: list[bytes] = []
        self.on_write = None
        self._incoming: queue.Queue[bytes] = queue.Queue()
        for response in responses or ():
            self.feed(response)

    # -- test control ---------------------------------------------------

    def feed(self, data) -> None:
        if isinstance(data, str):
            data = data.encode()
        self._incoming.put(data)

    def feed_lines(self, *lines) -> None:
        for line in lines:
            if not line.endswith("\n"):
                line += "\n"
            self.feed(line)

    @property
    def pending(self) -> int:
        return self._incoming.qsize()

    # -- pyserial surface -----------------------------------------------

    def write(self, data):
        self.written.append(data)
        if self.on_write is not None:
            self.on_write(self, data)
        return len(data)

    def readline(self) -> bytes:
        if not self.is_open:
            return b""

        # The connector rewrites ``timeout`` to its communication timeout (up
        # to 30s). Poll in short slices so closing the fake wakes a blocked
        # reader promptly, just like a real closed port does.
        timeout = self.timeout
        if timeout is None or timeout > 0.05:
            timeout = 0.05
        elif timeout < 0:
            timeout = 0.0

        try:
            return self._incoming.get(timeout=timeout)
        except queue.Empty:
            return b""

    def read(self, size: int = 1) -> bytes:
        try:
            chunk = self._incoming.get_nowait()
        except queue.Empty:
            return b""
        if len(chunk) > size:
            self._incoming.put(chunk[size:])
            chunk = chunk[:size]
        return chunk

    @property
    def in_waiting(self) -> int:
        return self._incoming.qsize()

    def reset_input_buffer(self) -> None:
        while True:
            try:
                self._incoming.get_nowait()
            except queue.Empty:
                return

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.is_open = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
