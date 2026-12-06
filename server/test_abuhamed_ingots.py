"""Current owner rule: 4 one-ounce ingots per existing gold-carrying boss.
Historical reward decisions follow; assertions use the current regional rule.

The gold ingots of Абу-Хамед's bosses, and Мортимер in its port.

The owner's order of 2026-10-14: «сделай потом абу хамед в таком же формате»
-- Абу-Хамед the way Абри and Донгола were made, Абри's order saying «Там
голду дают 6 (работорговцы) и 8 (живодеры), принимает также Мортимер в
портовом рынке»; «делай как считаешь нужным». The owner named no sums for
Абу-Хамед: the decision taken for him is the ladder's next rung, Вади-Хальфа
1/2/3/5, Абри 6/8, Донгола 10/12, Абу-Хамед 14/16, and every boss of the
town's bank who keeps the boss hours brings gold.

Абу-Хамед's five hour-keeping bosses (bosses.py): the Somali pirates'
Коммодор Марабу 777 in their camp 132 and Капитан Нгоро 778 at the chief's
meeting 133; the Northern Alliance's Генерал Шерхан 8620 at its outpost 168
(band 16-18), and Генерал Шерхан 1037 at its base 263 with Бригадир Табаки
1038 at the base's meeting 274 (band 19-20). The Alliance has three bosses in
two camps, so the sum goes by the camp: the pirates and the outpost 14
ounces, one ingot of ten (4797) and a stack of four of one (7620); the base 16,
one of ten, one of five (4796) and one of one. Rows of data/loot_manual.json
at chance 1.0 (mobs.SURE, outside MAX_DROPS). The treasurers (764, 1024) and
the book-keeper (1736) stand all day and carry none, and nobody else of
Абу-Хамед does. A window of the boss hours holds 170 ounces for the whole
server: Вади-Хальфа's 8, the valley's 1, Абри's 4, Донгола's 4 and
Абу-Хамед's 5.

Мортимер (1188) stands in Абу-Хамед's port 446 by the original's file (its
map name: «Причал ... Обмен золотых слитков»): his stall of the three ingots
for gold at face value, and his 301-307, cashing less the original's 0.05 an
ingot.

In process: the bosses, their rows, seeded rolls, a hundred bags each
through RoomCombat on a real database; with the rule off (LAVA_BOSS_HOURS=
off) no ingot; a boss killed in his window remembered through a restart;
the budget of a window. On a socket, the clock at six in the evening
(LAVA_BOSS_CLOCK): Мортимер in the port with his stall, Коммодор Марабу
shot in his camp 132 with the admin gun and his bag holding 14 ounces, the
ingots cashed at Мортимер's in 446 -- one ack each, the ledger with its rows,
and no gold out of the air.

    LAVA_RES=.../res python3 server/test_abuhamed_ingots.py

Current owner rule (2026-10-26) supersedes historical sums above: 4
one-ounce ingots per existing carrier. Exchanges and existing ingots are unchanged.
"""
import asyncio
import glob
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ENC = "utf-8"
for _k in ("LAVA_BOSS_HOURS", "LAVA_BOSS_STAY", "LAVA_BOSS_TZ", "LAVA_BOSS_CLOCK",
           "LAVA_PASSAGES", "LAVA_PLACEMENTS", "LAVA_QUESTS"):
    os.environ.pop(_k, None)

sys.path.insert(0, HERE)
import accounts      # noqa: E402
import bosses        # noqa: E402
import combat        # noqa: E402
import inventory     # noqa: E402
import items         # noqa: E402
import mobs          # noqa: E402
import names         # noqa: E402
import progression   # noqa: E402
import quests        # noqa: E402
import rooms         # noqa: E402
import world         # noqa: E402
from protocol import decode   # noqa: E402

import testkit  # noqa: E402
from testkit import check, fails  # noqa: E402

