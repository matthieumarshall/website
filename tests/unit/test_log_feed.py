"""Tests for the bounded process-local website log feed."""

import logging
from datetime import UTC, datetime

from website.services.log_feed import LogBuffer, LogEntry, install_log_capture


def test_log_buffer_keeps_newest_entries_and_counts_displaced_records():
    buffer = LogBuffer(capacity=2)
    now = datetime.now(UTC)
    for message in ("first", "second", "third"):
        buffer.append(LogEntry(now, "INFO", "website.test", message))

    entries, dropped = buffer.snapshot()
    assert [entry.message for entry in entries] == ["second", "third"]
    assert dropped == 1


def test_website_logging_is_captured_with_exception_details():
    buffer = install_log_capture()
    logger = logging.getLogger("website.services.log_feed_test")
    marker = "log-feed-capture-marker"

    try:
        raise RuntimeError(marker)
    except RuntimeError:
        logger.exception("capture test")

    entries, _ = buffer.snapshot()
    captured = next(
        entry for entry in reversed(entries) if entry.message.startswith("capture test")
    )
    assert captured.level == "ERROR"
    assert captured.logger == "website.services.log_feed_test"
    assert marker in captured.message


def test_info_logs_are_captured():
    buffer = install_log_capture()
    logger = logging.getLogger("website.services.log_feed_test")
    marker = "low-volume-info-marker"

    logger.info(marker)

    entries, _ = buffer.snapshot()
    captured = next(entry for entry in reversed(entries) if entry.message == marker)
    assert captured.level == "INFO"
