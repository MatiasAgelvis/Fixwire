"""Repeating groups: definitions, the instance model, and encoding.

The spec fidelity claim matters here: field order inside an instance is not
free-form, and an unknown count tag must be an error rather than a flat parse
that silently collapses duplicate tags.
"""

import pytest

from fixwire.core.groups import GROUP_DEFS, FIXGroup, GroupDef, definition_for
from fixwire.core.tags import Tags


def _party() -> FIXGroup:
    group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))
    group[Tags.PARTY_ID] = "BRK01"
    group[Tags.PARTY_ID_SOURCE] = "D"
    group[Tags.PARTY_ROLE] = "1"
    return group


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