I1, I5, I10 = 7620, 4796, 4797
INGOTS = (I1, I5, I10)
OUNCE = progression.GOLD_OUNCE
MORTIMER, MARKET = 1188, 446
CASH = {I1: 301, I5: 302, I10: 303}
ADMIN_GUN, ROUNDS = 1534, 6092
BOSSES = {
    # type: (the camp's sum, the place he stands in, the ingots of his bag)
    777: ("Пираты", 132, {I1: 4}), 778: ("Пираты", 133, {I1: 4}),
    8620: ("Аванпост", 168, {I1: 4}),
    1037: ("База", 263, {I1: 4}), 1038: ("База", 274, {I1: 4}),
}
FACTION_OUNCES = {"Пираты": 4, "Аванпост": 4, "База": 4}
TREASURERS = {764: 132, 1024: 168, 1736: 263}
MARABU = 777
WINDOW_OUNCES, ABUHAMED_OUNCES = 49, 20
DONGOLA = (374, 375, 407, 408)
MT = world.mob_types()


def ingots_of(pairs):
    out = {}
    for t, n in pairs:
        if t in INGOTS:
            out[t] = out.get(t, 0) + n
    return out


def ounces(bag):
    return sum(items.GOLD_INGOTS[t] * n for t, n in bag.items()) // OUNCE


# --- the bosses --------------------------------------------------------------------
check("the five are bosses who keep the boss hours, by names the client has",
      {t: (world.creature_role(t), bosses.keeps_hours(t), names.known(t)) for t in BOSSES},
      {t: ("boss", True, True) for t in BOSSES})
standing = {}
for loc_id in sorted({where for _f, where, _b in BOSSES.values()}):
    room = rooms.Room(world.location(loc_id), rooms.IdAllocator(), MT)
    for npc in room.npcs.values():
        if world.creature_role(npc.type_id) == "boss":
            standing.setdefault(npc.type_id, []).append(loc_id)
check("each stands in his own place: the pirates' camp 132 and their chief's place 133, the outpost 168,"
      " the base 263 and its chief's place 274",
      {t: standing.get(t) for t in BOSSES}, {t: [where] for t, (_f, where, _b) in BOSSES.items()})
check("  ..and the treasurers and the book-keeper stand in the camps all day, carrying no ingot",
      ({t: standing.get(t) for t in TREASURERS}, [bosses.keeps_hours(t) for t in TREASURERS],
       [i for t in TREASURERS for i, *_r in mobs.loot_table(t) + mobs.quest_table(t) if i in INGOTS]),
      ({t: [w] for t, w in TREASURERS.items()}, [False, False, False], []))
check("  ..and the pirates' «Кавторанг» (771), a boss by his type's word who stood in 133 by its file, is"
      " rank and file since and carries none",
      (world.creature_role(771), bosses.keeps_hours(771),
       [i for i, *_r in mobs.loot_table(771) if i in INGOTS]), ("mob", False, []))
_one = {t: ingots_of(mobs.roll_table(t, random.Random(t))) for t in BOSSES}
check("a kill of any gold-carrying camp boss: four ounces under the regional"
      " reward rule",
      {f: sorted({ounces(_one[t]) for t, (ff, _w, _b) in BOSSES.items() if ff == f})
       for f in FACTION_OUNCES}, {f: [n] for f, n in FACTION_OUNCES.items()})
check("each row certain (chance 1.0), outside the cap",
      {t: sorted(i for i, c, _v in mobs.loot_table(t) if c >= mobs.SURE) for t in BOSSES},
      {t: sorted(b) for t, (_f, _w, b) in BOSSES.items()})
check("  ..4 one-ounce ingots (mobs.count_of)",
      {t: {i: mobs.count_of(t, i) for i in b} for t, (_f, _w, b) in BOSSES.items()},
      {t: b for t, (_f, _w, b) in BOSSES.items()})
rng = random.Random(20261014)
seen = {t: sorted({tuple(sorted(ingots_of(mobs.roll_table(t, rng)).items())) for _ in range(1000)})
        for t in BOSSES}
check("seeded, a thousand kills each: exactly his ingots in every one",
      seen, {t: [tuple(sorted(b.items()))] for t, (_f, _w, b) in BOSSES.items()})
full = {t: sorted({tuple(sorted(ingots_of(mobs.loot_for(mobs.stats(t), rng)).items()))
                   for _ in range(300)}) for t in BOSSES}
