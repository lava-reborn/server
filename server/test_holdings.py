"""Warehouses clans hold (server/holdings.py): taken by killing the boss.

The owner's «сделай так чтобы склады можно было захватывать убивая босса»
(2026-10-09). In process, with the game's own sessions (server.Session)
standing in the Северный склад (111), its boss on a clock turned by hand,
and a real database:

  * warehouse capture: the damage-leading clan qualifies with two contributors at the
    site's level who hurt the boss; other clans' damage cannot win; one member alone, one below the level,
    one dead, one gone from the room take nothing; the old holder can
    capture again after the daily reset; harm banked over a heal, or past the boss's health and
    stamina, counts for nothing; a reconnect, onto the body left standing or
    as a new session once it is put away, keeps a member's harm, and a
    member who leaves his clan after the kill still counts for it; a new
    window forgets the last one's harm; the boss, the «Хозяин склада», comes
    once a day, at 20:00, and not at the bosses' 14, 18 and 22 (the owner's
    «на складах хозяин должен прриходить один раз!!!», 2026-10-12), so every
    fight below is a day's; the rule off (LAVA_BOSS_HOURS=off)
    settles too; a restart inside the window settles nothing twice; a
    disband drops the holding; and no outcome ever reaches a chat channel,
    only the log and clan_holding_log;
  * the flag: per viewer in a site room -- clan= and a fellow after the
    frame, repair for the holders alone, nothing for sale -- and the flag
    of the «Склад» 1380, which has no cell and no site, as it always was,
    mending for anybody (Донгола's three are sites since 2026-10-13, the
    owner's «и потом сделай донголу тоже», and Абу-Хамед's Центр 128 since
    2026-10-14, «сделай потом абу хамед в таком же формате»);
  * the old personal box rows765-771 stay closed, including carried
    journal instances. Shared ingots keep live ownership and a daily claim;
    the day turns at03:00 Moscow time; the box is shown under a new
    id when its window opens and shuts, and when the holder changes;
  * the admin's hold and release (clan_admin.py) through the queue, and
    tools/admin_account.py's holdings, clan-hold and clan-release;
  * Абу-Хамед's Центр (128), the one site whose box keeps its own window
    (wh_box_ah, 19:00-19:15): taken at 20:00 by two members of level 17 who
    kill its master (7454), the flag naming them; its box (6830, row 771)
    refusing the old personal payout and granting shared ingots only once;
    shut at19:20, as are the other warehouse distribution windows.

    LAVA_RES=.../lava/res python3 server/test_holdings.py

The frames over a socket: test_holdings_wire.py.
"""
import asyncio
import contextlib
import io
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DB = os.path.join(tempfile.mkdtemp(), "holdings.db")
os.environ["LAVA_DB"] = DB
os.environ.setdefault("LAVA_GX", "6268")
os.environ.setdefault("LAVA_GY", "1819")
os.environ["LAVA_CLAN_DEAF_CHECK"] = "0"
# The owner's hours, a quiet chat and a body left standing on war ground
# (server.COMBAT_LINGER, which the reconnect scene takes up again) are part
# of what is tested, whatever the shell running this carries.
for _k in ("LAVA_BOSS_HOURS", "LAVA_BOSS_STAY", "LAVA_BOSS_TZ", "LAVA_BOSS_CLOCK",
           "LAVA_WAREHOUSE_HOURS",
           "LAVA_SERVER_CHAT", "LAVA_COMBAT_LINGER"):
    os.environ.pop(_k, None)

sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import accounts  # noqa: E402
from protocol import decode  # noqa: E402

LOGINS = ("alice", "amir", "anna", "andy", "arno", "bob", "bill", "ben", "carl", "dora", "dick", "dina")
accounts.DB_PATH = DB
_store = accounts.Store(DB)
for _l in LOGINS:
    _store.register(_l, "secret")
_store.close()

import admin_account  # noqa: E402
import bosses  # noqa: E402
import clans  # noqa: E402
import combat  # noqa: E402
import events  # noqa: E402
import holdings  # noqa: E402
import inventory  # noqa: E402
import progression  # noqa: E402
import quests  # noqa: E402
import rooms  # noqa: E402
import server  # noqa: E402  (after LAVA_DB: it opens its Store at import)
import world  # noqa: E402

STORE = server.STORE
CLANS = server.CLANS
from testkit import check, fails  # noqa: E402

SEVER, ELSEWHERE = 111, 1380           # the Северный склад, and a «Склад» that is no site
FLAG, BOX, BOSS = 1011, 6824, 7448
BOX_ROW = quests.get(765)
WALTHER = 25636                         # a gun to mend (test_repair's)
# Абу-Хамед's Центр: its room, its master, its box and the box's row.
CENTER, AH_BOSS, AH_BOX, AH_ROW = 128, 7454, 6830, quests.get(771)


def at(h, m=0, s=0, day=5):
    """A moment on the Moscow clock, the day-th day from 2026-10-01 (the 1st),
    as seconds since the epoch."""
    first = datetime(2026, 10, 1, h, m, s, tzinfo=bosses.ZONE)
    return (first + timedelta(days=day - 1)).timestamp()


NOW = [at(12)]
bosses.clock = lambda: NOW[0]
combat.CORPSE_DELAY = 0.05


# --- the lines the module writes ------------------------------------------------------------
class Lines(logging.Handler):
    def __init__(self):
        logging.Handler.__init__(self, logging.INFO)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())

    def take(self, word="warehouse"):
        out = [line.strip() for line in self.lines if word in line]
        self.lines = []
        return out


LINES = Lines()
_lava = logging.getLogger("lava")
_lava.handlers, _lava.propagate = [LINES], False
_lava.setLevel(logging.INFO)


# --- sessions of the game's own -------------------------------------------------------------
class Writer:
    def __init__(self):
        self.frames = []

    def write(self, data):
        self.frames.append(decode(data[:-1].decode("utf-8")))

    def close(self):
        pass

    def get_extra_info(self, _name, default=None):
        return default


def run(sess, text):
    name, params = decode(text)
    sess.handle(name, params)


def take(sess):
    out = sess.writer.frames[:]
    sess.writer.frames.clear()
    return out


def named(frames, name):
    return [p for n, p in frames if n == name]


def acks(frames):
    return [p["res"] for p in named(frames, "cmdAck")]


def login(login_name, char_name, new=True):
    """A session playing the character: on a body of his still standing on war
    ground (Session.linger) selPers hands this socket to that session, and from
    there on it is the one the client talks to, as in handle_client."""
    sess = server.Session(Writer(), login_name)
    run(sess, "login;hash=@%s@;" % accounts.credential(login_name, "secret"))
    if new:
        run(sess, "newPers;res=1;sex=0;name=@%s@;" % char_name)
        run(sess, "actPlayer;")
    else:
        run(sess, "selPers;num=0;")
        sess = sess.resumed or sess
    run(sess, "lenter;accept=1;")
    return sess


