"""Temporary administrator-only character looks (res=85 Santa).

Covers:
  - sets.ADMIN_LOOKS isolation from player-facing sets/costumes/strings
  - server.parse_admin_look validation and clamping
  - online/offline admin_actions handling and DB persistence across relog
  - two-player room flow: self + observer set_res on assign, armor swap
    stability while active, override over a full clothing set, restore back
    to worn set or bare body (with look_frames clearing stale setResID),
    non-disruptive observer refresh when admin has trade open, and expiry.

    LAVA_RES=.../lava/res python3 server/test_admin_look.py
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(tempfile.mkdtemp(), "adminlook.db")
os.environ["LAVA_DB"] = DB
os.environ["LAVA_START"] = "181"
os.environ["LAVA_COMBAT_LINGER"] = "0"

sys.path.insert(0, HERE)
import accounts  # noqa: E402
import inventory  # noqa: E402
import items  # noqa: E402
import sets  # noqa: E402
from inventory import ARMOR, BAG, BOOTS, CAMO, HEAD, LEGS  # noqa: E402
from protocol import decode  # noqa: E402

from testkit import check, fails  # noqa: E402

FIG = 11167  # Колонист (A): full clothing set with its own res
RES_A = sets.SETS[FIG]["res"]
SLOT = {"helm": HEAD, "shirt": CAMO, "armor": ARMOR, "pants": LEGS, "boots": BOOTS}
FIG_T = sets.SETS[FIG]["members"]
SANTA = 85

print("sets.ADMIN_LOOKS isolation and argument validation")
check("Santa (85) is registered in ADMIN_LOOKS", sets.ADMIN_LOOKS.get(SANTA), "Дед Мороз")
check("85 is not in ordinary sets or costume sets",
      any(r.get("res") == SANTA for r in sets.records()), False)

accounts.DB_PATH = DB
_store = accounts.Store(DB)
_store.register("alice", "secret")
_store.register("bob", "secret")
_store.close()
ALICE = accounts.credential("alice", "secret")
BOB = accounts.credential("bob", "secret")

import server  # noqa: E402  (after LAVA_DB: opens Store at import)

check("parse_admin_look: 0 clears", server.parse_admin_look(0), (0, None, None))
check("parse_admin_look: 85 without timer", server.parse_admin_look(SANTA), (SANTA, None, None))
check("parse_admin_look: 85 with minutes", server.parse_admin_look(SANTA, 45), (SANTA, 45, None))
check("parse_admin_look: clamps max minutes",
      server.parse_admin_look(SANTA, sets.ADMIN_LOOK_MAX_MINUTES + 100),
      (SANTA, sets.ADMIN_LOOK_MAX_MINUTES, None))
check("parse_admin_look: unknown res refused",
      server.parse_admin_look(999)[2], "отказ: неизвестный облик 999")
check("parse_admin_look: non-positive minutes refused",
      server.parse_admin_look(SANTA, 0)[2] is not None and server.parse_admin_look(SANTA, -10)[2] is not None,
      True)


class Writer:
    def __init__(self):
        self.frames = []
        self.read = 0
        self.closed = False

    def write(self, data):
        self.frames.append(decode(data[:-1].decode("utf-8")))

    def close(self):
        self.closed = True

    def get_extra_info(self, _name, default=None):
        return default


def run(sess, text):
    name, params = decode(text)
    sess.handle(name, params)


def new(sess):
    w = sess.writer
    out, w.read = w.frames[w.read:], len(w.frames)
    return out


def names(frames, *only):
    return [n for n, _p in frames if not only or n in only]


def of(frames, name):
    return [p for n, p in frames if n == name]


def enter(sess, cred, create=None):
    run(sess, "hello;minor=2;major=0;")
    run(sess, "login;hash=@%s@;" % cred)
    if create:
        run(sess, create)
        run(sess, "actPlayer;")
    else:
        run(sess, "selPers;num=0;")
    run(sess, "lenter;accept=1;")
    return new(sess)


def apply_action(char_id, **args):
    return server.apply_admin_action({
        "admin": "tester",
        "kind": "look",
        "char_id": char_id,
        "account_id": None,
        "args_json": json.dumps(args),
        "made_at": int(time.time()),
    })


async def main():
    a = server.Session(Writer(), "a")
    b = server.Session(Writer(), "b")
    server.SESSIONS.update((a, b))
    enter(a, ALICE, "newPers;res=49327;sex=128;name=@Alice@;")
    enter(b, BOB, "newPers;res=1;sex=0;name=@Bob@;")
    pid_a = a.pid
    new(a)
    new(b)

    print("\nset Santa while online in a peaceful room")
    res_msg = apply_action(a.char_id, res=SANTA)
    check("online assign result", res_msg, "Alice: облик «Дед Мороз» (85)")
    got_a = new(a)
    got_b = new(b)
    check("Alice receives lcall to reload her peaceful room at the same cell",
          names(got_a, "lcall"), ["lcall"])
    check("Bob receives lostUser as Alice reloads",
          [p.get("lostUser") for p in of(got_b, "lch") if "lostUser" in p], [pid_a])
    run(a, "lenter;accept=1;")
    new(a)
    got_b = new(b)
    check("Bob receives newUser as Alice re-enters",
          [p.get("newUser") for p in of(got_b, "lch") if "newUser" in p], [pid_a])
    run(a, "ss_get;target=0;slot=11;")
    ack_a = of(new(a), "ss_ack")[-1]
    check("Alice's own ss_ack carries set_res=85", ack_a.get("set_res"), SANTA)
    run(b, "ss_get;target=%d;slot=3;" % pid_a)
    ack_b = of(new(b), "ss_ack")[-1]
    check("Bob's ss_ack about Alice carries set_res=85", ack_b.get("set_res"), SANTA)

    print("\narmor changes while admin look is active do not clobber observers")
    # Put full set on Alice; admin_look=85 must still win over RES_A.
    for slot_name, tid in FIG_T.items():
        server.STORE.create_item(a.char_id, tid, items.WEAR, brk=100,
                                 max_break_cur=100, slot=SLOT[slot_name])
    a.inv.refresh_gear()
    check("Bob gets no ss_obj_move overriding Santa when Alice equips a full set",
          of(new(b), "ss_obj_move"), [])
    run(a, "ss_get;target=0;slot=11;")
    check("Alice still gets set_res=85 over her full clothing set",
          of(new(a), "ss_ack")[-1].get("set_res"), SANTA)
    run(b, "ss_get;target=%d;slot=3;" % pid_a)
    check("Bob still gets set_res=85 over Alice's full clothing set",
          of(new(b), "ss_ack")[-1].get("set_res"), SANTA)

    print("\nclearing admin look restores full clothing set look")
    res_msg = apply_action(a.char_id, res=0)
    check("online clear result", res_msg, "Alice: облик снят")
    check("Alice reloads room on clear", names(new(a), "lcall"), ["lcall"])
    new(b)
    run(a, "lenter;accept=1;")
    new(a)
    new(b)
    run(a, "ss_get;target=0;slot=11;")
    check("Alice's ss_ack falls back to her worn clothing set res",
          of(new(a), "ss_ack")[-1].get("set_res"), RES_A)
    run(b, "ss_get;target=%d;slot=3;" % pid_a)
    check("Bob's ss_ack falls back to Alice's worn clothing set res",
          of(new(b), "ss_ack")[-1].get("set_res"), RES_A)

    print("\nclearing admin look when bare sends look_frames to clear stale setResID")
    # Remove Alice's armor to bag so she has no full set.
    for row in a.inv.rows(slots=inventory.WEAR_SLOTS):
        server.STORE.update_item(row["uniq"], slot=BAG)
    a.inv.refresh_gear()
    new(a)
    new(b)
    apply_action(a.char_id, res=SANTA, minutes=30)
    new(a)
    new(b)
    run(a, "lenter;accept=1;")
    new(a)
    new(b)
    run(b, "ss_get;target=%d;slot=3;" % pid_a)
    check("Bob sees Santa (85) on timed look", of(new(b), "ss_ack")[-1].get("set_res"), SANTA)
    apply_action(a.char_id, res=0)
    new(a)
    new(b)
    run(a, "lenter;accept=1;")
    new(a)
    new(b)
    run(b, "ss_get;target=%d;slot=3;" % pid_a)
    got_b = new(b)
    check("Bob gets ss_ack without set_res plus 5 ss_obj_move to clear stale Santa",
          (names(got_b), "set_res" in of(got_b, "ss_ack")[0]),
          (["ss_ack"] + ["ss_obj_move"] * 5, False))

    print("\nactive trade avoids lcall reload and refreshes observers via lch;newUser")
    a.inv.trade = object()
    new(a)
    new(b)
    apply_action(a.char_id, res=SANTA)
    check("Alice in trade does not receive lcall", names(new(a), "lcall"), [])
    got_b = new(b)
    check("Bob receives lch;newUser to re-query Alice's gear",
          [p.get("newUser") for p in of(got_b, "lch") if "newUser" in p], [pid_a])
    run(b, "ss_get;target=%d;slot=3;" % pid_a)
    check("Bob gets set_res=85 while Alice stays in trade",
          of(new(b), "ss_ack")[-1].get("set_res"), SANTA)
    a.inv.trade = None

    print("\ntimed expiry clears admin look automatically")
    a.admin_look = (SANTA, int(time.time()) - 1)
    server.STORE.save_character_state(a.char_id, admin_look=SANTA,
                                      admin_look_until=int(time.time()) - 1)
    new(a)
    new(b)
    a.expire_admin_look()
    check("expiry clears in-memory admin_look", a.admin_look, None)
    saved = server.STORE.character(a.char_id)
    check("expiry clears DB admin_look and admin_look_until",
          (saved["admin_look"], saved["admin_look_until"]), (None, None))
    check("expiry triggers reload for peaceful room", names(new(a), "lcall"), ["lcall"])
    run(a, "lenter;accept=1;")
    new(a)
    run(a, "ss_get;target=0;slot=11;")
    check("after expiry Alice has no set_res", "set_res" in of(new(a), "ss_ack")[-1], False)

    print("\npersistence across logout and offline actions")
    run(a, "logout;")
    run(b, "logout;")
    server.SESSIONS.clear()
    off_msg = apply_action(a.char_id, res=SANTA, minutes=15)
    check("offline assign message", off_msg, "облик «Дед Мороз» (85) на 15 мин. (не в игре)")
    saved = server.STORE.character(a.char_id)
    check("offline DB row updated", (saved["admin_look"], saved["admin_look_until"] is not None),
          (SANTA, True))
    a2 = server.Session(Writer(), "a2")
    server.SESSIONS.add(a2)
    enter(a2, ALICE)
    run(a2, "ss_get;target=0;slot=11;")
    check("relogin sees persisted offline Santa look",
          of(new(a2), "ss_ack")[-1].get("set_res"), SANTA)
    run(a2, "logout;")
    server.SESSIONS.clear()
    saved_after = server.STORE.character(a.char_id)
    check("logout does not clobber admin_look", saved_after["admin_look"], SANTA)
    check("offline clear message", apply_action(a.char_id, res=0), "облик снят (не в игре)")
    saved_cleared = server.STORE.character(a.char_id)
    check("offline clear empties DB columns",
          (saved_cleared["admin_look"], saved_cleared["admin_look_until"]), (None, None))


class Errors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.seen = []

    def emit(self, record):
        self.seen.append(self.format(record))


errors = Errors()
lava_log = logging.getLogger("lava")
lava_log.propagate = False
lava_log.addHandler(errors)
try:
    asyncio.run(main())
except Exception:
    import traceback
    fails.append("test crashed:\n" + traceback.format_exc())
finally:
    server.STORE.close()
check("no handler errors logged", errors.seen, [])

print()
if fails:
    print("FAILED %d:" % len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("admin look OK")
