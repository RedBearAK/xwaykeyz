"""
A GetProperty reply as an X server builds it, for fake windows in the tests.

python-xlib's Window.get_property(property, type, long_offset, long_length)
returns None for a property that is not set, or the reply with
property_type, format, value and bytes_after. The server returns the value
from byte 4 * long_offset, at most 4 * long_length bytes of it (whole items
of the format), and bytes_after is what the property holds past that, in
bytes. A type that does not match the requested one (other than
AnyPropertyType) gives the actual type and format, no value, and bytes_after
of the whole length. An offset past the end is BadValue.
"""
from array import array

from Xlib import X


class PropertyReply:
    def __init__(self, property_type, fmt, value, bytes_after):
        self.property_type  = property_type
        self.format         = fmt
        self.value          = value
        self.bytes_after    = bytes_after


class OffsetPastTheEnd(Exception):
    """Stands in for the BadValue the server sends for an offset past the end."""


def property_reply(property_type, fmt, value, requested_type, long_offset, long_length):
    """The reply to GetProperty for a property of this type, format (8, 16 or
    32) and value (bytes for format 8, a sequence of numbers otherwise)."""
    item_size = fmt // 8
    size = len(value) * (1 if fmt == 8 else item_size)
    if requested_type != X.AnyPropertyType and requested_type != property_type:
        return PropertyReply(property_type, fmt, value[:0], size)
    start = 4 * long_offset
    if start > size:
        raise OffsetPastTheEnd(f'offset {long_offset} past a value of {size} bytes')
    length = min(size - start, 4 * long_length)
    if fmt == 8:
        part = bytes(value[start:start + length])
    else:
        part = array('H' if fmt == 16 else 'I', value[start // item_size:(start + length) // item_size])
    return PropertyReply(property_type, fmt, part, size - start - length)

# End of file #