check("what the body carries adds no ingot (mobs.loot_for)",
      full, {t: [tuple(sorted(b.items()))] for t, (_f, _w, b) in BOSSES.items()})
town_types = set()
for lid in (132, 133, 168, 263, 274, 126, 127, 128, 129, 131, 446, 71, 1261, 177, 196, 156, 624, 163, 53,
            213, 214, 215, 216, 217, 123, 222, 223, 66, 649, 650, 651, 652, 653, 636, 637, 638, 639, 640,
            615, 1014, 1216, 1254, 1273, 666, 667, 668, 1034, 1035, 1036, 1227, 1228, 1229, 1295,
            690, 691, 692, 693, 694):
    town_types |= ({t for _c, t in world.location(lid).spawns if t} | set(world.camp_fill(lid))
                   | {int(r["type"]) for r in world.placed_in(lid)})
check("nobody else of Абу-Хамед's camps, town, quest places, mines, prison, quarry, Academy and bandits'"
      " places carries an ingot",
      sorted(t for t in town_types - set(BOSSES)
             if {r[0] for r in mobs.loot_table(t)} & set(INGOTS)), [])
check("no creature drops a ten-ounce ingot under the temporary hotfix",
      sorted(int(t) for t in mobs.TYPES if I10 in {r[0] for r in mobs.loot_table(int(t))}),
      [])


# --- the budget of a window ----------------------------------------------------------------
# Every creature with a certain ingot that keeps the hours stands in one place
# and comes once a window: the window's gold is the sum of their bags.
rollers = sorted(int(t) for t in mobs.TYPES if {r[0] for r in mobs.loot_table(int(t))} & set(INGOTS))
places = {t: set() for t in rollers}
# A place out of the game stands nobody (data/retired.json places): the copy
# 1171 of the Peacekeepers' camp put Шеф Дженсен down a second time.
with open(os.path.join(os.path.dirname(HERE), "data", "retired.json"), encoding="utf-8") as _fh:
    RETIRED_PLACES = {int(k) for k in json.load(_fh)["places"] if not k.startswith("_")}
for p in glob.glob(os.path.join(world.RES, "locations", "static", "*.xml")):
    lid = int(os.path.basename(p)[:-4])
    if lid in RETIRED_PLACES:
        continue
    try:
        loc = world.location(lid)
    except (KeyError, OSError, ValueError, AttributeError):
        continue
    for _c, t in loc.spawns:
        if t in places and world.belongs_here(t, MT[t][1], MT[t][0], loc.war, lid):
            places[t].add(lid)
    for t in world.camp_fill(lid):
        if t in places:
            places[t].add(lid)
for lid, recs in world.placements().items():
    for r in recs:
        if int(r["type"]) in places:
            places[int(r["type"])].add(int(lid))
