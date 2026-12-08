"""Repeating groups: definitions, the instance model, and encoding.

The spec fidelity claim matters here: field order inside an instance is not
free-form, and an unknown count tag must be an error rather than a flat parse
that silently collapses duplicate tags.
"""

import pytest

from fixwire.core.groups import GROUP_DEFS, FIXGroup, GroupDef, definition_for
from fixwire.core.message import FIXMessage
from fixwire.core.parser import FIXParseError, FIXParser, ParserConfig
from fixwire.core.tags import MsgType, Tags


def _party() -> FIXGroup:
    group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))
    group[Tags.PARTY_ID] = "BRK01"
    group[Tags.PARTY_ID_SOURCE] = "D"
    group[Tags.PARTY_ROLE] = "1"
    return group


def _order_with_parties() -> FIXMessage:
    msg = FIXMessage()
    msg.msg_type = MsgType.NEW_ORDER_SINGLE
    msg.sender = "CLIENT"
    msg.target = "SERVER"
    msg.sequence = 1
    first = msg.add_group(Tags.NO_PARTY_IDS)
    first[Tags.PARTY_ID] = "BRK01"
    first[Tags.PARTY_ROLE] = "1"
    second = msg.add_group(Tags.NO_PARTY_IDS)
    second[Tags.PARTY_ID] = "BRK02"
    second[Tags.PARTY_ROLE] = "3"
    return msg


def _recount(raw: bytes, count: int) -> bytes:
    """Rewrite the party count and fix the checksum, to fake a bad message."""
    body = raw.replace(b"453=2\x01", f"453={count}\x01".encode(), 1)
    body = body[: body.rfind(b"10=")]
    return body + f"10={sum(body) % 256:03d}\x01".encode()


class TestDefinitions:
    def test_a_known_count_tag_returns_its_definition(self):
        definition = definition_for(Tags.NO_PARTY_IDS)

        assert definition.count_tag == Tags.NO_PARTY_IDS
        assert Tags.PARTY_ID in definition.fields

    def test_an_unknown_count_tag_is_an_error_not_a_guess(self):
        """Guessing instance boundaries would corrupt the rest of the message."""
        with pytest.raises(ValueError, match="not a known repeating group"):
            definition_for(9999)

    def test_a_count_tag_cannot_be_a_field_of_itself(self):
        with pytest.raises(ValueError, match="own count tag"):
            GroupDef(Tags.NO_MD_ENTRIES, (Tags.MD_ENTRY_TYPE, Tags.NO_MD_ENTRIES))

    def test_an_empty_group_is_not_a_group(self):
        with pytest.raises(ValueError, match="no fields"):
            GroupDef(Tags.NO_MD_ENTRIES, ())

    def test_the_registry_key_matches_the_definition(self):
        for count_tag, definition in GROUP_DEFS.items():
            assert definition.count_tag == count_tag

    def test_definitions_do_not_repeat_a_field(self):
        for definition in GROUP_DEFS.values():
            assert len(set(definition.fields)) == len(definition.fields)

    def test_the_first_field_is_the_spec_mandated_one(self):
        """Instance boundaries depend on it, so pin the spec's first field."""
        assert definition_for(Tags.NO_MD_ENTRIES).fields[0] == Tags.MD_ENTRY_TYPE
        assert definition_for(Tags.NO_RELATED_SYM).fields[0] == Tags.SYMBOL
        assert definition_for(Tags.NO_MSG_TYPES).fields[0] == Tags.REF_MSG_TYPE
        assert definition_for(Tags.NO_PARTY_IDS).fields[0] == Tags.PARTY_ID


