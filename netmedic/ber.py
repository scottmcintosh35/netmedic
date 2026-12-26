"""BER, the way SNMP and LDAP write their messages: tag, length, content."""


def ber(tag, body):
    n = len(body)
    head = bytes([n]) if n < 128 else bytes([0x80 | (n.bit_length() + 7) // 8]) + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + head + body


def ber_int(v, tag=2):
    return ber(tag, v.to_bytes(v.bit_length() // 8 + 1, "big", signed=True))


def ber_read(b, off=0):
    """(tag, content, where the next one begins). Raises IndexError if something is missing."""
    tag, n = b[off], b[off + 1]
    off += 2
    if n & 128:
        size = n & 127
        n = int.from_bytes(b[off:off + size], "big")
        off += size
    if off + n > len(b):
        raise IndexError("short")
    return tag, b[off:off + n], off + n


def ber_items(b):
    off = 0
    while off < len(b):
        tag, body, off = ber_read(b, off)
        yield tag, body
