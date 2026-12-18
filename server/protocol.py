"""LAVA Online wire codec.

Reverse-engineered from res/main.swf (AS2):
  lol.server.CSMessage.toString  -> encoding
  lol.server.SCDataParser.parse  -> decoding

Frame: "<name>;<key>=<value>;..." terminated by NUL, CP1251 on the wire.
Value type is signalled by the first character of the value.
"""

# Flash decodes XMLSocket traffic as UTF-8 unless System.useCodepage is on,
# and this client only sets that inside one rarely taken branch of its login
# screen. The convertToCP1251 helper it carries belongs to MD5rus and is
# only about what gets hashed, not what travels. Sending cp1251 here left
# the client parsing a Cyrillic name into rubbish: the parser advances its
# cursor by the character length of each string it reads, so a value that
# decodes to a different length than it was written slides every field
# after it out of place.
ENCODING = "utf-8"
TERM = b"\x00"


class Str(str):
    """Force @string@ encoding for a value that looks numeric."""


class Hex(int):
    """Force H-prefixed hex encoding."""


class BigUInt(str):
    """Force x-prefixed big-unsigned encoding (kept as text, per client)."""


class RawList(list):
    """A list of strings sent the way the client reads string lists back:
    |@a@|@b@| with NO escaping.

    A scalar @string@ goes through XMLString.unescape on arrival
    (SCDataParser.getStringData), but the items of a string list do not:
    getStringListData only cuts the text between "|@" and "@|;" on "@|@"
    and hands the pieces over as they are. An escaped item would reach the
    screen as "O%27Neil", and the client's own-row checks, which compare a
    list's names with the gamer's unescaped one, would miss. So these go
    raw -- and raw, an item must not hold what ends or splits the list, or
    what the frame parser walks by (SCDataParser.parse looks for the next
    ";" and "=" straight through a list). The caller keeps them out
    (clans.list_safe); one that slips through is refused here, never sent.
    """

    UNSAFE = (";", "=", "@", "|")


class Repeated(list):
    """Every value of a key that occurred more than once in one frame.

    CSMessage.addProp(name, value, duplicateName) writes the original name
    to the wire and uses duplicateName only as the propList key, so a mail
    with three attachments goes out as "sndml;item=x..;item=x..;item=x..;"
    and a bulk delete as "rmvml;id=x..;id=x..;". A plain dict kept only the
    last one. A key seen once decodes exactly as before; the marker class is
    what tells a repeated scalar apart from a value that was a |list| itself.
    """


def every(params, key):
    """All values sent under a key, as a list, however many times it came."""
    if key not in params:
        return []
    v = params[key]
    return list(v) if isinstance(v, Repeated) else [v]


# --- escaping (lol.server.XMLString) -------------------------------------
# Verbatim from the client's escape table. Note the oddity: a double quote
# maps to %5C, the percent-encoding of a BACKSLASH, not %22. Reproducing the
# quirk is mandatory, since the client decodes %5C back into a double quote.
# "@" must be escaped or it would terminate an @string@ value early.
ESCAPES = [
    ("%", "%25"),   # first on encode, last on decode
    ("<", "%3C"),
    (">", "%3E"),
    ("'", "%27"),
    ('"', "%5C"),
    ("&", "%26"),
    ("@", "%40"),
]
_ESC_MAP = dict(ESCAPES)
_UNESC_MAP = {v: k for k, v in ESCAPES}


def escape(s):
    """Per-character escape, matching XMLString.escape()."""
    return "".join(_ESC_MAP.get(ch, ch) for ch in s)


def unescape(s):
    """Single left-to-right pass, so an escaped percent cannot be re-decoded."""
    out, i, n = [], 0, len(s)
    while i < n:
        if s[i] == "%" and i + 3 <= n and s[i:i + 3] in _UNESC_MAP:
            out.append(_UNESC_MAP[s[i:i + 3]])
            i += 3
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


# --- encoding ------------------------------------------------------------
def _enc_value(v):
    if isinstance(v, Hex):
        return "H%X" % int(v)
    if isinstance(v, BigUInt):
        return "x%s" % v
    if isinstance(v, Str):
        return "@%s@" % escape(v)
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return "%g" % v if isinstance(v, float) else str(v)
    if isinstance(v, RawList):
        if not v:
            return "|"
        for x in v:
            if any(c in str(x) for c in RawList.UNSAFE):
                raise ValueError("unsafe item in a raw string list: %r" % (x,))
        return "|" + "|".join("@%s@" % x for x in v) + "|"
    if isinstance(v, (list, tuple)):
        if not v:
            return "|"
        first = v[0]
        if isinstance(first, BigUInt):
            return "|" + "|".join("x%s" % x for x in v) + "|"
        if isinstance(first, str):
            return "|" + "|".join("@%s@" % escape(x) for x in v) + "|"
        return "|" + "|".join(str(x) for x in v) + "|"
    return "@%s@" % escape(str(v))


def encode(*_cmd, **params):
    """Build a frame body (no NUL terminator).

    The command name is positional so that a protocol parameter literally
    called "name" (e.g. ah_search) cannot collide with it.
    """
    name = _cmd[0]
    out = name + ";"
    for k, v in params.items():
        out += "%s=%s;" % (k, _enc_value(v))
    return out


def frame(*_cmd, **params):
    """Build a complete NUL-terminated wire frame."""
    return encode(_cmd[0], **params).encode(ENCODING, "replace") + TERM


