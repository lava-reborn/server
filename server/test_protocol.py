"""Codec tests derived from lol.server.SCDataParser semantics."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from protocol import (decode, encode, frame, FrameReader, FrameTooLarge, Str, Hex,
                      BigUInt, Repeated, every, escape, unescape)

from testkit import check, fails  # noqa: E402


# --- decoding, per SCDataParser.getData dispatch ---
check("digit", decode("cmdAck;res=0;"), ("cmdAck", {"res": 0}))
check("negative", decode("x;v=-42;"), ("x", {"v": -42}))
check("string", decode("a;name=@Vasya@;"), ("a", {"name": "Vasya"}))
check("string with ;", decode("a;t=@a;b@;"), ("a", {"t": "a;b"}))
check("two strings", decode("a;x=@p@;y=@q@;"), ("a", {"x": "p", "y": "q"}))
check("hex", decode("a;c=HFF00AA;"), ("a", {"c": 0xFF00AA}))
check("biguint", decode("a;id=x4294967296;"), ("a", {"id": "4294967296"}))
check("empty list", decode("a;l=|;"), ("a", {"l": []}))
check("digit list", decode("a;l=|1|2|3|;"), ("a", {"l": [1, 2, 3]}))
check("string list", decode("a;l=|@a@|@b@|;"), ("a", {"l": ["a", "b"]}))
check("biguint list", decode("a;l=|x10|x20|;"), ("a", {"l": ["10", "20"]}))
check("mixed", decode("lenter;id=7;name=@Zone@;pos=|3|4|;"),
      ("lenter", {"id": 7, "name": "Zone", "pos": [3, 4]}))
check("no params", decode("logout;"), ("logout", {}))

# --- encoding ---
check("enc hello", encode("hello", minor=2, major=0), "hello;minor=2;major=0;")
check("enc login", encode("login", hash=Str("abc123")), "login;hash=@abc123@;")
check("enc ack", encode("cmdAck", res=0), "cmdAck;res=0;")
check("enc hex", encode("a", c=Hex(0xFF00AA)), "a;c=HFF00AA;")
check("enc list", encode("a", l=[1, 2, 3]), "a;l=|1|2|3|;")
check("enc strlist", encode("a", l=["a", "b"]), "a;l=|@a@|@b@|;")
check("enc empty", encode("a", l=[]), "a;l=|;")

# --- round trip ---
for name, params in [
    ("lenter", {"id": 7, "name": "Zone", "pos": [3, 4]}),
    ("userMsg", {"to": "Vasya", "group": 1, "entry": "hi & bye"}),
    ("cmdAck", {"res": 0}),
]:
    enc = encode(name, **{k: (Str(v) if isinstance(v, str) else v) for k, v in params.items()})
    check("roundtrip %s" % name, decode(enc), (name, params))

# --- framing ---
fr = FrameReader()
check("framing split", fr.feed(b"hello;min"), [])
check("framing complete", fr.feed(b"or=2;\x00logout;\x00"), [b"hello;minor=2;", b"logout;"])

probe = b"<policy-file-request/>"
for split in range(len(probe) + 1):
    fr = FrameReader(policy=True)
    first = fr.feed(probe[:split])
    second = fr.feed(probe[split:] + b"\0hello;\0logout;\0")
    check("policy TCP split %d" % split, first + second,
          [probe, b"hello;", b"logout;"])
fr = FrameReader(policy=True)
check("policy without NUL", fr.feed(probe), [probe])
check("hello after non-NUL policy", fr.feed(b"hello;\0"), [b"hello;"])
fr = FrameReader()
check("default framing keeps policy until NUL", fr.feed(probe), [])
check("default framing unchanged", fr.feed(b"\0"), [probe])

# --- receive limits apply to one frame, including an unfinished frame ---
def oversized(reader, chunks):
    try:
        for chunk in chunks:
            reader.feed(chunk)
    except FrameTooLarge:
        return True
    return False


fr = FrameReader(max_frame_bytes=8)
check("frame at exact byte limit", fr.feed(b"12345678\0"), [b"12345678"])
check("many valid frames may exceed limit together",
      fr.feed(b"hello;\0" * 20), [b"hello;"] * 20)
check("oversized complete frame refused",
      oversized(fr, [b"123456789\0"]), True)
check("oversized buffer released before reuse", fr.feed(b"ok;\0"), [b"ok;"])
fr = FrameReader(max_frame_bytes=8)
check("fragmented unfinished frame at limit", fr.feed(b"1234") + fr.feed(b"5678"), [])
check("unfinished frame refused before NUL", oversized(fr, [b"9"]), True)
check("unfinished oversized buffer released", fr.feed(b"ok;\0"), [b"ok;"])
fr = FrameReader(policy=True, max_frame_bytes=32)
check("policy and command limit coexist", fr.feed(probe[:10]), [])
check("fragmented policy still followed by command",
      fr.feed(probe[10:] + b"\0hello;\0"), [probe, b"hello;"])
check("unbounded client reader still accepts bulk snapshots",
      [len(part) for part in FrameReader().feed(b"x" * (256 * 1024 + 1) + b"\0")],
      [256 * 1024 + 1])

# --- cyrillic / cp1251 ---
f = frame("userMsg", entry=Str("Привет"))
check("utf-8 frame", f.endswith(b"\x00"), True)
check("utf-8 roundtrip", decode(f[:-1])[1]["entry"], "Привет")

# --- regression: a protocol param literally named "name" (ah_search) ---
check("param called name",
      encode("ah_search", name=Str("gun"), page=1),
      "ah_search;name=@gun@;page=1;")
check("param name roundtrip",
      decode(encode("ah_search", name=Str("gun"), page=1)),
      ("ah_search", {"name": "gun", "page": 1}))

# --- escaping, verbatim from lol/server/XMLString.as ---
check("esc lt", escape("<"), "%3C")
check("esc gt", escape(">"), "%3E")
check("esc apos", escape(chr(39)), "%27")
check("esc quote", escape(chr(34)), "%5C")  # client oddity, not %22
check("esc amp", escape("&"), "%26")
check("esc at", escape("@"), "%40")
check("esc percent", escape("%"), "%25")
check("esc plain", escape("Vasya"), "Vasya")
check("unesc quote", unescape("%5C"), chr(34))
MIXED = 'a<b>&"@%\'c'
check("unesc roundtrip", unescape(escape(MIXED)), MIXED)
check("escaped percent not re-decoded", unescape(escape("%3C")), "%3C")

# an @ inside a nickname must not terminate the @string@ value early
NICK = "va@sya"
F_AT = encode("userMsg", to=Str(NICK))
check("at escaped on wire", F_AT, "userMsg;to=@va%40sya@;")
check("at survives roundtrip", decode(F_AT), ("userMsg", {"to": NICK}))

# --- repeated keys, per CSMessage.addProp(name, value, duplicateName) ---
# The client writes the original name for every duplicate: a mail with
# attachments is "sndml;item=..;item=..;", a bulk delete "rmvml;id=..;id=..;".
# Every value has to survive, and a key sent once must decode as before.
_, mail = decode("sndml;item=x1a111c00;item=x2b111c00;item=x3c111c00;"
                 "body=@hi@;type=0;subj=@s@;to=@Vasya@;")
check("repeats keep every value", mail["item"],
      ["1a111c00", "2b111c00", "3c111c00"])
check("repeats are marked", isinstance(mail["item"], Repeated), True)
check("keys around the repeat are untouched",
      (mail["body"], mail["type"], mail["subj"], mail["to"]),
      ("hi", 0, "s", "Vasya"))
check("two repeats", decode("rmvml;id=x1;id=x2;"), ("rmvml", {"id": ["1", "2"]}))
single = decode("rmvml;id=x1;")[1]
check("a single key is still a scalar", single, {"id": "1"})
check("and not marked", isinstance(single["id"], Repeated), False)
check("a |list| value is not mistaken for a repeat",
      isinstance(decode("moveTo;path=|1|2|;")[1]["path"], Repeated), False)
check("every: absent", every(single, "item"), [])
check("every: single", every(single, "id"), ["1"])
check("every: repeated", every(mail, "item"), ["1a111c00", "2b111c00", "3c111c00"])
check("every: a list value stays one value",
      every(decode("moveTo;path=|1|2|;")[1], "path"), [[1, 2]])

print()
if fails:
    print("FAILED %d:" % len(fails))
    for f_ in fails:
        print(" -", f_)
    sys.exit(1)
print("all codec tests passed")