class TestInstance:
    def test_fields_are_readable(self):
        group = _party()

        assert group[Tags.PARTY_ID] == "BRK01"
        assert group.get(Tags.PARTY_ROLE) == "1"
        assert group.get(Tags.CURRENCY) == ""
        assert group.has(Tags.PARTY_ID)
        assert not group.has(Tags.CURRENCY)

    def test_items_follow_spec_order_not_insertion_order(self):
        group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))
        group[Tags.PARTY_ROLE] = "1"
        group[Tags.PARTY_ID] = "BRK01"

        assert [tag for tag, _ in group.items()] == [
            Tags.PARTY_ID,
            Tags.PARTY_ROLE,
        ]
        # Encoding must agree with the spec order, not with how it was built.
        assert group.encode() == b"448=BRK01\x01452=1\x01"

    def test_an_unknown_field_is_refused(self):
        """A proprietary tag needs a definition, not a typo-shaped guess."""
        group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))

        with pytest.raises(ValueError, match="not a field of group"):
            group[Tags.CURRENCY] = "USD"

    def test_the_count_tag_belongs_to_the_parent_not_the_instance(self):
        group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))

        with pytest.raises(ValueError, match="not a field of group"):
            group[Tags.NO_PARTY_IDS] = 1

    def test_get_int_reads_a_number_and_defaults_otherwise(self):
        group = _party()

        assert group.get_int(Tags.PARTY_ROLE) == 1
        assert group.get_int(Tags.CURRENCY, -1) == -1

    def test_encode_writes_spec_order_with_a_trailing_soh(self):
        assert _party().encode() == b"448=BRK01\x01447=D\x01452=1\x01"

    def test_encode_skips_fields_that_are_not_set(self):
        group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))
        group[Tags.PARTY_ID] = "BRK01"

        assert group.encode() == b"448=BRK01\x01"


class TestNesting:
    def test_nested_instances_encode_after_their_count(self, monkeypatch):
        parent = GroupDef(9100, (9101, 9102))
        child = GroupDef(9102, (9103,))
        monkeypatch.setitem(GROUP_DEFS, 9100, parent)
        monkeypatch.setitem(GROUP_DEFS, 9102, child)

        group = FIXGroup(definition_for(9100))
        group[9101] = "top"
        group.add_group(9102)[9103] = "x"
        group.add_group(9102)[9103] = "y"

        assert group.encode() == (
            b"9101=top\x019102=2\x019103=x\x019103=y\x01"
        )
        assert [instance[9103] for instance in group.group(9102)] == ["x", "y"]

    def test_a_group_without_nested_instances_has_none(self):
        assert _party().group(Tags.NO_PARTY_IDS) == []

    def test_add_group_on_a_scalar_field_explains_itself(self):
        group = FIXGroup(definition_for(Tags.NO_MD_ENTRIES))

        with pytest.raises(ValueError, match="not a known repeating group"):
            group.add_group(Tags.SYMBOL)

    def test_add_group_outside_the_definition_is_refused(self):
        group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))

        with pytest.raises(ValueError, match="not a field of group"):
            group.add_group(Tags.CURRENCY)


