"""Tests for the structlog + stdlib logging setup helper."""

import logging
import logging.handlers

import pytest
import structlog

from fixwire.logging import configure_logging


@pytest.fixture(autouse=True)
def _restore_logging():
    """Do not leak configuration, handlers, or levels into other tests."""
    yield
    structlog.reset_defaults()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_fixwire_handler", False):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(logging.WARNING)


def _our_handler() -> logging.Handler:
    """The single handler this module installed on the root logger."""
    handlers = [
        handler
        for handler in logging.getLogger().handlers
        if getattr(handler, "_fixwire_handler", False)
    ]
    assert len(handlers) == 1, handlers
    return handlers[0]


def _formatter_processors() -> list:
    formatter = _our_handler().formatter
    assert isinstance(formatter, structlog.stdlib.ProcessorFormatter)
    return formatter.processors


class TestConfigureLogging:
    """Rendering choice, level filtering, and the destination."""

    def test_console_renderer_by_default(self):
        """Humans reading a terminal get the console renderer."""
        # Act
        configure_logging()

        # Assert
        assert any(
            isinstance(p, structlog.dev.ConsoleRenderer)
            for p in _formatter_processors()
        )

    def test_json_renderer_on_request(self):
        """Shipping to a collector gets one JSON object per line."""
        # Act
        configure_logging(json=True)

        # Assert
        assert any(
            isinstance(p, structlog.processors.JSONRenderer)
            for p in _formatter_processors()
        )

    def test_level_filters_lower_levels(self, capsys):
        """INFO is suppressed when configured at WARNING."""
        # Arrange
        configure_logging(level=logging.WARNING)
        log = structlog.get_logger("audit-test")

        # Act
        log.info("audit_test.hidden")
        log.warning("audit_test.visible")

        # Assert
        captured = capsys.readouterr().out
        assert "audit_test.visible" in captured
        assert "audit_test.hidden" not in captured

    def test_console_output_has_no_escapes_when_stdout_is_not_a_tty(self, capsys):
        """A log file must not collect ANSI colours."""
        # Arrange
        configure_logging()
        log = structlog.get_logger("audit-test")

        # Act
        log.info("audit_test.plain", key="value")

        # Assert
        captured = capsys.readouterr().out
        assert "audit_test.plain" in captured
        assert "\x1b[" not in captured

    def test_is_idempotent(self):
        """Calling it twice replaces the handler instead of stacking one."""
        # Act
        configure_logging(json=True)
        configure_logging(json=False)

        # Assert: one handler, and it renders the last configuration
        assert not any(
            isinstance(p, structlog.processors.JSONRenderer)
            for p in _formatter_processors()
        )


class TestFileSink:
    """A file destination is opt-in, uncoloured, and can rotate."""

    def test_writes_to_a_file_when_asked(self, tmp_path):
        """The option must actually produce a file, parent dirs included."""
        # Arrange
        logfile = tmp_path / "logs" / "fixwire.log"
        configure_logging(logfile=logfile)
        log = structlog.get_logger("audit-test")

        # Act
        log.info("audit_test.to_file", key="value")

        # Assert
        text = logfile.read_text()
        assert "audit_test.to_file" in text
        assert "\x1b[" not in text

    def test_a_plain_file_handler_without_rotation(self, tmp_path):
        configure_logging(logfile=tmp_path / "fixwire.log")

        assert type(_our_handler()) is logging.FileHandler

    def test_rotates_when_max_bytes_is_set(self, tmp_path):
        """A size cap must select the rotating handler, not a plain one."""
        # Act
        configure_logging(
            logfile=tmp_path / "fixwire.log", max_bytes=1024, backup_count=3
        )

        # Assert
        assert isinstance(
            _our_handler(), logging.handlers.RotatingFileHandler
        )


class TestStdlibUnification:
    """Third-party stdlib records land on the same handler and format."""

    def test_third_party_records_share_the_file(self, tmp_path):
        """Library noise must not stay on stderr while structlog goes to file."""
        # Arrange
        logfile = tmp_path / "fixwire.log"
        configure_logging(logfile=logfile)
        third_party = logging.getLogger("thirdparty")

        # Act
        third_party.warning("stdlib message")

        # Assert
        assert "stdlib message" in logfile.read_text()

    def test_third_party_records_respect_the_level(self, tmp_path):
        """The root level is the one filter for foreign records too."""
        # Arrange
        logfile = tmp_path / "fixwire.log"
        configure_logging(level=logging.ERROR, logfile=logfile)
        third_party = logging.getLogger("thirdparty")

        # Act
        third_party.warning("hidden")
        third_party.error("visible")

        # Assert
        text = logfile.read_text()
        assert "visible" in text
        assert "hidden" not in text
