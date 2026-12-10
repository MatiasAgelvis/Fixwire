"""Repeating groups: FIX's way of putting a list inside a message.

A group is a count tag (``NoMDEntries`` 268) followed by that many
instances. Each instance is an ordered set of fields, and an instance may
itself contain a nested group. The encoding is not self-describing: the wire
carries no per-instance terminator, so knowing where one instance ends and
the next begins requires the spec's field list.

That list lives in ``GROUP_DEFS``: per count tag, the fields of one instance
in spec order. Adding support for another message type means adding its
entry — there is deliberately no attempt to model all of FIX 4.4 here.

This module owns the instance model and its encoding. ``FIXMessage`` and
``FIXParser`` integration is a separate slice.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from fixwire.core.constants import SOH
from fixwire.core.tags import Tags


@dataclass(frozen=True)
class GroupDef:
    """One repeating group, as the spec defines it."""

    count_tag: int
    """The field that carries the number of instances."""

    fields: tuple[int, ...]
    """One instance's fields, in the order the spec lists them."""

    def __post_init__(self) -> None:
        if not self.fields:
            raise ValueError(f"group {self.count_tag} has no fields")
        if self.count_tag in self.fields:
            raise ValueError(
                f"group {self.count_tag} lists its own count tag as a field"
            )


# Only the groups the engine can actually use today. Every entry is a
# deliberate, testable claim about the spec; unknown count tags are an error
# rather than a silent flat parse.
GROUP_DEFS: dict[int, GroupDef] = {
    Tags.NO_RELATED_SYM: GroupDef(
        Tags.NO_RELATED_SYM,
        (
            Tags.SYMBOL,
            Tags.SECURITY_ID,
            Tags.SECURITY_ID_SOURCE,
            Tags.SECURITY_TYPE,
        ),
    ),
    Tags.NO_MD_ENTRY_TYPES: GroupDef(
        Tags.NO_MD_ENTRY_TYPES,
        (Tags.MD_ENTRY_TYPE,),
    ),
    Tags.NO_MD_ENTRIES: GroupDef(
        Tags.NO_MD_ENTRIES,
        (
            Tags.MD_ENTRY_TYPE,
            Tags.MD_ENTRY_ID,
            Tags.MD_ENTRY_PX,
            Tags.MD_ENTRY_SIZE,
            Tags.MD_ENTRY_DATE,
            Tags.MD_ENTRY_TIME,
            Tags.MD_UPDATE_ACTION,
            Tags.SYMBOL,
            Tags.CURRENCY,
        ),
    ),
    Tags.NO_MSG_TYPES: GroupDef(
        Tags.NO_MSG_TYPES,
        (Tags.REF_MSG_TYPE, Tags.MSG_DIRECTION),
    ),
    Tags.NO_PARTY_IDS: GroupDef(
        Tags.NO_PARTY_IDS,
        (Tags.PARTY_ID, Tags.PARTY_ID_SOURCE, Tags.PARTY_ROLE),
    ),
}


def definition_for(count_tag: int) -> GroupDef:
    """Return the definition for a count tag.

    Raises:
        ValueError: The tag is not a known repeating group. Extend
            ``GROUP_DEFS`` rather than guessing the instance boundaries.
    """
    try:
        return GROUP_DEFS[count_tag]
    except KeyError:
        raise ValueError(
            f"tag {count_tag} is not a known repeating group; add it to "
            "GROUP_DEFS with its instance fields"
        ) from None


class FIXGroup:
    """One instance of a repeating group.

    Usage:
        group = FIXGroup(definition_for(Tags.NO_PARTY_IDS))
        group[Tags.PARTY_ID] = "BRK01"
        group[Tags.PARTY_ROLE] = "1"

        msg.set(Tags.NO_PARTY_IDS, 1)   # the parent writes the count
        raw += group.encode()
    """

    def __init__(self, definition: GroupDef) -> None:
        self.definition = definition
        self._tags: OrderedDict[int, str] = OrderedDict()
        self._groups: dict[int, list[FIXGroup]] = {}

    @property
    def count_tag(self) -> int:
        """The group's count tag, for messages about this instance."""
        return self.definition.count_tag

    def set(self, tag: int, value: Any) -> None:
        """Set a field of this instance.

        Raises:
            ValueError: The tag is not one of the group's fields. Custom
                fields need a dictionary entry, so a typo cannot produce a
                group the peer will misread.
        """
        field = int(tag)
        if field == self.count_tag or field not in self.definition.fields:
            raise ValueError(
                f"tag {field} is not a field of group {self.count_tag}; "
                "extend GROUP_DEFS for a proprietary field"
            )
        self._tags[field] = str(value)

    def __setitem__(self, tag: int, value: Any) -> None:
        self.set(tag, value)

    def get(self, tag: int, default: str = "") -> str:
        """Return a field's value, or ``default`` when absent."""
        return self._tags.get(int(tag), default)

    def __getitem__(self, tag: int) -> str:
        return self._tags[int(tag)]

    def get_int(self, tag: int, default: int = 0) -> int:
        """Return a field as an integer, or ``default`` when absent/invalid."""
        try:
            return int(self._tags[int(tag)])
        except (KeyError, ValueError):
            return default

    def has(self, tag: int) -> bool:
        """Whether the instance carries this field."""
        return int(tag) in self._tags

    def items(self) -> list[tuple[int, str]]:
        """Scalar fields in spec order, skipping any that are not set."""
        return [
            (tag, self._tags[tag])
            for tag in self.definition.fields
            if tag in self._tags
        ]

    def group(self, count_tag: int) -> list[FIXGroup]:
        """Nested instances of ``count_tag``; empty when there are none."""
        return list(self._groups.get(int(count_tag), ()))

    def add_group(self, count_tag: int) -> FIXGroup:
        """Append a nested instance and return it.

        Raises:
            ValueError: The tag is not a nested group of this instance.
        """
        field = int(count_tag)
        if field not in self.definition.fields:
            raise ValueError(
                f"tag {field} is not a field of group {self.count_tag}"
            )
        child = FIXGroup(definition_for(field))
        self._groups.setdefault(field, []).append(child)
        self._tags[field] = str(len(self._groups[field]))
        return child

    def attach_group(self, count_tag: int, instances: list[FIXGroup]) -> None:
        """Attach already-parsed nested instances.

        The count is derived from the list, so the parent's count tag always
        agrees with what ``encode()`` will write.
        """
        field = int(count_tag)
        self._groups[field] = list(instances)
        self._tags[field] = str(len(instances))

    def copy(self) -> FIXGroup:
        """Deep copy: fields and nested instances."""
        duplicate = FIXGroup(self.definition)
        duplicate._tags = self._tags.copy()
        duplicate._groups = {
            tag: [instance.copy() for instance in instances]
            for tag, instances in self._groups.items()
        }
        return duplicate

    def encode(self) -> bytes:
        """Encode the instance, without its count tag and without a trailer.

        Fields appear in spec order. Nested groups are written as their count
        tag followed by their instances, in the position their field occupies.
        """
        parts: list[bytes] = []
        for tag in self.definition.fields:
            field = int(tag)
            children = self._groups.get(field)
            if children:
                parts.append(
                    f"{field}={len(children)}{SOH}".encode("ascii")
                )
                parts.extend(child.encode() for child in children)
            elif field in self._tags:
                parts.append(
                    f"{field}={self._tags[field]}{SOH}".encode("ascii")
                )
        return b"".join(parts)
