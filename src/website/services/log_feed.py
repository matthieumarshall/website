"""A bounded, process-local view of website log records."""

import logging
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock

MAX_LOG_ENTRIES = 200


@dataclass(frozen=True, slots=True)
class LogEntry:
    """A safe-to-render snapshot of one logging record."""

    timestamp: datetime
    level: str
    logger: str
    message: str


class LogBuffer:
    """Store the most recent logging records without writing them to disk."""

    def __init__(self, capacity: int = MAX_LOG_ENTRIES) -> None:
        self._entries: deque[LogEntry] = deque(maxlen=capacity)
        self._capacity = capacity
        self._dropped = 0
        self._lock = Lock()

    def append(self, entry: LogEntry) -> None:
        """Append an entry, counting any entry displaced by the bounded buffer."""
        with self._lock:
            if len(self._entries) == self._capacity:
                self._dropped += 1
            self._entries.append(entry)

    def snapshot(self) -> tuple[tuple[LogEntry, ...], int]:
        """Return a consistent snapshot ordered oldest first plus dropped count."""
        with self._lock:
            return tuple(self._entries), self._dropped


class _CaptureHandler(logging.Handler):
    """Capture website records while preserving Python's normal output path."""

    def __init__(self, buffer: LogBuffer) -> None:
        super().__init__(logging.NOTSET)
        self._buffer = buffer

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info:
                formatter = self.formatter or logging.Formatter()
                message = f"{message}\n{formatter.formatException(record.exc_info)}"
            self._buffer.append(
                LogEntry(
                    timestamp=datetime.fromtimestamp(record.created, UTC),
                    level=record.levelname,
                    logger=record.name,
                    message=message,
                )
            )
            self._preserve_last_resort_output(record)
        except Exception:  # noqa: BLE001 - logging must not break the application.
            self.handleError(record)

    def _preserve_last_resort_output(self, record: logging.LogRecord) -> None:
        """Keep stderr output when this capture handler is the only handler."""
        current_logger: logging.Logger | None = logging.getLogger(record.name)
        while current_logger is not None:
            if any(handler is not self for handler in current_logger.handlers):
                return
            if not current_logger.propagate:
                break
            current_logger = current_logger.parent
        fallback = logging.lastResort
        if fallback is not None and record.levelno >= fallback.level:
            fallback.handle(record)


_log_buffer = LogBuffer()
_capture_handler = _CaptureHandler(_log_buffer)
_stream_handler = logging.StreamHandler()
_stream_handler.setLevel(logging.INFO)
_stream_handler.setFormatter(logging.Formatter("%(message)s"))


def _has_output_handler(logger: logging.Logger) -> bool:
    """Return whether this logger chain already has a real output handler."""
    current_logger: logging.Logger | None = logger
    while current_logger is not None:
        if any(handler is not _capture_handler for handler in current_logger.handlers):
            return True
        if not current_logger.propagate:
            break
        current_logger = current_logger.parent
    return False


def install_log_capture() -> LogBuffer:
    """Install INFO output and capture for website loggers."""
    logger = logging.getLogger("website")
    logger.setLevel(logging.INFO)
    if not any(handler is _capture_handler for handler in logger.handlers):
        logger.addHandler(_capture_handler)
    if not _has_output_handler(logger):
        logger.addHandler(_stream_handler)
    return _log_buffer
