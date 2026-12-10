"""Defensive paths in ``FIXParser`` that the happy-path suite never reaches.

These are the branches that decide what a hostile or corrupt stream does:
malformed fields, checksum framing, group counts, and the safety limits. A
parser that only proves the happy path has not proven that it is safe to put
in front of a counterparty.
"""

import pytest
from structlog.testing import capture_logs

from fixwire.core.constants import SOH
from fixwire.core.groups import GROUP_DEFS, GroupDef
from fixwire.core.message import FIXMessage
from fixwire.core.parser import FIXParseError, FIXParser, ParserConfig

HEADER = [
    "35=0",
    "49=CLIENT",
    "56=SERVER",
    "34=1",
    "52=20240101-00:00:00.000",
]


def _frame(*fields: str) -> bytes:
    """Frame ``tag=value`` fields with a correct BodyLength and CheckSum."""
    body = "".join(f"{field}\x01" for field in fields).encode("ascii")
    prefix = b"8=FIX.4.4\x019=" + str(len(body)).encode("ascii") + b"\x01"
    without_checksum = prefix + body
    checksum = sum(without_checksum) % 256
    return without_checksum + f"10={checksum:03d}\x01".encode("ascii")


def _message(*body: str) -> bytes:
    return _frame(*HEADER, *body)


class TestParserConfiguration:
    """The parser's mode is a setting, not a module-level global."""

    def test_strict_can_be_toggled_at_runtime(self):
        # Arrange
        parser = FIXParser()
        assert parser.strict is True

        # Act
        parser.strict = False

        # Assert
        assert parser.strict is False
        assert parser.config.strict is False


class TestIterationSafetyLimit:
    """A parser that never stops is a denial of service."""

    def test_hitting_the_limit_is_logged(self, monkeypatch):
        """The loop bound is a safety net, not a normal exit."""
        # Arrange: pretend every attempt yields a message
        parser = FIXParser()
        monkeypatch.setattr(parser, "_try_parse_message", FIXMessage)

        # Act
        with capture_logs() as logs:
            messages = parser.parse(b"x")

        # Assert: one per allowed iteration, and the event says why
        assert len(messages) == 11
        assert any(e["event"] == "parser.max_iterations" for e in logs)


class TestMalformedFields:
    """What the field scanner does with input that is not ``tag=value``."""

    def test_lenient_invalid_begin_string_without_a_terminator_is_dropped(self):
        """Nothing can be resynced from a stream with no SOH at all."""
        # Arrange
        parser = FIXParser(ParserConfig(strict=False))

        # Act
        messages = parser.parse(b"8=BAD")

        # Assert
        assert messages == []
        assert parser.buffer_size == 0

    def test_a_second_begin_string_is_rejected(self):
        """Tag 8 means one thing; a later 8= is corruption, not a field."""
        # Arrange
        parser = FIXParser()
        raw = _message("8=BAD")

        # Act & Assert
        with pytest.raises(FIXParseError, match="Invalid BeginString"):
            parser.parse(raw)

    def test_a_field_without_equals_is_a_parse_error(self):
        # Arrange
        parser = FIXParser()
        raw = _message("BADFIELD")

        # Act & Assert
        with pytest.raises(FIXParseError, match="Invalid field format"):
            parser.parse(raw)

    def test_a_non_numeric_tag_is_a_parse_error(self):
        # Arrange
        parser = FIXParser()
        raw = _message("abc=1")

        # Act & Assert
        with pytest.raises(FIXParseError, match="Invalid field"):
            parser.parse(raw)

    def test_lenient_mode_skips_both_kinds_of_bad_field(self):
        """One corrupt field must not cost the rest of the message."""
        # Arrange
        parser = FIXParser(ParserConfig(strict=False))
        raw = _message("BADFIELD", "abc=1", "58=still-here")

        # Act
        messages = parser.parse(raw)

        # Assert
        assert len(messages) == 1
        assert messages[0].get(58) == "still-here"

    def test_a_field_before_body_length_is_not_part_of_the_body(self):
        """Order is the protocol: nothing before 9= is body traffic."""
        # Arrange: a body tag where only header fields belong
        body = "".join(f"{field}\x01" for field in HEADER).encode("ascii")
        prefix = (
            b"8=FIX.4.4\x0111=EARLY\x019="
            + str(len(body)).encode("ascii")
            + b"\x01"
        )
        without_checksum = prefix + body
        checksum = sum(without_checksum) % 256
        raw = without_checksum + f"10={checksum:03d}\x01".encode("ascii")
        parser = FIXParser(ParserConfig(strict=False))

        # Act
        messages = parser.parse(raw)

        # Assert
        assert len(messages) == 1
        assert messages[0].has(11) is False

    def test_an_empty_message_is_rejected(self):
        """No tags at all is not a message, however it was framed."""
        # Arrange
        parser = FIXParser()

        # Act & Assert
        with pytest.raises(FIXParseError, match="Empty message"):
            parser._parse_message(b"")

    def test_a_message_over_the_tag_cap_is_skipped_in_lenient_mode(self):
        """A tag-flood is refused, and lenient mode recovers for the stream."""
        # Arrange
        parser = FIXParser(
            ParserConfig(strict=False, max_tags_per_message=2)
        )
        raw = _message("58=flood")

        # Act
        with capture_logs() as logs:
            messages = parser.parse(raw)

        # Assert
        assert messages == []
        assert any(e["event"] == "parser.error" for e in logs)


