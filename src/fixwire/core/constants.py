"""FIX Protocol Constants."""

# FIX field delimiter (ASCII SOH - Start of Heading)
SOH = "\x01"

# The only protocol version this engine speaks. Tag 8 carries it, and a
# session refuses any other value: the same tag numbers mean different
# things in different versions, so a message that parses may still be
# uninterpretable. Serialization and the inbound gate both read this.
BEGIN_STRING = "FIX.4.4"