class TestMessageIntegration:
    def test_add_group_keeps_the_count_tag_in_step(self):
        msg = _order_with_parties()

        assert msg.get(Tags.NO_PARTY_IDS) == "2"
        assert len(msg.group(Tags.NO_PARTY_IDS)) == 2

    def test_groups_serialize_after_their_count_tag(self):
        """The wire format is count-then-members, not count-then-trailer."""
        raw = _order_with_parties().serialize()

        assert raw.index(b"453=2\x01") < raw.index(b"448=BRK01\x01")
        assert raw.index(b"448=BRK02\x01") < raw.index(b"10=")

    def test_a_strict_parse_accepts_the_generated_length_and_checksum(self):
        """Strict parse rejects a wrong 9= or 10=, so this proves both."""
        parsed = FIXParser().parse(_order_with_parties().serialize())

        assert len(parsed) == 1

    def test_round_trip_preserves_the_instances(self):
        [parsed] = FIXParser().parse(_order_with_parties().serialize())

        parties = parsed.group(Tags.NO_PARTY_IDS)
        assert [party[Tags.PARTY_ID] for party in parties] == ["BRK01", "BRK02"]
        assert [party[Tags.PARTY_ROLE] for party in parties] == ["1", "3"]
        assert parsed.get(Tags.NO_PARTY_IDS) == "2"

    def test_market_data_entries_do_not_collapse(self):
        """The flat-dict bug: two entries used to leave only the last price."""
        msg = FIXMessage()
        msg.msg_type = MsgType.MARKET_DATA_SNAPSHOT_FULL_REFRESH
        msg.sender = "SERVER"
        msg.target = "CLIENT"
        msg.sequence = 1
        bid = msg.add_group(Tags.NO_MD_ENTRIES)
        bid[Tags.MD_ENTRY_TYPE] = "0"
        bid[Tags.MD_ENTRY_PX] = "1.1000"
        ask = msg.add_group(Tags.NO_MD_ENTRIES)
        ask[Tags.MD_ENTRY_TYPE] = "1"
        ask[Tags.MD_ENTRY_PX] = "1.1005"

        [parsed] = FIXParser().parse(msg.serialize())

        prices = [
            entry[Tags.MD_ENTRY_PX]
            for entry in parsed.group(Tags.NO_MD_ENTRIES)
        ]
        assert prices == ["1.1000", "1.1005"]

    def test_copy_is_deep_and_clear_drops_groups(self):
        msg = _order_with_parties()
        duplicate = msg.copy()

        duplicate.group(Tags.NO_PARTY_IDS)[0][Tags.PARTY_ID] = "CHANGED"
        assert msg.group(Tags.NO_PARTY_IDS)[0][Tags.PARTY_ID] == "BRK01"

        msg.clear()
        assert msg.group(Tags.NO_PARTY_IDS) == []


class TestMalformedGroups:
    def test_a_truncated_group_is_an_error_in_strict_mode(self):
        raw = _recount(_order_with_parties().serialize(), 3)

        with pytest.raises(FIXParseError, match="Malformed repeating group 453"):
            FIXParser().parse(raw)

    def test_a_truncated_group_degrades_to_flat_in_lenient_mode(self):
        """Lenient parsing keeps the bytes readable instead of dropping them."""
        raw = _recount(_order_with_parties().serialize(), 3)

        [parsed] = FIXParser(ParserConfig(strict=False)).parse(raw)

        assert parsed.group(Tags.NO_PARTY_IDS) == []
        assert parsed.get(Tags.NO_PARTY_IDS) == "3"
        assert parsed.get(Tags.PARTY_ID) == "BRK02"

    def test_an_unknown_count_tag_stays_flat(self):
        """Without a definition the boundaries are unknowable; do not guess."""
        msg = FIXMessage()
        msg.msg_type = MsgType.MARKET_DATA_SNAPSHOT_FULL_REFRESH
        msg.sender = "SERVER"
        msg.target = "CLIENT"
        msg.sequence = 1
        msg[9999] = "1"
        msg[Tags.MD_ENTRY_TYPE] = "0"
        msg[Tags.MD_ENTRY_PX] = "1.1"

        [parsed] = FIXParser().parse(msg.serialize())

        assert parsed.group(9999) == []
        assert parsed.get(9999) == "1"
        assert parsed.get(Tags.MD_ENTRY_PX) == "1.1"

    def test_nested_groups_round_trip(self, monkeypatch):
        monkeypatch.setitem(GROUP_DEFS, 9100, GroupDef(9100, (9101, 9102)))
        monkeypatch.setitem(GROUP_DEFS, 9102, GroupDef(9102, (9103,)))
        msg = FIXMessage()
        msg.msg_type = MsgType.NEW_ORDER_SINGLE
        msg.sender = "CLIENT"
        msg.target = "SERVER"
        msg.sequence = 1
        parent = msg.add_group(9100)
        parent[9101] = "top"
        parent.add_group(9102)[9103] = "x"
        parent.add_group(9102)[9103] = "y"

        [parsed] = FIXParser().parse(msg.serialize())

        [instance] = parsed.group(9100)
        assert instance[9101] == "top"
        assert [child[9103] for child in instance.group(9102)] == ["x", "y"]