class TestChecksumFraming:
    """The checksum field is how the parser knows where a message ends."""

    @pytest.mark.parametrize(
        ("buffer", "position"),
        [
            (b"10=1", 0),  # too short to hold 10=XXX<SOH>
            (b"xxxxxxx", 0),  # not a checksum field at all
            (b"10=abc\x01", 0),  # non-numeric checksum
            (b"10=123X", 0),  # no SOH after the three digits
        ],
    )
    def test_an_invalid_checksum_shape_is_not_a_boundary(
        self, buffer, position
    ):
        # Arrange
        parser = FIXParser()
        parser._buffer = bytearray(buffer)

        # Act
        result = parser._find_checksum_field(position)

        # Assert
        assert result is None

    def test_a_well_formed_checksum_field_reports_its_end(self):
        # Arrange
        parser = FIXParser()
        parser._buffer = bytearray(b"10=000\x01")

        # Act
        result = parser._find_checksum_field(0)

        # Assert
        assert result == 7


class TestChecksumValidation:
    """Standalone checksum validation, strict and lenient."""

    def test_missing_checksum_is_an_error_in_strict_mode(self):
        # Arrange
        parser = FIXParser()

        # Act & Assert
        with pytest.raises(FIXParseError, match="No checksum tag"):
            parser.validate_checksum(b"8=FIX.4.4\x01")

    def test_missing_checksum_is_false_in_lenient_mode(self):
        # Arrange
        parser = FIXParser(ParserConfig(strict=False))

        # Act
        result = parser.validate_checksum(b"8=FIX.4.4\x01")

        # Assert
        assert result is False

    def test_a_non_numeric_checksum_is_an_error_in_strict_mode(self):
        # Arrange
        parser = FIXParser()

        # Act & Assert
        with pytest.raises(FIXParseError, match="Invalid checksum format"):
            parser.validate_checksum(b"8=FIX.4.4\x0110=abc\x01")

    def test_a_non_numeric_checksum_is_false_in_lenient_mode(self):
        # Arrange
        parser = FIXParser(ParserConfig(strict=False))

        # Act
        result = parser.validate_checksum(b"8=FIX.4.4\x0110=abc\x01")

        # Assert
        assert result is False


