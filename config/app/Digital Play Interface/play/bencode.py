"""Bencoding (BitTorrent's format: .torrent and qBittorrent's .fastresume files): decode() and
encode(), byte strings kept as bytes (names may be any encoding; keys too)."""


class BencodeError(ValueError):
    pass


def decode(data: bytes):
    value, end = _decode(data, 0)
    if end != len(data):
        raise BencodeError("Trailing data")
    return value


def _decode(data: bytes, i: int):
    try:
        c = data[i:i + 1]
        if c == b"i":
            end = data.index(b"e", i)
            return int(data[i + 1:end]), end + 1
        if c == b"l":
            i, out = i + 1, []
            while data[i:i + 1] != b"e":
                value, i = _decode(data, i)
                out.append(value)
            return out, i + 1
        if c == b"d":
            i, out = i + 1, {}
            while data[i:i + 1] != b"e":
                key, i = _decode(data, i)
                out[key], i = _decode(data, i)
            return out, i + 1
        colon = data.index(b":", i)
        start = colon + 1
        end = start + int(data[i:colon])
        if end > len(data):
            raise BencodeError("String past the end")
        return data[start:end], end
    except (ValueError, IndexError) as e:
        raise BencodeError(f"Not bencoded at {i}: {e}") from e


def encode(value) -> bytes:
    out: list[bytes] = []
    _encode(value, out)
    return b"".join(out)


def _encode(value, out: list[bytes]):
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        out.append(b"i%de" % value)
    elif isinstance(value, (bytes, str)):
        raw = value.encode() if isinstance(value, str) else value
        out.append(b"%d:" % len(raw))
        out.append(raw)
    elif isinstance(value, list):
        out.append(b"l")
        for item in value:
            _encode(item, out)
        out.append(b"e")
    elif isinstance(value, dict):
        out.append(b"d")
        for key in sorted(value, key=lambda k: k.encode() if isinstance(k, str) else k):  # Keys sorted (the spec)
            _encode(key, out)
            _encode(value[key], out)
        out.append(b"e")
    else:
        raise BencodeError(f"Can't encode {type(value).__name__}")