window = {t: sum(items.GOLD_INGOTS[i] * mobs.count_of(t, i) for i, c, _v in mobs.loot_table(t)
                 if i in INGOTS and c >= mobs.SURE) // OUNCE for t in rollers}
check("every carrier of a certain ingot keeps the hours and stands in one place",
      {t: (bosses.keeps_hours(t), len(places[t])) for t in rollers},
      {t: (True, 1) for t in rollers})
check("a window of the boss hours holds %d ounces for the whole server: Вади-Хальфа's 8, the"
      " valley's 1, Абри's 8, Донгола's 12, Абу-Хамед's %d" % (WINDOW_OUNCES, ABUHAMED_OUNCES),
      (sum(window.values()), sum(window[t] for t in BOSSES), sum(window[t] for t in DONGOLA),
       window.get(2103)),
      (WINDOW_OUNCES, ABUHAMED_OUNCES, 12, 1))
check("  ..the two Шерханы each once, in their own camps: the outpost 168 and the base 263",
      (sorted(places.get(8620, ())), sorted(places.get(1037, ()))), ([168], [263]))
check("  ..twelve windows a day: %d ounces" % (12 * WINDOW_OUNCES),
      len(bosses.parse_hours(bosses.DEFAULT_HOURS)) * sum(window.values()), 12 * WINDOW_OUNCES)
check("  ..in Абу-Хамед's window twenty ingots, which Мортимер's fee of 0.05 an ingot takes one ounce of",
      (sum(n for t in BOSSES for n in BOSSES[t][2].values()),
       sum(n for t in BOSSES for n in BOSSES[t][2].values()) * (100 - quests.get(CASH[I1]).rew_gold)),
      (20, 100))


# --- a hundred bags each, through RoomCombat and a real database -----------------------
class _Room(object):
    def __init__(self, loc_id):
        self.loc = world.location(loc_id)
        self.npcs = {}
        self.players = {}
        self.ws = False

    def broadcast(self, frame, exclude=None):
        pass


DB0 = os.path.join(tempfile.mkdtemp(), "bags.db")
accounts.DB_PATH = DB0


def _cancel(*rcs):
    for rc in rcs:
        for bag in rc.loot.values():
            if bag.expiry is not None:
                bag.expiry.cancel()


async def _bags():
    store = accounts.Store(DB0)
    combat.RNG.seed(1013)
    out = {}
    for t, (_f, where, _b) in sorted(BOSSES.items()):
        rc = combat.RoomCombat(_Room(where), store)
        shapes = set()
        for i in range(100):
            mob = mobs.Mob(i + 1, t, 10 + 3 * i)
            testkit.kill_and_fade(rc, mob)
            rows = [store.item(u) for u in rc.loot[mob.cell].uniqs]
            shapes.add(tuple(sorted((r["type_id"], r["count"], r["root"]) for r in rows
                                    if r["type_id"] in INGOTS)))
        _cancel(rc)
        out[t] = sorted(shapes)
    store.close()
    return out


async def _rule_off():
    store = accounts.Store(DB0)
    real = bosses.HOURS
    bosses.HOURS = ()
    out = {}
    try:
        for t, (_f, where, _b) in sorted(BOSSES.items()):
            rc = combat.RoomCombat(_Room(where), store)
            mob = mobs.Mob(1, t, 10)
            testkit.kill_and_fade(rc, mob)
            rows = [store.item(u) for u in rc.loot[mob.cell].uniqs] if mob.cell in rc.loot else []
            out[t] = (bosses.keeps_hours(t), len(rows) > 0,
                      sorted(r["type_id"] for r in rows if r["type_id"] in INGOTS))
            _cancel(rc)
    finally:
        bosses.HOURS = real
        store.close()
    return out


def _msk(h, m=0, s=0):
    return datetime(2026, 10, 14, h, m, s, tzinfo=bosses.ZONE).timestamp()


async def _restart():
    db = os.path.join(tempfile.mkdtemp(), "restart.db")
    now = [_msk(18, 0, 5)]
    real = (bosses.clock, combat.CORPSE_DELAY)
    bosses.clock = lambda: now[0]
    combat.CORPSE_DELAY = 0.05
    out = {}

    def room_274(store):
        room = rooms.Room(world.location(274), rooms.IdAllocator(), MT, 274)
        rc = combat.RoomCombat(room, store)
        return room, rc, [m for m in rc.mobs.values() if m.type_id == 1038][0]

    try:
        store = accounts.Store(db)
        room, rc, tabaqui = room_274(store)
        rc.keep_hours()
        out["stands at six"] = tabaqui.eid in room.npcs
        rc.kill(tabaqui, None)
        await asyncio.sleep(0.3)
        out["his bag"] = sorted(ingots_of(
            (store.item(u)["type_id"], store.item(u)["count"])
            for bag in rc.loot.values() for u in bag.uniqs).items())
        out["written down"] = store.boss_kills([rc.boss_spot(tabaqui)]) == {rc.boss_spot(tabaqui): _msk(18)}
        _cancel(rc)
        store.close()
        now[0] = _msk(18, 30)
        store = accounts.Store(db)
        room, rc, tabaqui = room_274(store)
        rc.keep_hours()
        out["after a restart in the window"] = (tabaqui.eid in room.npcs, tabaqui.away)
        now[0] = _msk(20, 0, 5)
        rc.keep_hours()
        out["at eight he comes"] = (tabaqui.eid in room.npcs, tabaqui.alive)
        store.close()
    finally:
        bosses.clock, combat.CORPSE_DELAY = real
    return out


def _run(coro, what):
    try:
        return asyncio.run(coro)
    except Exception:
        import traceback
        fails.append(what + ":\n" + traceback.format_exc())
        return None


check("100 kills each leave a bag with his ingots, a stack per kind",
      _run(_bags(), "the bags"),
      {t: [tuple(sorted((i, n, items.TRASH) for i, n in b.items()))]
       for t, (_f, _w, b) in sorted(BOSSES.items())})
check("with the rule off, every boss's bag holds his loot and no ingot",
      _run(_rule_off(), "the rule off"), {t: (False, True, []) for t in BOSSES})
check("Бригадир Табаки killed in his window stays away through a restart until the next one",
      _run(_restart(), "a restart in the window"),
      {"stands at six": True, "his bag": [(I1, 4)], "written down": True,
       "after a restart in the window": (False, True), "at eight he comes": (True, True)})


# --- Мортимер in the port --------------------------------------------------------------------
check("Мортимер stands in Абу-Хамед's port 446 by the original's own file, with no row of"
      " data/placements.json there",
      ([t for _c, t in world.location(MARKET).spawns].count(MORTIMER),
       [int(r["type"]) for r in world.placed_in(MARKET)], world.location(MARKET).war), (1, [], 0))
room = rooms.Room(world.location(MARKET), rooms.IdAllocator(), MT)
check("  ..and the room stands him, one Мортимер, by the rules of every place (rooms.placement_problems"
      " finds nothing wrong with the table)",
      ([n.type_id for n in room.npcs.values()].count(MORTIMER), rooms.placement_problems(MT)), (1, []))
check("  ..his stall, the three ingots, and his cashing and change wherever he stands",
      (items.stock_for(MORTIMER), quests.given_by(MORTIMER)),
      ([I1, I5, I10], [301, 302, 303, 304, 305, 306, 307, 8800, 8801, 8802, 8803]))
check("  ..cashing pays the ounces less 0.05: 0.95 and 9.95",
      [quests.get(CASH[t]).rew_gold for t in (I1, I10)], [95, 995])


# --- the server ----------------------------------------------------------------------
def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


PORT_NO = free_port()
DB = os.path.join(tempfile.mkdtemp(), "ingots.db")
accounts.DB_PATH = DB
_store = accounts.Store(DB)
_store.register("assayer", "secret")
_store.close()
CRED = accounts.credential("assayer", "secret")
CLOCK = datetime(2026, 10, 14, 18, 0, 5)
MARKET_CELL = world.cell_of(MARKET)
env = dict(os.environ, LAVA_PORT=str(PORT_NO), LAVA_HOST="127.0.0.1", LAVA_DB=DB,
           LAVA_CHEATS="1", LAVA_GX=str(MARKET_CELL[0]), LAVA_GY=str(MARKET_CELL[1]),
           LAVA_AP_REGEN="25", LAVA_RESPAWN="600", LAVA_SEED="9", LAVA_POLICY_PORT="0",
           LAVA_BOSS_CLOCK=CLOCK.isoformat())
# Fixture edits its logged-out character; presence is covered separately.
env["LAVA_COMBAT_LINGER"] = "0"
LOG = os.path.join(os.path.dirname(DB), "server.log")
srv = subprocess.Popen([sys.executable, "server.py"], cwd=HERE, env=env,
                       stdout=open(LOG, "w"), stderr=subprocess.STDOUT, text=True)


@testkit.scene_client
class Client:
    def __init__(self, sock):
        self.s = sock
        self.buf = b""
        self.seen = []

    def send(self, text):
        self.s.sendall(text.encode(ENC) + b"\x00")

    def _recv(self, timeout):
        self.s.settimeout(max(0.01, timeout))
        try:
            chunk = self.s.recv(65536)
        except socket.timeout:
            return False
        if not chunk:
            return False
        self.buf += chunk
        return True

    def _drain(self):
        parts = self.buf.split(b"\x00")
        self.buf = parts.pop()
        out = [decode(f.decode(ENC)) for f in parts if f]
        self.seen += out
        return out

    def frames(self, wait=0.6):
        deadline = time.time() + wait
        while time.time() < deadline:
            if not self._recv(deadline - time.time()):
                break
        return self._drain()

    def until(self, pred, wait=3.0):
        out = []
        deadline = time.time() + wait
        while time.time() < deadline:
            self._recv(deadline - time.time())
            new = self._drain()
            out += new
            if any(pred(f) for f in new):
                break
        return out


def named(frames, name):
    return [p for n, p in frames if n == name]


def acks(frames):
    return [p["res"] for p in named(frames, "cmdAck")]


def entity(target_id):
    return "x1%08x" % target_id


def enter(c):
    c.send("lenter;accept=1;")
    got = c.frames(wait=2)
    return got, named(got, "lenter")[0]["pos"]


def goto(c, loc):
    c.send("userMsg;entry=@/goto %d@;group=0;" % loc)
    c.until(lambda f: f[0] == "lcall")
    return enter(c)


def npc(frames, type_id, frame="userInfo_Trader"):
    return next((p for p in named(frames, frame) if p["name"] == type_id), {})


def chat(c, line):
    c.send("userMsg;entry=@%s@;group=0;" % line)
    return c.until(lambda f: f[0] == "userMsg") + c.frames(0.3)


def bag_of(char_id, type_id):
    probe = accounts.Store(DB)
    try:
        return sum(r["count"] for r in probe.items_of(char_id)
                   if r["type_id"] == type_id and r["slot"] == inventory.BAG)
    finally:
        probe.close()


def shoot(c, gun, target, tries=40):
    """Fire the admin gun at an entity until it falls: the frames of its
    death, or None."""
    for _ in range(tries):
        c.send("ss_use;type=16;obj=x%s;target=%s;" % (gun, entity(target)))
        got = c.until(lambda f: f[0] == "ss_di_firearm"
                      or (f[0] == "cmdAck" and f[1].get("res")), 3) + c.frames(0.3)
        if [p for p in named(got, "lch") if p.get("dead") == target]:
            return got
        time.sleep(0.5)
    return None


def money(char_id):
    probe = accounts.Store(DB)
    try:
        return tuple(probe.money(char_id))
    finally:
        probe.close()


def ledger(char_id):
    probe = accounts.Store(DB)
    try:
        return probe.ledger(char_id)
    finally:
        probe.close()


CHAR = None
try:
    c = Client(testkit.connect(PORT_NO, srv, LOG, None))
    c.send("hello;minor=2;major=0;")
    c.send("login;hash=@%s@;" % CRED)
    c.frames()
    c.send("newPers;res=1;sex=0;name=@assayer@;")
    c.frames()
    c.send("logout;")
    c.frames(0.3)
    c.s.close()
    time.sleep(0.3)
    probe = accounts.Store(DB)
    CHAR = probe.db.execute("SELECT id FROM characters WHERE name = ?", ("assayer",)).fetchone()["id"]
    # Boss loot/quests are checked with an admin gun, not a balance loadout.
    probe.save_stats(CHAR, [("attrib", progression.STRENGTH, 1000, 0, 0),
                            ("attrib", progression.INTELLECT, 1000, 0, 0)])
    probe.close()
    c = Client(testkit.connect(PORT_NO, srv, LOG, None))
    c.send("hello;minor=2;major=0;")
    c.send("login;hash=@%s@;" % CRED)
    c.frames()
    c.send("selPers;num=0;")
    c.until(lambda f: f[0] == "lcall")
    arrival, pos = enter(c)

    # --- Мортимер in the port --------------------------------------------------------------
    check("the port of Абу-Хамед: the room the player stands in",
          [p["id"] for p in named(c.seen, "lcall")][-1:], [MARKET])
    mort = npc(arrival, MORTIMER)
    check("Мортимер is there: a stall of the three ingots, his cashing and change on offer",
          (mort.get("can_trade"), mort.get("type_list"), mort.get("give_quests")),
          (1, [I1, I5, I10], [301, 302, 303, 304, 305, 306, 307, 8800, 8801, 8802, 8803]))
    check("  ..every inhabitant by a name the client has",
          [p["name"] for n, p in arrival if n.startswith("userInfo_") and n != "userInfo_Player"
           and not names.known(p["name"])], [])

    # The gold-exchange scenario uses a character of this region's level;
    # it is not a level-zero survival test while walking past moving guards.
    chat(c, "/skill 1 17")

    # --- the admin gun, loaded --------------------------------------------------------------
    gun = str(named(chat(c, "/give %d" % ADMIN_GUN), "ss_obj_status")[0]["obj"])
    rounds = str(named(chat(c, "/give %d 50" % ROUNDS), "ss_obj_status")[0]["obj"])
    c.send("ss_get;target=0;slot=11;")
    held = [str(x) for x in c.frames()[0][1]["o_list"]]
    if held[6] != "0":
        c.send("ss_move;obj=x%s;to=2048;from=512;" % held[6])
        c.frames()
    c.send("ss_move;obj=x%s;to=512;from=2048;" % gun)
    c.frames()
    c.send("ss_use;target=x%s;obj=x%s;type=1;" % (rounds, gun))
    c.until(lambda f: f[0] == "ss_di_firearm")

    # --- Коммодор Марабу, in his camp at six ------------------------------------------------------
    where = BOSSES[MARABU][1]
    arrival, pos = goto(c, where)
    place = world.location(where)
    infos = {p["id"]: p["name"] for p in named(arrival, "userInfo")}
    placed = {p["newUser"]: p["pos"] for p in named(arrival, "lch")
              if "newUser" in p and p["newUser"] in infos}
    boss_ids = [i for i, t in infos.items() if t == MARABU]
    check("at six Коммодор Марабу is in his camp", len(boss_ids), 1)
    dead = None
    if boss_ids:
        boss = boss_ids[0]
        home = placed[boss]
        others = [cell for i, cell in placed.items() if i != boss and mobs.stats(infos[i]).aggro]
        reach = mobs.stats(MARABU).aggro
        wary = max(mobs.stats(infos[i]).aggro for i in placed if i != boss) + 0.5
        spots = sorted((mobs.hex_distance(cell, home, place.width), cell)
                       for cell in range(place.width * place.height)
                       if cell not in place.obstacles and cell not in placed.values()
                       and reach + 0.5 < mobs.hex_distance(cell, home, place.width) <= max(items.params_of(ADMIN_GUN)["max_range"])
                       and mobs.line_of_fire(place, cell, home) is None
                       and all(mobs.hex_distance(cell, o, place.width) > wary for o in others))
        check("there is a place to shoot him from", bool(spots), True)
        assert spots, 'no firing cell for Marabu'
        shot_range = max(items.params_of(ADMIN_GUN)["max_range"])
        def in_sight(cell):
            target = c.scene_cells.get(boss, home)
            return (mobs.hex_distance(cell, target, place.width) <= shot_range
                    and mobs.line_of_fire(place, cell, target) is None)
        enemies = {i for i in placed if i != boss and mobs.stats(infos[i]).aggro}
        testkit.clear_approach(c, in_sight, lambda eid: shoot(c, gun, eid), enemies,
                               max(items.params_of(ADMIN_GUN)["max_range"]))
        pos = c.scene_pos
        dead = shoot(c, gun, boss)
    check("Коммодор Марабу falls", dead is not None, True)
    got = list(dead or [])
    if not named(got, "ss_loot"):
        got += c.until(lambda f: f[0] == "ss_loot", 5)
    bag_at = [p["hex"][0] for p in named(got, "ss_loot") if p.get("s_status") == 1]
    check("his bag lies where he fell", len(bag_at), 1)
    if bag_at and boss_ids:
        placed_now = dict(placed)
        for n, p in c.seen:
            if n == "userMove" and p.get("id") in placed_now:
                placed_now[p["id"]] = p["path"][-1]
        # The camp's men stand closer to their boss than the chief's place's
        # to theirs: whoever would see the player at the bag is shot first,
        # from where he stands, and lies there until the respawn (600 s).
        near = [i for i, cell in placed_now.items() if i != boss_ids[0] and i in c.scene_cells
                and mobs.stats(infos[i]).aggro
                and mobs.hex_distance(cell, bag_at[0], place.width) <= wary + 1]
        downed = [i for i in near if shoot(c, gun, i, 10) is not None]
        check("  ..the fighters beside the bag shot first", sorted(downed), sorted(near))
        placed_now = {i: cell for i, cell in placed_now.items() if i not in downed}
        for n, p in c.seen:
            if n == "userMove" and p.get("id") in placed_now:
                placed_now[p["id"]] = p["path"][-1]
        testkit.walk_frames(c, bag_at[0])
        c.send("ss_create;s_type=0;target=%d;" % bag_at[0])
        check("the bag opens", acks(c.frames()), [0])
        c.send("ss_get;slot=24;")
        lst = [str(x) for x in named(c.frames(), "ss_ack")[0]["o_list"]]
        oids = [inventory.parse_oid(o) for o in lst[lst.index("0") + 1:]]
        probe = accounts.Store(DB)
        stacks = sorted((t, probe.item(u)["count"]) for u, t, _r in oids if t in INGOTS)
        probe.close()
        print("  ..  Коммодор Марабу left %s" % sorted(t for _u, t, _r in oids))
        check("in it: 4 one-ounce ingots", stacks, [(I1, 4)])
        c.send("ss_upd;s_status=3;obj=x0;param=1;")
        check("taken whole, one ack", acks(c.frames(0.8))[:1], [0])
        c.send("ss_upd;s_status=0;obj=x0;param=1;")
        c.frames(0.3)
    check("4 ounces in the bag", (bag_of(CHAR, I10), bag_of(CHAR, I1)), (0, 4))

    # --- cashed at Мортимер's, in the port ---------------------------------------------------
    arrival, pos = goto(c, MARKET)
    mid = npc(arrival, MORTIMER).get("id", 0)
    purse0 = money(CHAR)
    cashed = []
    for t in (I1,) * 4:
        before = money(CHAR)
        testkit.contact_npc(c, mid)
        c.send("q_st;mob=%d;q_idx=%d;" % (mid, quests.given_by(MORTIMER).index(CASH[t])))
        got = c.frames(0.8)
        q_id = [p["q_id"] for n, p in got if n.startswith("q_di_")][:1]
        testkit.contact_npc(c, mid)
        c.send("q_co;obj_idx=0;mob=%d;q_id=%d;" % (mid, (q_id or [0])[0]))
        got = c.frames(0.8)
        after = money(CHAR)
        cashed.append((t, acks(got), after[1] - before[1], after[0] - before[0]))
    check("cashing the one-ounce ingot: one ack, 0.95 on the account,"
          " no afro", cashed, [(I1, [0], 95, 0)] * 4)
    check("  ..the ingot gone from the bag", [bag_of(CHAR, t) for t in INGOTS], [0, 0, 0])
    check("  ..4 ounces of loot made 3.80 on the account, the fee 0.05 for the ingot: no gold"
          " out of the air", money(CHAR)[1] - purse0[1], 380)
    rows = [(r["source"], r["ref"], r["afro"], r["gold"]) for r in ledger(CHAR)]
    check("the ledger: the cashing under quest and its type",
          sorted(r for r in rows if r[0] == "quest"), [("quest", 301, 0, 95)] * 4)
    check("  ..and the ledger holds what the purse holds",
          (sum(r[2] for r in rows), sum(r[3] for r in rows)), money(CHAR))
    c.send("logout;")
    c.frames(0.5)
except Exception:
    import traceback
    fails.append("the test itself broke:\n" + traceback.format_exc())
finally:
    srv.terminate()
    srv.wait(timeout=5)
    with open(LOG, encoding="utf-8", errors="replace") as fh:
        out = fh.read()
    if "Traceback" in out:
        fails.append("server logged a traceback:\n" + out[-2500:])
    elif fails:
        story = [ln for ln in out.splitlines() if "C->S" in ln or "  ..  " in ln]
        fails.append("server log, commands and notes:\n" + "\n".join(story[-50:]))

print()
if fails:
    print("FAILED %d:" % len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("abuhamed ingots OK")