class TestBodyLengthValidation:
    """BodyLength cannot be checked when the frame itself is malformed."""

    def test_a_message_without_a_second_soh_returns_false(self):
        # Arrange
        parser = FIXParser()

        # Act
        result = parser.validate_body_length(b"8=FIX.4.4\x01", 0)

        # Assert
        assert result is False

    def test_a_checksum_before_the_body_returns_false(self):
        # Arrange
        parser = FIXParser()

        # Act
        result = parser.validate_body_length(b"10=000\x018=FIX.4.4\x01", 0)

        # Assert
        assert result is False


class TestGroupParsingEdges:
    """Count tags that are not usable counts stay flat, never guessed."""

    def test_a_non_numeric_count_is_not_a_group(self):
        # Arrange
        parser = FIXParser()
        raw = _message("268=abc", "269=0")

        # Act
        messages = parser.parse(raw)

        # Assert
        assert len(messages) == 1
        assert messages[0].group(268) == []

    def test_a_zero_count_is_not_a_group(self):
        # Arrange
        parser = FIXParser()
        raw = _message("268=0")

        # Act
        messages = parser.parse(raw)

        # Assert
        assert messages[0].group(268) == []

    def test_an_empty_field_inside_an_instance_is_ignored(self):
        """A double SOH must not terminate the instance."""
        # Arrange
        parser = FIXParser()
        raw = _message("268=1", "269=0", "", "270=1.5")

        # Act
        messages = parser.parse(raw)

        # Assert
        instance = messages[0].group(268)[0]
        assert instance.get(269) == "0"
        assert instance.get(270) == "1.5"

    def test_a_field_without_equals_ends_the_instance(self):
        # Arrange: lenient mode, so the stray field is skipped afterwards
        parser = FIXParser(ParserConfig(strict=False))
        raw = _message("268=1", "269=0", "BADFIELD", "270=1.5")

        # Act
        messages = parser.parse(raw)

        # Assert
        instance = messages[0].group(268)[0]
        assert instance.get(269) == "0"
        assert instance.get(270) == ""

    def test_a_non_numeric_tag_ends_the_instance(self):
        # Arrange
        parser = FIXParser(ParserConfig(strict=False))
        raw = _message("268=1", "269=0", "abc=1", "270=1.5")

        # Act
        messages = parser.parse(raw)

        # Assert
        instance = messages[0].group(268)[0]
        assert instance.get(269) == "0"
        assert instance.get(270) == ""

    def test_a_nested_count_that_is_not_a_number_is_malformed(
        self, monkeypatch
    ):
        """Nested groups are only as trustworthy as their count tag."""
        # Arrange: a synthetic outer group whose field is another group
        monkeypatch.setitem(GROUP_DEFS, 900, GroupDef(900, (901,)))
        monkeypatch.setitem(GROUP_DEFS, 901, GroupDef(901, (55,)))
        parser = FIXParser()
        raw = _message("900=1", "901=abc")

        # Act & Assert
        with pytest.raises(FIXParseError, match="Malformed repeating group"):
            parser.parse(raw)

    def test_a_truncated_nested_group_is_malformed(self, monkeypatch):
        # Arrange: outer says one inner instance, but the inner fields stop
        monkeypatch.setitem(GROUP_DEFS, 900, GroupDef(900, (901,)))
        monkeypatch.setitem(GROUP_DEFS, 901, GroupDef(901, (55,)))
        parser = FIXParser()
        raw = _message("900=1", "901=1", "54=1")

        # Act & Assert
        with pytest.raises(FIXParseError, match="Malformed repeating group"):
            parser.parse(raw)


class TestMessageValidation:
    """``validate_message`` reports every missing required tag."""

    def test_a_missing_msg_type_is_reported(self):
        # Arrange
        msg = FIXMessage.from_dict(
            {
                8: "FIX.4.4",
                9: "0",
                49: "CLIENT",
                56: "SERVER",
                34: "1",
                52: "20240101-00:00:00.000",
                10: "000",
            }
        )

        # Act
        errors = FIXParser().validate_message(msg)

        # Assert
        assert "Missing MsgType (tag 35)" in errors


def test_soh_is_the_documented_delimiter():
    """Pin the delimiter the helpers above encode against."""
    assert SOH == "\x01"
