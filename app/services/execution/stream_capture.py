_CAPTURE_TRUNCATED = (
    "\n[SDLC] executor result capture truncated; persisted logs continue\n"
)


class BoundedStreamCapture:
    """Small executor-result preview; durable output is sent through callbacks."""

    def __init__(self, max_bytes: int) -> None:
        if max_bytes < 1:
            raise ValueError("stream capture limit must be positive")
        self._max_bytes = max_bytes
        self._data = bytearray()
        self.truncated = False

    def append(self, chunk: bytes) -> None:
        remaining = self._max_bytes - len(self._data)
        if remaining > 0:
            self._data.extend(chunk[:remaining])
        if len(chunk) > remaining:
            self.truncated = True

    def text(self) -> str:
        value = bytes(self._data).decode(errors="replace")
        return value + (_CAPTURE_TRUNCATED if self.truncated else "")