class FrameBatch:
    """Immutable bytes shared only within one broadcast, after recipient filters."""
    def __init__(self):
        self.frames = {}
        self.bytes = 0

    def frame(self, command, params):
        if len(params) > 32:
            return frame(command, **params)
        if command == 'userMove' and tuple(params) == ('id', 'path', 'step_ms'):
            # Only cache a short, plain integer path after recipient filters.
            # Snapshot its contents, not list identity. The four-part key is
            # disjoint from both scalar key shapes below.
            actor, path, phase = params.values()
            if (type(actor) is int and type(phase) is int and type(path) is list
                    and len(path) <= 64 and all(type(cell) is int for cell in path)):
                return self._cached(command, params, (command, actor, tuple(path), phase))
            return frame(command, **params)
        # Most combat messages contain only plain integers. Keep field order
        # and a distinct key shape: bool, Hex and floats must never alias int.
        for value in params.values():
            if type(value) is not int:
                break
        else:
            return self._cached(command, params, (command, tuple(params), tuple(params.values())))
        parts = []
        for key, value in params.items():
            kind = type(value)
            if kind not in (int, float, bool, str, Str, BigUInt, Hex):
                return frame(command, **params)
            if isinstance(value, str) and len(value) > 4096:
                return frame(command, **params)
            # bool/int and Hex/BigUInt/Str have different wire encodings.
            # Float hex also distinguishes negative zero from positive zero.
            parts.append((key, kind, value.hex() if kind is float else value))
        return self._cached(command, params, (command, tuple(parts)))

    def _cached(self, command, params, key):
        data = self.frames.get(key)
        if data is None:
            data = frame(command, **params)
            if len(self.frames) < 64 and self.bytes + len(data) <= 256 * 1024:
                self.frames[key] = data
                self.bytes += len(data)
        return data


# --- decoding ------------------------------------------------------------
def _dec_list(src, i):
    """src[i] == '|'. Returns (value, index just past the closing '|;')."""
    nxt = src[i + 1] if i + 1 < len(src) else ";"
    if nxt == ";":
        return [], i + 1
    if nxt == "@":
        end = src.index("@|;", i)
        body = src[i + 2:end]
        return [unescape(x) for x in body.split("@|@")], end + 2
    end = src.index("|;", i)
    body = src[i + 1:end]
    parts = body.split("|")
    if nxt == "x":
        return [p[1:] for p in parts], end + 1
    return [float(p) if "." in p else int(p) for p in parts], end + 1


def _put(params, key, value):
    """Store a decoded value; a key seen again collects into a Repeated."""
    if key not in params:
        params[key] = value
    elif isinstance(params[key], Repeated):
        params[key].append(value)
    else:
        params[key] = Repeated([params[key], value])


def decode(src):
    """Parse a frame body into (name, params dict)."""
    if isinstance(src, bytes):
        src = src.decode(ENCODING, "replace")
    semi = src.find(";")
    if semi < 0:
        return src, {}
    name = src[:semi]
    params = {}
    i = semi + 1
    n = len(src)
    while i < n:
        eq = src.find("=", i)
        if eq < 0:
            break
        key = src[i:eq]
        j = eq + 1
        if j >= n:
            break
        c = src[j]
        if c == "@":
            end = src.index("@;", j + 1)
            _put(params, key, unescape(src[j + 1:end]))
            i = end + 2
        elif c in "Hh":
            end = src.index(";", j)
            _put(params, key, int(src[j + 1:end], 16))
            i = end + 1
        elif c == "x":
            end = src.index(";", j)
            _put(params, key, BigUInt(src[j + 1:end]))
            i = end + 1
        elif c == "|":
            value, end = _dec_list(src, j)
            _put(params, key, value)
            i = end + 1
        else:
            end = src.index(";", j)
            raw = src[j:end]
            _put(params, key,
                 float(raw) if ("." in raw or "e" in raw.lower()) else int(raw))
            i = end + 1
    return name, params


class FrameTooLarge(ValueError):
    """A peer exceeded the configured per-frame byte limit."""


class FrameReader:
    """Accumulates bytes, yields complete NUL-delimited frames."""

    def __init__(self, policy=False, *, max_frame_bytes=None):
        if max_frame_bytes is not None and (
                not isinstance(max_frame_bytes, int)
                or isinstance(max_frame_bytes, bool) or max_frame_bytes < 1):
            raise ValueError("max_frame_bytes must be a positive integer or None")
        self._buf = b""
        self._policy = policy
        self._max_frame_bytes = max_frame_bytes

    def feed(self, data):
        self._buf += data
        out = []
        while True:
            # Flash also probes the game socket. TCP can split the XML or
            # combine it with hello; the probe need not end with NUL.
            if self._policy and self._buf.startswith(b"<policy-file-request/>"):
                probe = b"<policy-file-request/>"
                out.append(probe)
                self._buf = self._buf[len(probe):]
                continue
            end = self._buf.find(TERM)
            size = len(self._buf) if end < 0 else end
            if self._max_frame_bytes is not None and size > self._max_frame_bytes:
                # Drop the retained bytes before the connection is closed.
                # Never include packet contents, which may contain credentials.
                self._buf = b""
                raise FrameTooLarge("frame exceeds %d bytes" % self._max_frame_bytes)
            if end < 0:
                break
            raw, self._buf = self._buf[:end], self._buf[end + 1:]
            if raw:
                out.append(raw)
        return out
