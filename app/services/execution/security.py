import re

_ANSI_ESCAPE = re.compile(r"\x1B(?:[@-_][0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_DISPLAY_LINE_LIMIT = 16_384


class SecretRedactor:
    """Redact known secret values and common credential-bearing text formats."""

    _uri_credentials = re.compile(
        r"(?P<prefix>\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s/@]+(?=@)",
        re.IGNORECASE,
    )
    _key_value_secret = re.compile(
        r"(?P<prefix>\b(?:password|passwd|pwd|token|pat|api[_-]?key|secret|"
        r"access[_-]?token|client[_-]?secret|accountkey)\s*=\s*)"
        r"(?P<quote>['\"]?)[^\s,;'\"]+(?P=quote)",
        re.IGNORECASE,
    )
    _bearer = re.compile(r"(?P<prefix>\bBearer\s+)[A-Za-z0-9._~+/=-]+", re.I)

    def __init__(self, *secrets: str) -> None:
        self._secrets = tuple(
            sorted((value for value in secrets if value), key=len, reverse=True)
        )

    def redact(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, "***")
        value = self._uri_credentials.sub(r"\g<prefix>***", value)
        value = self._key_value_secret.sub(r"\g<prefix>***", value)
        return self._bearer.sub(r"\g<prefix>***", value)


class StreamingSecretRedactor:
    """Line-aware redaction that never persists incomplete credential text."""

    def __init__(self, redactor: SecretRedactor, max_pending_chars: int = 65_536):
        self._redactor = redactor
        self._max_pending_chars = max_pending_chars
        self._pending: dict[str, str] = {"stdout": "", "stderr": ""}
        self._first_pending_order: dict[str, int] = {}
        self._order = 0

    def feed(self, stream: str, chunk: str) -> tuple[str, ...]:
        if stream not in self._pending:
            raise ValueError(f"unknown output stream: {stream}")
        self._order += 1
        if not self._pending[stream]:
            self._first_pending_order[stream] = self._order
        combined = self._pending[stream] + chunk
        lines = combined.splitlines(keepends=True)
        self._pending[stream] = ""
        emitted: list[str] = []
        for index, line in enumerate(lines):
            if index == len(lines) - 1 and not line.endswith(("\n", "\r")):
                self._pending[stream] = line
            else:
                emitted.append(self._redactor.redact(line))
        pending = self._pending[stream]
        if len(pending) > self._max_pending_chars:
            safe_length = len(pending) - 512
            emitted.append(self._redactor.redact(pending[:safe_length]))
            self._pending[stream] = pending[safe_length:]
        if not self._pending[stream]:
            self._first_pending_order.pop(stream, None)
        return tuple(emitted)

    def finalize(self) -> tuple[tuple[str, str], ...]:
        remaining = sorted(
            (
                (self._first_pending_order.get(stream, self._order), stream, content)
                for stream, content in self._pending.items()
                if content
            ),
            key=lambda item: item[0],
        )
        self._pending = {"stdout": "", "stderr": ""}
        self._first_pending_order.clear()
        return tuple(
            (stream, self._redactor.redact(content))
            for _order, stream, content in remaining
        )


_LEVEL_MARKER = re.compile(
    r"^\s*(?:\[[^\]\r\n]+\]\s*)*"
    r"(?P<level>debug|info|inf|success|warning|warn|wrn|error|err|fatal|critical)"
    r"(?=$|[\s:|_-])",
    re.IGNORECASE,
)
_NORMALIZED_LEVELS = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "INF": "INFO",
    "SUCCESS": "SUCCESS",
    "WARNING": "WARNING",
    "WARN": "WARNING",
    "WRN": "WARNING",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "FATAL": "FATAL",
    "CRITICAL": "FATAL",
}
_ERROR_PATTERNS = re.compile(
    r"\b(?:operationalerror|connection\s+refused|error\s+at\s+setup|"
    r"sqlalchemy\.exc\.|psycopg2\.|traceback|fatal|exception)\b",
    re.IGNORECASE,
)
_WARNING_PATTERNS = re.compile(r"\b(?:warning|warn|deprecated)\b", re.IGNORECASE)
_TEST_FAILURE_PATTERNS = re.compile(
    r"(?:^\s*(?:failed|failures?)\b|"
    r"(?<!\d)[1-9]\d*\s+(?:failed|errors?)\b|"
    r"=+\s*(?:failures?|errors?)\s*=+)",
    re.IGNORECASE,
)
_SUCCESS_PATTERNS = re.compile(r"\b(?:passed|success|succeeded|completed)\b", re.I)


def classify_log_level(message: str, stream: str = "stdout") -> str:
    """Classify content independently from stream; unmarked output is INFO."""

    del stream
    marker = _LEVEL_MARKER.search(message)
    if marker is not None:
        return _NORMALIZED_LEVELS[marker.group("level").upper()]
    if _ERROR_PATTERNS.search(message):
        return "ERROR"
    # Test runners commonly emit mixed summaries such as
    # "8 failed, 23 passed" on stdout. A positive failure count must win over
    # the success word so the summary is never presented as successful.
    if _TEST_FAILURE_PATTERNS.search(message):
        return "ERROR"
    if _WARNING_PATTERNS.search(message):
        return "WARNING"
    if _SUCCESS_PATTERNS.search(message):
        return "SUCCESS"
    return "INFO"


def normalize_log_display(content: str) -> str:
    """Normalize terminal control output while retaining raw persisted content."""

    value = _ANSI_ESCAPE.sub("", content)
    normalized: list[str] = []
    for line in value.splitlines(keepends=True):
        ending = "\n" if line.endswith(("\n", "\r")) else ""
        body = line.rstrip("\r\n")
        if "\r" in body:
            body = body.rsplit("\r", 1)[-1]
        if len(body) > _DISPLAY_LINE_LIMIT:
            body = body[:_DISPLAY_LINE_LIMIT] + " [SDLC: display line truncated]"
        normalized.append(body + ending)
    return "".join(normalized)