def into(sess, loc_id):
    """To a location and in, as /goto and the client's lenter make it."""
    sess.admin_goto(loc_id)
    run(sess, "lenter;accept=1;")
    return take(sess)


def level(sess, n):
    """The best skill at n: the level a capture and the box's row ask."""
    sess.character().skill[progression.SHOOTING][0] = n
    sess.character().save(STORE)


def found(head, name, days=3):
    """A clan, founded days ago, with this head."""
    return STORE.clan_create(head.char_id, name, clans.name_key(name), "", None,
                             when=time.time() - days * 86400)


def admit(clan_id, sess, days=3):
    STORE.clan_member_add(sess.char_id, clan_id, clans.R_CHAT, "", 0,
                          when=time.time() - days * 86400)


def joined(sess, hours_ago):
    STORE.db.execute("UPDATE clan_members SET joined_at = ? WHERE char_id = ?",
                     (int(time.time() - hours_ago * 3600), sess.char_id))
    STORE.db.commit()


def holder():
    h = STORE.holding("wh_sever")
    return h["clan_id"] if h else None


def log_rows(n=1000):
    return STORE.holding_log("wh_sever", n)


def order(op, **args):
    """One clan order through the queue, as the panel and the tool write it
    and the game carries it out (server.apply_admin_action): what it said."""
    aid = STORE.admin_push("tester", "clan", op=op, **args)
    for row in STORE.admin_pending():
        STORE.admin_done(row["id"], server.apply_admin_action(row))
    return STORE.db.execute("SELECT result FROM admin_actions WHERE id = ?",
                            (aid,)).fetchone()["result"]


def tool(*argv):
    """tools/admin_account.py as its command line runs: (exit code, output)."""
    STORE.db.commit()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            code = admin_account.main(list(argv) + ["--db", DB])
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


async def main():
    alice = login("alice", "Alice")         # the Волки's head
    amir = login("amir", "Amir")            # Волки
    anna = login("anna", "Anna")            # Волки, a level short
    andy = login("andy", "Andy")            # Волки
    arno = login("arno", "Arno")            # Волки, the newcomer of the box
    bob = login("bob", "Bob")               # the Шакалы's head
    bill = login("bill", "Bill")            # Шакалы
    ben = login("ben", "Ben")              # Шакалы
    dina = login("dina", "Dina")            # future third Соколы member
    carl = login("carl", "Carl")            # in no clan
    dora = login("dora", "Dora")            # the Орлы's head, disbanded below
    dick = login("dick", "Dick")            # Орлы
    for s in (alice, amir, andy, arno, bob, bill, ben, carl, dora, dick, dina):
        level(s, 8)
    level(anna, 7)
    wolves = found(alice, "Волки")
    jackals = found(bob, "Шакалы")
    for s in (amir, anna, andy, arno):
        admit(wolves, s)
    admit(jackals, bill)
    admit(jackals, ben)
    check("the Волки are the older clan, the lower id", wolves < jackals, True)

    everybody = [alice, amir, anna, andy, arno, bob, bill, ben, carl, dora, dick, dina]
    NOW[0] = at(12)
    for s in everybody:
        into(s, SEVER)
    room = server.ROOMS.get(SEVER)
    rc = combat.room_combat(room, STORE)
    boss = next(m for m in rc.mobs.values() if m.type_id == BOSS)
    flag = next(e for e, n in room.npcs.items() if n.type_id == FLAG)
    check("the Северный склад is a site, its boss the boss whose kill takes it",
          (holdings.site_at(SEVER).key, holdings.site_for(SEVER, BOSS).key,
           holdings.site_for(SEVER, 7449), holdings.site_for(110, 7449).key),
          ("wh_sever", "wh_sever", None, "wh_vostok"))
    check("982 and 983, the copies with the same bosses, are no sites",
          (holdings.site_at(982), holdings.site_for(983, 7449)), (None, None))
    check("the table holds together: each room has its boss, flag and box, each box"
          " its row in the window (holdings.check)", holdings.problems(), [])
    check("the boxes' rows: on the string preload, the rows' own name, the site and its"
          " level, the original's daily note and no word of residence",
          [(server.names.known(q.string_id(quests.NAME)),
            server.names.known(q.string_id(quests.START)), q.name, q.holders, q.level,
            "в сутки" in q.texts[quests.START], "жительств" in q.texts[quests.START])
           for q in map(quests.get, (765, 766, 767))],
          [(True, True, "Патроны и афро владельцам склада", key, lvl, True, False)
           for key, lvl in (("wh_sever", 8), ("wh_vostok", 8), ("wh_ug", 8))])

    expected_levels = {'wh_sever': 8, 'wh_vostok': 8, 'wh_ug': 8,
                       'wh_dn_sever': 13, 'wh_dn_vostok': 13, 'wh_dn_ug': 13,
                       'wh_ah_center': 17}
    check("all seven warehouses keep their agreed minimum levels",
          {key: site.min_level for key, site in holdings.sites().items()
           if site.kind == "warehouse"}, expected_levels)
    expected_maximums = {'wh_sever': 12, 'wh_vostok': 12, 'wh_ug': 12,
                         'wh_dn_sever': 16, 'wh_dn_vostok': 16, 'wh_dn_ug': 16,
                         'wh_ah_center': 20}
    check("all seven warehouses keep their agreed capture ceilings",
          {key: site.max_level for key, site in holdings.sites().items()
           if site.kind == "warehouse"}, expected_maximums)
    for key, minimum in expected_levels.items():
        site = holdings.sites()[key]
        levels = (minimum - 1, minimum, minimum + 1, 20) if minimum else (0, 1, 20)
        for second_level in levels:
            snap = dict(pool=100, killer=1, killer_clan=wolves, fighters=[
                dict(char=cid, clan=wolves, clan_name="Волки", here=True,
                     alive=True, level=lvl, harm=20)
                for cid, lvl in ((1, minimum), (2, second_level))])
            result = holdings.winner(snap, holdings.table().squad, site.min_level)
            check("%s: member at %d with member at %d qualifies iff both reach the minimum"
                  % (key, minimum, second_level),
                  result is not None, second_level >= minimum)
        row = quests.get(site.quest)
        # Retired personal rewards cannot be taken or paid. Their historical
        # metadata is separate from the live site's capture limits: Abu's old
        # personal quest had no ceiling before capture was capped at level 20.
        legacy_maximum = None if key == 'wh_ah_center' else expected_maximums[key]
        check("%s: retired personal box keeps its historical levels and stays disabled" % key,
              (row.level, row.max_level, row.type in quests.REPLACED_WAREHOUSE_REWARDS),
              (minimum, legacy_maximum, True))
        gold = quests.get(site.gold_quest)
        check("%s: current clan gold has no level restriction" % key,
              (gold.level, gold.max_level), (0, None))

    # The master's hours: one window a day, at 20:00, and none at the bosses'
    # 14, 18 and 22 -- the day before the fights below, he is not there.
    check("the boss keeps the warehouse masters' hour, 20:00 alone",
          (bosses.hours_of(BOSS),
           [bosses.hours_of(site.boss) for site in holdings.sites().values()
            if site.kind == "warehouse"]),
          ([20 * 60], [[20 * 60]] * 7))
    seen = []
    for h in (14, 18, 22, 20):
        NOW[0] = at(h, 5)
        rc.keep_hours()
        seen.append((h, boss.alive and boss.eid in room.npcs))
    NOW[0] = at(21, 5)
    rc.keep_hours()
    check("  ..not there at 14:00, 18:00 nor 22:00, there at 20:00",
          seen, [(14, False), (18, False), (22, False), (20, True)])
    check("  ..and gone at 21:00, nobody fighting him", (boss.alive, boss.away), (False, True))

    windows = iter([at(20, 5, day=d) for d in range(6, 40)])

    def window():
        """The next day's 20:00, the boss's hour: he arrives, whole, his
        ledgers empty."""
        NOW[0] = next(windows)
        rc.keep_hours()
        return boss.alive and boss.eid in room.npcs

    async def fight(harm, killer=None, between=None):
        """The next window; each (session, harm) on the boss as its blows put
        it (Fighter.award_xp); the kill by killer's hand; the corpse fading.
        (the log's new row's how or None, the holder after)."""
        if not window():
            fails.append("the boss did not come at %s" % NOW[0])
        for sess, dealt in harm:
            sess.combat.award_xp(progression.SHOOTING, None, dealt, boss)
        before = len(log_rows())
        rc.kill(boss, killer.combat if killer is not None else None)
        if between is not None:
            between()
        await asyncio.sleep(0.3)
        rows = log_rows()
        return (rows[0]["how"] if len(rows) > before else None), holder()

    # --- who may take it ---------------------------------------------------------------------
    for s in everybody:
        take(s)
    LINES.take()
    check("one member of a clan alone: nobody takes it, a 'none' row",
          await fight([(alice, 300)], alice), ("none", None))
    check("  ..and the log says why: no clan has two eligible contributors",
          ["warehouse wh_sever: none by damage" in line for line in LINES.take()], [True])
    check("two members, one of them a level short (7): nobody takes it",
          await fight([(alice, 300), (anna, 300)], alice), ("none", None))
    amir.combat.dead = True
    check("two members, one of them lying dead in the room: nobody takes it",
          await fight([(alice, 300), (amir, 300)], alice), ("none", None))
    amir.combat.dead = False
    window()
    alice.combat.award_xp(progression.SHOOTING, None, 300, boss)
    andy.combat.award_xp(progression.SHOOTING, None, 300, boss)
    into(andy, ELSEWHERE)
    rc.kill(boss, alice.combat)
    await asyncio.sleep(0.3)
    check("damage survives departure before the kill", (log_rows(1)[0]["how"], holder()), ("capture", wolves))
    into(andy, SEVER)
    for s in everybody:
        take(s)
    check("carl, in no clan, kills it alone: nothing", await fight([(carl, 900)], carl),
          ("none", None))

    # --- a capture -------------------------------------------------------------------------
    for s in everybody:
        take(s)
    LINES.take()
    level(amir, 9)
    got = await fight([(alice, 200), (amir, 200)], amir)
    level(amir, 8)
    check("two members of the Волки at levels 8 and 9 hurt it and kill it: they take it",
          got, ("capture", wolves))
    row = log_rows(1)[0]
    check("  ..one 'capture' row: the Волки after, nobody before, the killer credited,"
          " the window it was taken in",
          (row["how"], row["clan_id"], row["prev"], row["by_char"], row["slot"]),
          ("capture", wolves, None, alice.char_id, bosses.slot_of(BOSS, NOW[0])))
    held = STORE.holding("wh_sever")
    check("  ..the holding: the clan, its name, since now, the window",
          (held["clan_id"], held["name"], abs(held["since"] - NOW[0]) < 1,
           held["slot"]), (wolves, "Волки", True, bosses.slot_of(BOSS, NOW[0])))
    check("  ..the damage-ranked audit identifies the winner and credited contributor",
          LINES.take(), ["..    warehouse wh_sever: capture by damage, clan=%s, harm=400, credited=%s, window=%s"
                         % (wolves, alice.char_id, float(bosses.slot_of(BOSS, NOW[0])))])
    frames = {s: take(s) for s in everybody}
    check("  ..no frame of it to any chat channel, world, room or clan",
          sorted({n for fr in frames.values() for n, _p in fr if n == "userMsg"}), [])
    check("  ..everybody in the room is sent the flag again, naming the Волки",
          sorted({(p.get("clan"), p["can_trade"]) for fr in frames.values()
                  for p in named(fr, "userInfo_Trader") if p["id"] == flag}),
          [(wolves, 0)])
    since = held["since"]
    check("the old holder can capture again after tomorrow's daily reset",
          (await fight([(alice, 300), (amir, 300)], alice), STORE.holding("wh_sever")["since"] > since),
          (("capture", wolves), True))
    check("  ..its row: the Волки before and after, the killer credited",
          [(r["how"], r["clan_id"], r["prev"], r["by_char"]) for r in log_rows(1)],
          [("capture", wolves, None, alice.char_id)])

    # --- damage ranking independent of the last hit --------------------------------------
    order("hold", clan=jackals, site="wh_sever")
    check("both clans qualify: the Шакалы win with more damage despite the Волки finishing",
          await fight([(alice, 100), (amir, 100), (andy, 100),
                       (bob, 150), (bill, 150), (ben, 150)], alice), ("capture", jackals))
    check("  ..the row credits the finisher and previous owner",
          (log_rows(1)[0]["prev"], log_rows(1)[0]["by_char"]), (None, bob.char_id))
    check("a clanless last hit does not erase the damage winner",
          await fight([(alice, 150), (amir, 150), (andy, 150),
                       (bob, 150), (bill, 150), (ben, 150)], carl), ("capture", wolves))
    check("equal damage: earlier total wins independently of the finisher",
          await fight([(alice, 150), (amir, 150), (andy, 150),
                       (bob, 150), (bill, 150), (ben, 150)], bill), ("capture", wolves))
    order("hold", clan=wolves, site="wh_sever")
    check("a smaller clan cannot steal the warehouse with the last hit",
          await fight([(alice, 300), (amir, 300), (andy, 300), (carl, 400),
                       (bob, 1), (bill, 1)], bob), ("capture", wolves))
    andy.combat.dead = True
    check("a character already dead cannot contribute; the other qualified clan wins",
          await fight([(alice, 100), (andy, 100),
                       (bob, 160), (bill, 130), (ben, 100)], alice), ("capture", jackals))
    andy.combat.dead = False
    pool = boss.hp_max + boss.sp_max
    order("hold", clan=wolves, site="wh_sever")
    check("overkill cannot mint a second contributor or additional credited damage",
          await fight([(alice, 5 * pool), (amir, 5 * pool), (andy, 5 * pool),
                       (bob, 1), (bill, 1), (ben, 1)], bill), ("none", None))

    # --- no regeneration farming --------------------------------------------------------------------------
    window()
    alice.combat.award_xp(progression.SHOOTING, None, 400, boss)
    amir.combat.award_xp(progression.SHOOTING, None, 400, boss)
    boss.hp, boss.homing = 10, True
    rc.mob_recover(boss)
    check("returning home preserves damage and the encounter ledger",
          (boss.hp, boss.capture_harm), (10, {alice.char_id: 400, amir.char_id: 400}))
    alice.combat.award_xp(progression.SHOOTING, None, 20, boss)
    amir.combat.award_xp(progression.SHOOTING, None, 20, boss)
    andy.combat.award_xp(progression.SHOOTING, None, 20, boss)
    bob.combat.award_xp(progression.SHOOTING, None, 100, boss)
    bill.combat.award_xp(progression.SHOOTING, None, 100, boss)
    ben.combat.award_xp(progression.SHOOTING, None, 100, boss)
    order("hold", clan=wolves, site="wh_sever")
    rc.kill(boss, bob.combat)
    await asyncio.sleep(0.3)
    check("the existing damage remains counted without regeneration farming", (log_rows(1)[0]["how"], holder()), ("defend", wolves))
    window()
    boss.hp = boss.hp_max - 3
    bob.combat.award_xp(progression.SHOOTING, None, 3, boss)
    boss.regen_at, boss.target, boss.homing = 0.0, None, False
    rc._step()
    check("passive regeneration cannot refill a scheduled warehouse master",
          (boss.hp, boss.capture_harm), (boss.hp_max - 3, {bob.char_id: 3}))
    rc.kill(boss, None)
    await asyncio.sleep(0.3)

    # --- a reconnect, a member leaving, a new window ----------------------------------------
    window()
    amir.combat.award_xp(progression.SHOOTING, None, 100, boss)
    body = amir
    amir.close()
    amir = login("amir", "Amir", new=False)
    amir.combat.award_xp(progression.SHOOTING, None, 50, boss)
    check("a member reconnects in the fight: his body stood in the room and his login"
          " takes it up again (Session.linger); his harm before and after, once, by his"
          " character", (amir is body, amir in room.players, boss.capture_harm.get(amir.char_id)),
          (True, True, 150))
    amir.close()
    amir.expire_linger()
    gone = body in room.players
    amir = login("amir", "Amir", new=False)
    into(amir, SEVER)
    amir.combat.award_xp(progression.SHOOTING, None, 50, boss)
    alice.combat.award_xp(progression.SHOOTING, None, 100, boss)
    andy.combat.award_xp(progression.SHOOTING, None, 100, boss)
    check("  ..his body put away when its time runs out, a new session of his walks in:"
          " his harm is still his character's",
          (gone, amir is body, boss.capture_harm.get(amir.char_id)), (False, False, 200))
    rc.kill(boss, alice.combat)
    await asyncio.sleep(0.3)
    check("  ..and with it the Волки take it from the Шакалы", (log_rows(1)[0]["how"], holder()),
          ("capture", wolves))
    everybody[1] = amir
    order("hold", clan=jackals, site="wh_sever")
    check("a member put out of his clan between the kill and the corpse fading still"
          " counts for it", await fight([(alice, 200), (amir, 200), (andy, 200)], alice,
                                        between=lambda: STORE.clan_member_remove(amir.char_id,
                                                                                 wolves)),
          ("capture", wolves))
    admit(wolves, amir)
    window()
    alice.combat.award_xp(progression.SHOOTING, None, 300, boss)
    NOW[0] += 3600
    rc.keep_hours()
    gone = (boss.alive, boss.away)
    NOW[0] = next(windows)
    rc.keep_hours()
    check("harm in a window nobody won, the boss gone at its end: back at the next hour,"
          " its ledger empty", (gone, boss.alive, boss.capture_harm), ((False, True), True, {}))
    rc.kill(boss, None)
    await asyncio.sleep(0.3)

    # --- the rule off -----------------------------------------------------------------------
    hours, delay = bosses.HOURS, combat.RESPAWN_DELAY
    bosses.HOURS = ()
    combat.RESPAWN_DELAY = 0.05
    try:
        off_room = rooms.Room(world.location(SEVER), rooms.IdAllocator(), world.mob_types(), SEVER)
        off_rc = off_room.combat = combat.RoomCombat(off_room, STORE)
        off_boss = next(m for m in off_rc.mobs.values() if m.type_id == BOSS)
        for s in (bob, bill, ben):
            room.players.pop(s, None)
            off_room.players[s] = True
            s.room = off_room
        bob.combat.award_xp(progression.SHOOTING, None, 300, off_boss)
        bill.combat.award_xp(progression.SHOOTING, None, 300, off_boss)
        ben.combat.award_xp(progression.SHOOTING, None, 300, off_boss)
        off_rc.kill(off_boss, bob.combat)
        await asyncio.sleep(0.3)
        check("with LAVA_BOSS_HOURS=off the boss is an ordinary mob, and its kill settles all"
              " the same", (off_rc.bosses, log_rows(1)[0]["how"], holder(), off_boss.alive),
              ([], "capture", jackals, True))
    finally:
        bosses.HOURS, combat.RESPAWN_DELAY = hours, delay
        for s in (bob, bill, ben):
            off_room.players.pop(s, None)
            room.players[s] = True
            s.room = room
        for bag in off_rc.loot.values():
            if bag.expiry is not None:
                bag.expiry.cancel()

    # --- a restart inside the window ----------------------------------------------------------
    got = await fight([(alice, 300), (amir, 300), (andy, 300)], amir)
    rows = len(log_rows())
    again = rooms.Room(world.location(SEVER), rooms.IdAllocator(), world.mob_types(), SEVER)
    again_rc = combat.RoomCombat(again, STORE)
    again_boss = next(m for m in again_rc.mobs.values() if m.type_id == BOSS)
    again_rc.keep_hours()
    check("killed in its window and the server restarted inside it: the boss starts away,"
          " nothing to kill or to settle again",
          (got, again_boss.alive, again_boss.away, again_boss.eid in again.npcs,
           len(log_rows()) - rows), (("capture", wolves), False, True, False, 0))

    # --- the flag ---------------------------------------------------------------------------
    for s in everybody:
        take(s)

    def flag_frames(sess, eid=flag):
        """The frames getInfo about the flag brings: the userInfo_Trader and
        whatever follows it about the same id."""
        take(sess)
        sess.send_npc_info(eid)
        return [(n, p) for n, p in take(sess) if p.get("id") == eid]

    got = flag_frames(alice)
    check("a holder in the room: userInfo_Trader, then a fellow naming the Волки",
          [n for n, _p in got], ["userInfo_Trader", "fellow"])
    check("  ..the frame: nothing for sale, repair, the clan",
          {k: got[0][1].get(k) for k in ("name", "can_trade", "can_repair", "clan")},
          {"name": FLAG, "can_trade": 0, "can_repair": 1, "clan": wolves})
    check("  ..the fellow: the flag's id, the clan, its name",
          got[1][1], {"id": flag, "reg": wolves, "soc": "Волки"})
    got = flag_frames(bob)
    check("a member of another clan: the same caption, and no repair",
          ([n for n, _p in got], got[0][1]["can_repair"], got[0][1]["clan"], got[1][1]["reg"]),
          (["userInfo_Trader", "fellow"], 0, wolves, wolves))
    got = flag_frames(carl)
    check("a viewer in no clan: the fellow too, for his client knows no clan to name",
          ([n for n, _p in got], got[0][1]["can_repair"], got[1][1]),
          (["userInfo_Trader", "fellow"], 0, {"id": flag, "reg": wolves, "soc": "Волки"}))
    order("release", clan=wolves, site="wh_sever")
    got = flag_frames(alice)
    check("held by nobody: the caption alone -- no clan, no fellow, no repair",
          ([n for n, _p in got], "clan" in got[0][1], got[0][1]["can_repair"]),
          (["userInfo_Trader"], False, 0))
    order("hold", clan=wolves, site="wh_sever")
    into(carl, ELSEWHERE)
    droom = server.ROOMS.get(ELSEWHERE)
    dflag = next(e for e, n in droom.npcs.items() if n.type_id == FLAG)
    got = flag_frames(carl, dflag)
    check("the flag of the «Склад» 1380, a warehouse nobody can take: its frame as before --"
          " for sale and mending, no clan, no fellow",
          ([n for n, _p in got], got[0][1]["can_trade"], got[0][1]["can_repair"],
           "clan" in got[0][1]), (["userInfo_Trader"], 1, 1, False))
    check("  ..its caption is the original's «Складом владеют:» all the same: names are"
          " per type", server.names.ALL.get(FLAG), "Складом владеют:")

    def mend(sess, eid):
        """A worn gun mended at the flag, the stall opened as the client
        opens it: the answer, and whether it was mended."""
        ch = sess.character()
        ch.afro = 10 ** 6
        row = sess.inv.create(WALTHER)
        STORE.update_item(row["uniq"], brk=100, max_break_cur=2800)
        take(sess)
        sess.pos = sess.room.npcs[eid].cell
        sess.inv.open_trade({"target": eid})
        sess.inv.repair({"obj": inventory.oid_of(row)}, inventory.UPD_REPAIR)
        got = acks(take(sess))
        return got, STORE.item(row["uniq"])["brk"] > 100

    check("repair at the flag of 1380: anybody, carl in no clan", mend(carl, dflag),
          ([0, 0], True))
    into(carl, SEVER)
    check("repair at the Северный склад's flag: the holders' (alice)", mend(alice, flag),
          ([0, 0], True))
    check("  ..and refused to carl, who sends it though his window would not open",
          mend(carl, flag), ([0, inventory.RES_REFUSED], False))
    check("  ..and to bob of the Шакалы", mend(bob, flag), ([0, inventory.RES_REFUSED], False))

    # --- the box ----------------------------------------------------------------------------
    for s in everybody:
        joined(s, 48)
    joined(alice, 72)

    def box():
        return next(e for e, n in room.npcs.items() if n.type_id == BOX)

    NOW[0] = at(18, 59, day=40)
    rc.keep_hours()
    order("hold", clan=wolves, site="wh_sever")
    check("18:59: the money box itself is absent", [n for n in room.npcs.values() if n.type_id == BOX], [])
    for s in everybody:
        take(s)
    check("18:59: the box's row is nobody's, the holders' neither",
          [s.quest_available(BOX_ROW) for s in (alice, carl)], [False, False])
    NOW[0] = at(19, 0, day=40)
    rc.keep_hours()
    open_id = box()
    seen = [p for n, p in take(alice) if n == "lch" and p.get("newUser") == open_id]
    check("19:00: the money box appears once through the native NPC lifecycle", seen,
          [{"newUser": open_id, "pos": room.npcs[open_id].cell,
            "rtype": room.npcs[open_id].root}])
    NOW[0] = at(19, 10, day=40)
    check("retired personal payout is hidden even from the current holder",
          [s.quest_available(BOX_ROW) for s in (alice, bob, carl)], [False] * 3)
    before = (STORE.money(alice.char_id), alice.inv.rows())
    alice.pos = room.npcs[box()].cell
    run(alice, "q_st;mob=%d;q_idx=0;" % box())
    check("forged old quest index cannot take a retired personal payout",
          acks(take(alice)), [server.RES_NOT_AVAILABLE])
    legacy_qid = STORE.take_quest(alice.char_id, BOX_ROW.type, {}, True)
    run(alice, "q_co;q_id=%d;mob=%d;obj_idx=0;" % (legacy_qid, box()))
    check("an existing personal journal row pays neither afro nor rounds",
          (acks(take(alice)), STORE.money(alice.char_id), alice.inv.rows(),
           STORE.quest(legacy_qid) is not None),
          ([server.RES_NOT_AVAILABLE], *before, True))
    alice.close()
    alice2 = login("alice", "Alice2")
    admit(wolves, alice2, days=3)
    level(alice2, 8)
    into(alice2, SEVER)
    check("a second character of the same account cannot restore old rewards",
          alice2.quest_available(BOX_ROW), False)
    order("release", clan=wolves, site="wh_sever")
    order("hold", clan=wolves, site="wh_sever")
    before_id = box()
    for s in everybody[1:] + [alice2]:
        take(s)
    order("hold", clan=jackals, site="wh_sever")
    entered = into(bob, SEVER)  # Only the new owner may enter during distribution.
    rc.keep_hours()
    check("a holder change still refreshes the money box for live quest offers",
          (box() != before_id, any(n == "lch" and "newUser" in p for n, p in entered + take(bob))),
          (True, True))
    check("recapture does not reopen retired personal rewards",
          bob.quest_available(BOX_ROW), False)
    order("hold", clan=wolves, site="wh_sever")
    NOW[0] = at(19, 15, day=40)
    before_id = box()
    rc.keep_hours()
    check("19:15 removes the money box at the end of its reward window",
          before_id not in room.npcs and not any(n.type_id == BOX for n in room.npcs.values()), True)
    check("the day turns at 00:00 UTC, three in the morning in Moscow",
          (server.Session.day_start(at(2, 59, day=41)), server.Session.day_start(at(3, day=41)),
           datetime.fromtimestamp(at(3, day=41), timezone.utc).hour),
          (at(3, day=40), at(3, day=41), 0))

    NOW[0] = at(20, 0, day=40)
    rc.keep_hours()  # Ownership still resets at 20:00, independently of distribution.
    # The 20:00 reset left it neutral; an admin assigns this new cycle.
    NOW[0] = at(21, 5, day=41)  # Flag updates outside capture/distribution gates.
    into(carl, SEVER)
    order("hold", clan=wolves, site="wh_sever")

    # --- the admin's orders -------------------------------------------------------------------
    for s in [alice2] + everybody[1:]:
        take(s)
    touched = events._TOUCHED.get(BOX, 0)
    rows = len(log_rows())
    check("hold for the clan that holds it: said so, nothing written, since kept",
          (order("hold", clan=wolves, site="wh_sever"), len(log_rows()) - rows,
           events._TOUCHED.get(BOX, 0) - touched),
          ("склад «Северный склад Вади-Хальфы» уже за кланом «Волки»", 0, 0))
    check("hold for the Шакалы: theirs, an 'admin' row, the flag sent again to the room,"
          " the box touched",
          (order("hold", clan=jackals, site="wh_sever"), holder(),
           [(r["how"], r["clan_id"], r["prev"], r["by_char"]) for r in log_rows(1)],
           sorted({p.get("clan") for p in named(take(carl), "userInfo_Trader")
                   if p["id"] == flag}), events._TOUCHED.get(BOX, 0) - touched),
          ("склад «Северный склад Вади-Хальфы» теперь за кланом «Шакалы» (был за кланом"
           " «Волки»)", jackals, [("admin", jackals, wolves, None)], [jackals], 1))
    since = STORE.holding("wh_sever")["since"]
    check("  ..the same order again: nothing changes, since kept",
          (order("hold", clan=jackals, site="wh_sever"), STORE.holding("wh_sever")["since"]),
          ("склад «Северный склад Вади-Хальфы» уже за кланом «Шакалы»", since))
    check("release with the clan that does not hold it: said so, nothing cleared",
          (order("release", clan=wolves, site="wh_sever"), holder()),
          ("склад «Северный склад Вади-Хальфы» уже не за кланом «Волки»", jackals))
    check("release with the holder: nobody's, an 'admin' row",
          (order("release", clan=jackals, site="wh_sever"), holder(),
           [(r["how"], r["clan_id"], r["prev"]) for r in log_rows(1)]),
          ("склад «Северный склад Вади-Хальфы» больше не за кланом «Шакалы»: теперь он ничей",
           None, [("admin", None, jackals)]))
    rows = len(log_rows())
    check("  ..the same release again: said so, no row",
          (order("release", clan=jackals, site="wh_sever"), len(log_rows()) - rows),
          ("склад «Северный склад Вади-Хальфы» уже не за кланом «Шакалы»", 0))
    check("a site that is not: said so, with the ones there are",
          order("hold", clan=wolves, site="склад"),
          "склада «склад» нет (есть: base_ah, base_dn, base_halfa, wh_ah_center, wh_dn_sever, wh_dn_ug, wh_dn_vostok,"
          " wh_sever, wh_ug, wh_vostok)")

    # --- a disband ------------------------------------------------------------------------------
    eagles = found(dora, "Орлы")
    admit(eagles, dick)
    order("hold", clan=eagles, site="wh_sever")
    for s in [alice2] + everybody[1:]:
        take(s)
    touched = events._TOUCHED.get(BOX, 0)
    CLANS.disband(eagles)
    check("the holding clan disbanded: the row gone with it, a 'disband' row",
          (STORE.holding("wh_sever"), [(r["how"], r["clan_id"], r["prev"])
                                       for r in log_rows(1)]),
          (None, [("disband", None, eagles)]))
    got = [(n, p) for n, p in take(carl) if p.get("id") == flag]
    check("  ..the flag sent again in the room, naming nobody; the box touched",
          ([n for n, _p in got], "clan" in got[0][1] if got else None,
           events._TOUCHED.get(BOX, 0) - touched), (["userInfo_Trader"], False, 1))

    # --- the tool --------------------------------------------------------------------------------
    order("hold", clan=wolves, site="wh_sever")
    code, out = tool("holdings")
    check("tool: holdings lists the seven sites, who holds each, and the last changes",
          (code, any(line.startswith("wh_sever") and "Волки (id %d)" % wolves in line
                     for line in out.splitlines()),
           any(line.startswith("wh_ug") and "nobody" in line for line in out.splitlines()),
           "the last changes" in out), (0, True, True, True))
    code, out = tool("clan-hold", "Шакалы", "--wait", "0.5")
    check("tool: clan-hold without --site is refused, nothing queued",
          (code, list(STORE.admin_pending())),
          ("clan-hold needs --site, one of: base_ah, base_dn, base_halfa, wh_ah_center, wh_dn_sever, wh_dn_ug, wh_dn_vostok,"
           " wh_sever, wh_ug, wh_vostok", []))
    code, out = tool("clan-hold", "Шакалы", "--site", "wh_sever", "--wait", "0.5")
    pending = [json.loads(r["args_json"]) for r in STORE.admin_pending()]
    check("tool: clan-hold queues the order, the clan by id, and with no game says it waits",
          (code, pending), (2, [{"op": "hold", "clan": jackals, "site": "wh_sever"}]))
    for row in STORE.admin_pending():
        STORE.admin_done(row["id"], server.apply_admin_action(row))
    code, out = tool("clan-release", "Шакалы", "--site", "wh_sever", "--wait", "0.5")
    for row in STORE.admin_pending():
        STORE.admin_done(row["id"], server.apply_admin_action(row))
    check("  ..carried out when the game reads its queue; clan-release the same way",
          [(r["how"], r["clan_id"], r["prev"]) for r in log_rows(2)],
          [("admin", None, jackals), ("admin", jackals, wolves)])

    # --- Абу-Хамед's Центр (128): a box of a quarter of an hour ----------------------------------
    # Each region keeps its schedule key, with the same 15-minute window.
    # Abu is captured at 20:00 by two members of level 17; its box pays
    # at 19:00-19:15 and not at 19:20, as do the other warehouses.
    falcons = found(dora, "Соколы")
    admit(falcons, dick)
    admit(falcons, dina)
    for s in (dora, dick):
        joined(s, 72)
        level(s, 17)
        into(s, CENTER)
    ah_room = server.ROOMS.get(CENTER)
    ah_rc = combat.room_combat(ah_room, STORE)
    ah_boss = next(m for m in ah_rc.mobs.values() if m.type_id == AH_BOSS)
    ah_flag = next(e for e, n in ah_room.npcs.items() if n.type_id == FLAG)
    site = holdings.site_at(CENTER)
    check("the Центр Абу-Хамеда (128) requires level 17 to capture, its master the boss whose kill"
          " takes it, there at 20:00 alone; its box's row 771, the holders'",
          (site.key, site.min_level, holdings.site_for(CENTER, AH_BOSS).key,
           bosses.hours_of(AH_BOSS), site.box, AH_ROW.holders, AH_ROW.level),
          ("wh_ah_center", 17, "wh_ah_center", [20 * 60], AH_BOX, "wh_ah_center", 17))
    NOW[0] = at(20, 5, day=50)
    ah_rc.keep_hours()
    check("  ..20:05: the master is there", ah_boss.alive and ah_boss.eid in ah_room.npcs, True)
    for s in (dora, dick):
        take(s)
        s.combat.award_xp(progression.SHOOTING, None, 300, ah_boss)
    ah_rc.kill(ah_boss, dick.combat)
    await asyncio.sleep(0.3)
    held = STORE.holding("wh_ah_center")
    check("  ..two Соколы of level 17 hurt him and kill him: they take it, a 'capture' row",
          (held and held["clan_id"], [(r["how"], r["clan_id"], r["by_char"])
                                      for r in STORE.holding_log("wh_ah_center", 1)]),
          (falcons, [("capture", falcons, dora.char_id)]))
    check("  ..the flag sent again in the room, naming the Соколы",
          sorted({(p.get("clan"), p["can_trade"]) for p in named(take(dora), "userInfo_Trader")
                  if p["id"] == ah_flag}), [(falcons, 0)])

    def ah_box():
        return next(e for e, n in ah_room.npcs.items() if n.type_id == AH_BOX)

    NOW[0] = at(18, 59, day=51)
    ah_rc.keep_hours()
    check("18:59 the next day: the box's row is nobody's", dora.quest_available(AH_ROW), False)
    NOW[0] = at(19, 5, day=51)
    ah_rc.keep_hours()
    check("Abu's retired personal reward is hidden from both holders",
          [s.quest_available(AH_ROW) for s in (dora, dick)], [False, False])
    before_personal = (STORE.money(dora.char_id), dora.inv.rows())
    legacy_qid = STORE.take_quest(dora.char_id, AH_ROW.type, {}, True)
    take(dora)
    dora.pos = ah_room.npcs[ah_box()].cell
    run(dora, "q_co;q_id=%d;mob=%d;obj_idx=0;" % (legacy_qid, ah_box()))
    check("Abu's old journal cannot add a personal payout beside the shared ingots",
          (acks(take(dora)), STORE.money(dora.char_id), dora.inv.rows()),
          ([server.RES_NOT_AVAILABLE], *before_personal))
    NOW[0] = at(19, 20, day=51)
    check("19:20: both Abu and Halfa distribution windows are closed",
          (dick.quest_available(AH_ROW),
                                      events.quest_open(AH_ROW.type, False),
                                      events.quest_open(BOX_ROW.type, False)),
          (False, False, False))
    take(dick)
    dick.pos = ah_room.npcs[ah_box()].cell
    run(dick, "q_st;mob=%d;q_idx=0;" % ah_box())
    check("  ..and his take refused", acks(take(dick))[:1] != [0], True)

    # The same native transactions on PostgreSQL in CI: unlike isolated
    # in-memory unit fixtures, this suite honours LAVA_DB_URL throughout.
    NOW[0] = datetime(2026, 11, 21, 20, 5, tzinfo=bosses.ZONE).timestamp()
    base = holdings.site("base_ah")
    slot = holdings.battle_slot(base)
    payer = alice2                     # the first Alice logged out above
    STORE.clan_member_update(payer.char_id, wolves, perm=clans.R_CHAT | clans.R_AFRO)
    STORE.holding_capture(base.key, wolves, slot, payer.char_id, NOW[0],
                          base_sites=holdings.base_keys())
    treasury = STORE.clan_treasury(wolves)
    STORE.clan_treasury_adjust(wolves, 3_000_000, "admin")
    level(payer, 16)
    into(payer, base.loc)
    base_room = payer.room
    base_flag = next(e for e, npc in base_room.npcs.items() if npc.type_id == base.flag)
    payer.stop_walk()
    payer.pos = base_room.npcs[base_flag].cell
    take(payer)
    run(payer, "q_st;mob=%d;q_idx=%d;" % (
        base_flag, quests.given_by(base.flag).index(base.rent_quest)))
    offered = take(payer)
    rent_id = named(offered, "q_di_del_obj")[0]["q_id"]
    finish = STORE.finish_quest

    def fail_history(*args, **kwargs):
        finish(*args, **kwargs)
        raise RuntimeError("native holding reward failed after SQL history")

    STORE.finish_quest = fail_history
    try:
        run(payer, "q_co;q_id=%d;mob=%d;" % (rent_id, base_flag))
    finally:
        STORE.finish_quest = finish
    check("native rent history failure rolls back the lease and treasury together",
          (acks(take(payer)), STORE.holding(base.key)["paid_until"],
           STORE.clan_treasury(wolves), STORE.quest(rent_id) is not None),
          ([1], 0, treasury + 3_000_000, True))
    run(payer, "q_co;q_id=%d;mob=%d;" % (rent_id, base_flag))
    paid = acks(take(payer))
    run(payer, "q_co;q_id=%d;mob=%d;" % (rent_id, base_flag))
    check("native rent retry and replay pay the weekly lease only once",
          (paid, acks(take(payer)), STORE.clan_treasury(wolves),
           STORE.holding(base.key)["paid_until"],
           holdings.paid_base_for(STORE, 609, payer.char_id) is base),
          ([0], [server.RES_NO_SUCH], treasury + 1_500_000, slot + 7 * 86400 - 300, True))
    base_room.combat.keep_hours()
    payer.send_npc_info(base_flag)
    paid_flag = named(take(payer), 'userInfo_Trader')
    check("paid rent keeps the same flag and withdraws both rent menus",
          (base_flag in base_room.npcs, paid_flag[-1]['give_quests'], paid_flag[-1]['take_quests']),
          (True, [], []))

    NOW[0] = at(19, 5, day=51)
    into(dora, CENTER)
    gold_id = ah_box()
    dora.stop_walk()
    dora.pos = ah_room.npcs[gold_id].cell
    gold_quest = site.gold_quest
    before_gold = dora.inv.bag_pieces()
    take(dora)
    run(dora, "q_st;mob=%d;q_idx=%d;" % (
        gold_id, quests.given_by(AH_BOX).index(gold_quest)))
    offered = take(dora)
    gold_qid = named(offered, "q_di_del_obj")[0]["q_id"]
    STORE.finish_quest = fail_history
    try:
        run(dora, "q_co;q_id=%d;mob=%d;" % (gold_qid, gold_id))
    finally:
        STORE.finish_quest = finish
    check("native warehouse gold history failure releases its SQL claim and pays no ingots",
          (acks(take(dora)), STORE.holding_gold_claimed(site.key, dora.day_start()),
           dora.inv.bag_pieces(), STORE.quest(gold_qid) is not None),
          ([1], False, before_gold, True))
    run(dora, "q_co;q_id=%d;mob=%d;" % (gold_qid, gold_id))
    paid = acks(take(dora))
    run(dora, "q_co;q_id=%d;mob=%d;" % (gold_qid, gold_id))
    after_gold = dora.inv.bag_pieces()
    check("native warehouse gold retry and replay grant exactly 7 G as original ingots",
          (paid, acks(take(dora)), STORE.holding_gold_claimed(site.key, dora.day_start()),
           after_gold.get(4796, 0) - before_gold.get(4796, 0),
           after_gold.get(7620, 0) - before_gold.get(7620, 0)),
          ([0], [server.RES_NO_SUCH], True, 1, 2))

    # The laboratory reuses boss_kills CAS, not a new reward ledger. Keep
    # its native quest transaction in this PG-capable suite as well as the
    # isolated SQLite race/unit cases of test_laborant.
    lab_now = [time.time()]
    with patch.object(time, "time", lambda: lab_now[0]), \
            patch.object(bosses, "clock", lambda: lab_now[0]):
        STORE.holding_set("wh_ah_center", wolves, "admin")
        into(payer, quests.LABORANT_LOC)
        lab_room = payer.room
        lab_rc = combat.room_combat(lab_room, STORE)

        def lab_id():
            return next(e for e, npc in lab_room.npcs.items()
                        if npc.type_id == quests.LABORANT_NPC)

        def experiment(kind):
            events.keep(lab_rc)
            payer.stop_walk()
            payer.pos = lab_room.npcs[lab_id()].cell
            for type_id, count in quests.get(kind).wants():
                payer.inv.give_pieces(type_id, count)
            take(payer)
            run(payer, "q_st;mob=%d;q_idx=%d;" % (
                lab_id(), quests.given_by(quests.LABORANT_NPC).index(kind)))
            return named(take(payer), "q_di_bring_l_obj")[0]["q_id"]

        lab_qid = experiment(18306)
        before_lab = payer.inv.bag_pieces()
        first_lab = lab_id()
        STORE.finish_quest = fail_history
        try:
            run(payer, "q_co;q_id=%d;mob=%d;" % (lab_qid, first_lab))
        finally:
            STORE.finish_quest = finish
        check("native laboratory failed history rolls back its CAS, inputs and output together",
              (acks(take(payer)), quests.laborant_available(STORE, quests.laborant_cycle()),
               payer.inv.bag_pieces(), STORE.quest(lab_qid) is not None, lab_id()),
              ([1], True, before_lab, True, first_lab))
        run(payer, "q_co;q_id=%d;mob=%d;" % (lab_qid, first_lab))
        paid = acks(take(payer))
        run(payer, "q_co;q_id=%d;mob=%d;" % (lab_qid, first_lab))
        check("native laboratory retry, replay and same-day CAS create only one output",
              (paid, acks(take(payer)), STORE.boss_claim(quests.LABORANT_SPOT, quests.laborant_cycle()),
               payer.inv.bag_pieces().get(3735, 0) - before_lab.get(3735, 0),
               any(npc.type_id == quests.LABORANT_NPC for npc in lab_room.npcs.values())),
              ([0], [server.RES_NO_SUCH], False, 1, False))
        lab_now[0] = quests.laborant_cycle() + 86400
        events.keep(lab_rc)
        check("native laboratory stays hidden at 20:00 until a new warehouse capture",
              (any(npc.type_id == quests.LABORANT_NPC for npc in lab_room.npcs.values()),
               payer.quest_available(quests.get(18307))), (False, False))
        holdings.reset_warehouses(STORE)
        STORE.holding_capture('wh_ah_center', wolves, quests.laborant_cycle(),
                              payer.char_id, lab_now[0] + 1)
        second_qid = experiment(18307)
        second_lab = lab_id()
        before_next = payer.inv.bag_pieces().get(3738, 0)
        run(payer, "q_co;q_id=%d;mob=%d;" % (second_qid, second_lab))
        paid = acks(take(payer))
        run(payer, "q_co;q_id=%d;mob=%d;" % (second_qid, second_lab))
        check("native laboratory next-day claim opens once and replay pays no second output",
              (paid, acks(take(payer)), second_lab != first_lab,
               payer.inv.bag_pieces().get(3738, 0) - before_next,
               STORE.boss_kills([quests.LABORANT_SPOT])),
              ([0], [server.RES_NO_SUCH], True, 1,
               {quests.LABORANT_SPOT: float(quests.laborant_cycle())}))

    check("no clan command was answered twice", CLANS.double_acks, [])
    for s in list(server.SESSIONS):
        s.close()
    for combat_ in (rc, ah_rc):
        for bag in combat_.loot.values():
            if bag.expiry is not None:
                bag.expiry.cancel()


try:
    asyncio.run(main())
except Exception:
    import traceback
    fails.append("test crashed:\n" + traceback.format_exc())
finally:
    server.STORE.close()

print()
if fails:
    print("FAILED %d:" % len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("holdings OK")
