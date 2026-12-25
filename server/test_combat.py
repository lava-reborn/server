"""Shoot a starving dog, get bitten, loot the corpse, die, come back home.

Every exchange is the client's own: ItemActivator.as sends the ss_use, and
Location.as, Loot.as, Resurrector.as and PersEquip.as read the answers in the
order checked here (recon/analysis/combat.md 1-3, invariants in 10). The
fight happens in location 100, the dump behind the black market, where quest
5 sends the player for three dogs; the dog nearest the entrance stands 6.2
hexes away, one more than its aggro radius, so the first shot is the
player's. Quest 5, «Голодные собаки», was one of the black market's
placeholders that left data/quests.json on 2026-09-28 (the plan's gold
taps); the suite keeps it as a fixture of its own table (LAVA_QUESTS).

Randomness is real (hits, misses, damage), so the fight is a loop that
checks the shape of every burst rather than a fixed transcript, and the AP
regeneration and the combat timeouts are shortened through the environment
to keep the whole thing under a minute.
"""
import asyncio
import copy
import json
import math
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ENC = "utf-8"

# The dogs' errand at Техногик (652), as it stood in data/quests.json until
# 2026-09-28: the real table with it put back, for this process and the
# server alike (quests.quests_path).
DOGS_Q = dict(type=5, kind="kill_mobs", name="Голодные собаки",
              start="Голодные собаки таскают со склада всё, что плохо лежит.",
              notfinish="Собаки всё ещё здесь.", finish="Тише стало.",
              give=[652], take=[652], mobs_kill=[82], num_kill=[3], rew_afro=40,
              repeatable=1)
with open(os.path.join(os.path.dirname(HERE), "data", "quests.json"), encoding="utf-8") as _fh:
    _TABLE = json.load(_fh)
_TABLE["quests"].append(DOGS_Q)
QUESTS_FILE = os.path.join(tempfile.mkdtemp(), "quests.json")
with open(QUESTS_FILE, "w", encoding="utf-8") as _fh:
    json.dump(_TABLE, _fh, ensure_ascii=False)
os.environ["LAVA_QUESTS"] = QUESTS_FILE

sys.path.insert(0, HERE)
import accounts
import storage
import battle_balance
import combat
import inventory
import items
import new_year
import mobs
import progression
import quests
import world
from protocol import decode


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


PORT = free_port()
DB = os.path.join(tempfile.mkdtemp(), "combat.db")
accounts.DB_PATH = DB
_store = accounts.Store(DB)
_store.register("gunner", "secret")
_store.close()
CRED = accounts.credential("gunner", "secret")

import testkit  # noqa: E402
from testkit import check, fails  # noqa: E402


# --- the formulas and the geometry, in process --------------------------------
# Wiki "Броня": 100 damage against armour 60 -> 40 HP, 60 SP; 120 -> 0/100;
# 0 -> 100/0, for a weapon with no separate stamina damage. Missing stamina
# spills into HP; a crit bypasses armour.
check("armour turns damage into stamina loss", combat.split_damage(100, 60, 0, False, 1000), (40, 60))
check("armour above the damage absorbs everything", combat.split_damage(100, 120, 0, False, 1000), (0, 100))
check("no armour, all HP", combat.split_damage(100, 0, 0, False, 1000), (100, 0))
check("missing stamina spills into HP", combat.split_damage(100, 60, 0, False, 20), (80, 20))
check("a crit ignores armour and deals equal health and stamina damage",
      combat.split_damage(100, 60, 0, True, 1000), (100, 100))
for stamina, expected in ((100, (50, 50)), (20, (50, 20)), (0, (50, 0))):
    check("a 50 critical hit with %d stamina never gains health damage" % stamina,
          combat.split_damage(50, 100, 1, True, stamina), expected)
check("piercing eats into the armour", combat.split_damage(100, 60, 10, False, 1000), (50, 50))
check("a gun's stamina component adds to the health damage redirected by armour",
      combat.split_damage(15, 11, 1, False, 1000, st_dmg=15), (5, 25))
check("a critical bullet uses H for both pools, without adding the weapon's S",
      combat.split_damage(15, 100, 1, True, 1000, st_dmg=30), (15, 15))
check("a crit's stamina damage is capped without overflowing into health",
      combat.split_damage(15, 100, 1, True, 5, st_dmg=15), (15, 5))
check("a blow lands on stamina first", combat.melee_split(10, False, 4), (6, 4))
# Wiki "Расчет углового отклонения": the bracket of МР runs from 2.5 for
# nobody to 1.1 for Стрельба 20 and spec 5; a gun's target_size is its
# scatter at max_range, so the cone is that over the range per hex; the
# target is 0.3 wide, and a shot hits as often as the target fits the cone.
check("spread factor: a novice 2.5, a master 1.1, out of range clamped",
      [round(combat.spread_factor(s, p), 3) for s, p in ((0, 0), (20, 5), (10, 2), (99, 9), (-3, -1))],
      [2.5, 1.1, 1.875, 1.1, 2.5])
WALTHER = combat.cone_of(combat.spread_factor(0, 0), 0.8, 1, 10)      # P99, first mode
check("a Walther's cone in a novice's hands is 0.2 a hex", round(WALTHER, 3), 0.2)
check("  ..a hit every time inside the target's width, then the target over the cone",
      [round(combat.hit_probability(WALTHER, d), 2) for d in (1, 2, 3, 5, 10)],
      [1.0, 0.75, 0.5, 0.3, 0.15])
check("  ..a master at five hexes two times in three, at ten one in three",
      [round(combat.hit_probability(combat.cone_of(1.1, 0.8, 1, 10), d), 2) for d in (5, 10)],
      [0.68, 0.34])
check("  ..and a precise round tightens it",
      combat.hit_probability(combat.cone_of(2.5, 0.8, 0.8, 10), 5) > combat.hit_probability(WALTHER, 5), True)
check("the admin gun never misses across a location",
      combat.hit_probability(combat.cone_of(2.5, 0.01, 1, 64), 64), 1.0)
_rng = random.Random(7)
_offsets = [combat.bullet_offset(WALTHER, 5, _rng) for _ in range(2000)]
check("a bullet lands inside the cone, either side of the line",
      (max(abs(o) for o in _offsets) <= 0.5, min(_offsets) < 0 < max(_offsets)), (True, True))
check("  ..and on target about as often as the probability says (30% at five hexes)",
      abs(sum(combat.on_target(o) for o in _offsets) / 2000.0 - 0.3) < 0.04, True)
# A designed gun stands beside a wiki one: the training pistol (3728, CLASS_SHAPE
# PISTOL, 14/10/6 hexes) shows the class's 8 at a hundred metres, a burst
# mode 1.5 and 2 times that (items.MODE_SPREAD).
_training = items.designed_info(3728)[1]
check("a designed pistol scatters like the wiki's: 8, 12 and 16 at a hundred metres",
      [round(100 * ts / r, 1) for ts, r in zip(_training["target_size"], _training["max_range"])],
      [8.0, 12.0, 16.0])
# A bullet at a mark the gun does not reach drops at max_range along the line
# of aim (combat.stray), on open ground: no wall, a faMiss that far out. The
# dump (100): the farthest cell with a clear line from one near the middle,
# and a gun that reaches half way.
_open = world.location(100)
_mid = (_open.height // 2) * _open.width + _open.width // 2
_from = min((c for c in range(_open.width * _open.height) if c not in _open.obstacles),
            key=lambda c: mobs.hex_distance(c, _mid, _open.width))
_clear = [c for c in range(_open.width * _open.height) if c not in _open.obstacles
          and mobs.line_of_fire(_open, _from, c) is None]
_at = max(_clear, key=lambda c: mobs.hex_distance(c, _from, _open.width))
_reach = max(1, int(mobs.hex_distance(_from, _at, _open.width) // 2))
_kind, _where = combat.stray(_open, _from, _at, 0.0, _reach)
_fx, _fy = mobs.real(_from, _open.width)
check("a shot at a mark twice the gun's reach away lands at the reach, short of the mark",
      (_kind, abs(math.hypot(_where["x"] - _fx, _where["y"] - _fy) - _reach) < 0.3), ("faMiss", True))


# The same through the burst itself (RoomCombat.burst), where the line to the
# mark was asked for a wall before the reach was: a rock far past the gun's
# reach, on the line to a mark farther still, took every bullet -- the client
# drew the rounds flying twenty hexes into it. A mark on the ground (no
# creature to stand in the way) three to four reaches off in the dump, the
# first rock on the line more than two reaches off: every bullet comes down
# on the way, within reach, and none hits that rock.
class _Ground(object):
    def __init__(self, loc):
        self.loc, self.npcs, self.sent, self.players = loc, {}, [], []

    def broadcast(self, frame, exclude=None):
        self.sent.append(frame)


_SHORT = 4
_line = None
for _a in sorted(c for c in range(_open.width * _open.height) if c not in _open.obstacles):
    for _b in range(_a % 5, _open.width * _open.height, 5):
        if _b in _open.obstacles or not \
                3 * _SHORT <= mobs.hex_distance(_a, _b, _open.width) <= 4 * _SHORT:
            continue
        _w = combat.shot_wall(_open, _a, _b)
        if _w is not None and mobs.hex_distance(_a, _w, _open.width) > 2 * _SHORT:
            _line = (_a, _b, _w)
            break
    if _line:
        break
_a, _b, _w = _line
_ground = _Ground(_open)
_rc = combat.RoomCombat(_ground, None)
_shooter = type("Shooter", (), {"cell": _a, "eid": 1, "is_player": True})()
_rc.burst(_shooter, None, _b, combat.Weapon(
    num_shots=5, dmin=1, dmax=1, opt_lo=1, opt_hi=2, max_range=_SHORT, piercing=1,
    cone=0.05, crit=0, skill=progression.SHOOTING, spec=None), 5)
_fates = [(n, p) for n, p in _ground.sent if n in ("faHit", "faMiss", "faWall")]
_sx, _sy = mobs.real(_a, _open.width)
check("a burst at a mark past the gun's reach: every bullet comes down within reach, "
      "none into the rock beyond it",
      ([n for n, _p in _fates],
       all(math.hypot(p["x"] - _sx, p["y"] - _sy) <= _SHORT + 0.3
           for n, p in _fates if n == "faMiss")),
      (["faMiss"] * 5, True))


# --- a shotgun's charge and ammunition ---------------------------------------
# A shotgun's mode counts pellets, not rounds (combat.pull): one pull spends
# one round on the full charge of shot. It used to spend a round a pellet,
# so Сайга-12 (5 rounds, 6 pellets) emptied on one pull, and the damage
# shrank with what was left (the last round fired one pellet in six).
class _Mag(object):
    def __init__(self, type_id, ammo):
        self.row = dict(uniq=7, char_id=1, type_id=type_id, ammo_count=ammo, ammo_type=items.params_of(type_id)["comp_array"][0], brk=500,
                        root=items.FIRE_ARM, slot=inventory.PRIMARY)

    def item(self, uniq):
        return dict(self.row)

    def update_item(self, uniq, **fields):
        self.row.update(fields)


class _PullFighter(combat.Fighter):
    rc = None


def _pull(type_id, mode, ammo, drop=0):
    async def run():
        return _pull_in_loop(type_id, mode, ammo, drop)
    return asyncio.run(run())


def _pull_in_loop(type_id, mode, ammo, drop=0):
    """One pull of the real gun through Fighter.fire_now: (pellets the client
    is told of, pellets that fly, rounds left, durability lost). drop is
    what the magazine loses during the aim."""
    si = items.params_of(type_id)
    shots, rounds = combat.pull(si, mode, ammo)
    mag = _Mag(type_id, ammo - drop)
    flew = []
    rc = type("RC", (), {"room": type("R", (), {"ws": False})(),
                         "within_fire": lambda *a: False,
                         "burst": lambda _rc, _sh, _t, _c, _w, live, *_a, **_timing:
                         flew.append(live) or (0, 0, 0, False)})()
    char = progression.Character()
    for skill in char.skill:
        skill[0] = 20
    for spec in char.spec:
        spec[0] = 5
    sent = []
    sess = type("S", (), {"char_id": 1, "send": lambda _, cmd, **p: sent.append((cmd, p)),
                          "character": lambda *a: char,
                          "inv": type("I", (), {"store": mag,
                                                "push_di": lambda *a: None})()})()
    fighter = _PullFighter(sess)
    fighter.rc = rc
    fighter.fire_now(7, None, 0, combat.Weapon(
        num_shots=shots, dmin=1, dmax=1, opt_lo=0, opt_hi=0, max_range=1, piercing=1,
        cone=0, crit=0, skill=progression.SHOOTING, spec=None), 0, rounds, mode=mode)
    if ammo == drop:
        check("empty magazine cancels aim without a fabricated burst",
              (flew, [p for k, p in sent if k == "actionCancel"]),
              ([], [dict(release=1, stop_aim=1)]))
        return shots, 0, mag.row["ammo_count"], 500 - mag.row["brk"]
    return shots, flew[0], mag.row["ammo_count"], 500 - mag.row["brk"]


_wear = combat.WEAR_PER_ROUND
combat.WEAR_PER_ROUND = 1
check("ordinary shotgun shells and per-projectile emitter batteries: Сайга-12 full, "
      "then on its last round, ИЖ-27, КС-12's third mode, the Излучатель's third",
      [_pull(25899, 0, 5), _pull(25899, 0, 1), _pull(25876, 0, 2),
       _pull(7072, 2, 4), _pull(1570, 2, 10)],
      [(6, 6, 4, 1), (6, 6, 0, 1), (6, 6, 1, 1), (10, 10, 3, 1), (9, 9, 1, 9)])
check("a burst still spends a round a bullet, and a short magazine fires what it holds",
      [_pull(25636, 1, 16), _pull(25636, 1, 1), _pull(5842, 0, 14)],
      [(2, 2, 14, 2), (1, 1, 0, 1), (6, 6, 13, 1)])
check("an empty shotgun cancels during aim, a partial burst fires the remaining round",
      [_pull(25899, 0, 1, drop=1), _pull(25636, 1, 2, drop=1)],
      [(6, 0, 0, 0), (2, 1, 0, 1)])
combat.WEAR_PER_ROUND = _wear


# --- the line of fire: strays, cover, a rifle's round going through ------------
# A row of the dump clear for eight hexes, the shooter at its west end, dogs
# (they fight back, so a round may hit them) on it. Where each round lands
# is set by hand (bullet_offset), the damage is 10 and never a crit.
_row = next(a for a in range(_open.width * _open.height)
            if a % _open.width < _open.width - 8
            and not any(c in _open.obstacles for c in range(a, a + 8)))


def _scene(**at):
    """A room on the dump with a creature of the given type on each cell
    named (offset from the shooter): returns rc, the bodies by name."""
    ground = _Ground(_open)
    rc = combat.RoomCombat(ground, None)
    out = {}
    for n, (name, (dx, type_id)) in enumerate(sorted(at.items())):
        out[name] = rc.mobs[100 + n] = mobs.Mob(100 + n, type_id, _row + dx)
    return rc, ground, out


def _fire(rc, target, offsets, through=False, gun=None, live=None):
    shooter = type("Shooter", (), {"cell": _row, "eid": 1, "is_player": True,
                                   "hit_exchanged": lambda self, t: None,
                                   "character": lambda self: SimpleNamespace(level=20)})()
    if gun is None:
        gun = combat.Weapon(num_shots=len(offsets), dmin=10, dmax=10, opt_lo=0,
                            opt_hi=0, max_range=10, piercing=1, cone=0.1, crit=0,
                            skill=None, spec=None, through=through)
    left = list(offsets)
    keep = combat.bullet_offset
    combat.bullet_offset = lambda cone, dist, rng=None: left.pop(0)
    try:
        others = []

        async def shoot():      # hit_landed reads the loop's clock
            return rc.burst(shooter, target, target.cell, gun,
                            gun.num_shots if live is None else live, others)
        res = asyncio.run(shoot())
    finally:
        combat.bullet_offset = keep
    return res, others


def _fates(ground):
    return [(n, p.get("target"), p.get("dmg", 0) + p.get("sdmg", 0) if n == "faHit" else None)
            for n, p in ground.sent if n in ("faShot", "faHit", "faMiss", "faWall")]


def _player_shooter():
    """A player's round, for the rule of who is a body: Fighter's own
    methods over seats that only answer them."""
    class _F(object):
        is_player = True

        def __init__(self, cell, eid, mate=False):
            self.cell, self.eid, self.mate = cell, eid, mate
            self.sess = type("S", (), {"combat": self})()

        def present(self, rc):
            return True

        def newbie_ground(self):
            return False
    return _F


DOG = 82
_rc, _gr, _d = _scene(mark=(3, DOG), behind=(5, DOG))
(_h, _s, _hits, _k), _oth = _fire(_rc, _d["mark"], [0.2])
check("a round past its mark hits the creature behind it, not the mark",
      (_hits, [(b.eid, h + s) for b, h, s, _dead, _p in _oth]),
      (0, [(_d["behind"].eid, 10)]))
_rc, _gr, _d = _scene(mark=(3, DOG), behind=(5, 409))
_fire(_rc, _d["mark"], [0.2])
check("  ..but a box behind it is no body: the round flies on past",
      [n for n, _t, _x in _fates(_gr) if n != "faShot"] in (["faMiss"], ["faWall"]), True)
_rc, _gr, _d = _scene(cover=(2, DOG), mark=(4, DOG))
(_h, _s, _hits, _k), _oth = _fire(_rc, _d["mark"], [0.12, 0.05])
check("a creature in front takes a third off the window: 0.12 off the line hits it, "
      "0.05 still hits the mark",
      (_hits, [b.eid for b, *_r in _oth]), (1, [_d["cover"].eid]))
check("  ..and the window behind three in front is nothing", combat.cover_window(3), 0.0)
_rc, _gr, _d = _scene(mark=(2, DOG), behind=(4, DOG))
(_h, _s, _hits, _k), _oth = _fire(_rc, _d["mark"], [0.0], through=True)
check("a rifle's round through its mark hits the one behind for half",
      (_h + _s, [(b.eid, h + s) for b, h, s, _dead, _p in _oth]), (10, [(_d["behind"].eid, 5)]))
check("  ..in one pair, the one behind first and with no damage shown, the mark "
      "last with it (endOfShot shows the last body hit only)",
      _fates(_gr), [("faShot", None, None), ("faHit", _d["behind"].eid, 0),
                    ("faHit", _d["mark"].eid, 10), ("faShot", None, None)])
_rc, _gr, _d = _scene(mark=(2, DOG), behind=(4, DOG))
_fire(_rc, _d["mark"], [0.0, 0.2, 0.2])
check("a burst that hit its mark once and strays twice: the mark's pair goes last",
      [t for n, t, _x in _fates(_gr) if n == "faHit"],
      [_d["behind"].eid, _d["behind"].eid, _d["mark"].eid])
check("  ..and the stray hits carry no damage the client would pile up",
      [x for n, t, x in _fates(_gr) if n == "faHit" and t == _d["behind"].eid], [0, 0])

_rc, _gr, _d = _scene(dog=(6, DOG))
_F = _player_shooter()
_me, _mate, _stranger = _F(_row, 1), _F(_row + 2, 2, mate=True), _F(_row + 4, 3)
_me.pvp_allowed = lambda: True
_me.allied = lambda f: f.mate
_gr.players = [_me.sess, _mate.sess, _stranger.sess]
_gun = combat.Weapon(num_shots=1, dmin=1, dmax=1, opt_lo=0, opt_hi=0, max_range=10,
                     piercing=1, cone=0, crit=0, skill=None, spec=None)


def _who(shooter, gun=_gun):
    return sorted(b.eid for b in _rc.bodies(shooter, None, gun).values())


check("a player's round may hit a creature and a stranger, never his party",
      _who(_me), [3, _d["dog"].eid])
_me.pvp_allowed = lambda: False
check("  ..and no player where players may not be attacked", _who(_me), [_d["dog"].eid])
_me.pvp_allowed = lambda: True
check("  ..nor with a gun a quest lends", _who(_me, _gun._replace(at_players=False)),
      [_d["dog"].eid])
_dog = _d["dog"]
check("a creature's round may hit any player, and no creature",
      _who(type("M", (), {"cell": _dog.cell, "eid": _dog.eid, "is_player": False})()),
      [1, 2, 3])


# --- firearm health and stamina damage, from aiming to the wire ---------------
# FireArm.initialize and Annotation read two ranges from ss_si_firearm.
# Ordinary hits retain the armour's HP/SP split, including rifle penetration.
# On a crit (owner, 2026-10-10), H hits both pools, capped by remaining SP
# without overflow into HP or an additional S component.
# Capture the real use_fire timer payload, then resolve it against a durable
# body with known armour. Fix the rolls, not the damage parameters, so losing
# st_damage on the way from the item to Weapon or faHit fails these checks.
async def _aimed_weapon(type_id, mode=0):
    shot = asyncio.get_running_loop().create_future()
    row = dict(uniq=7, root=items.FIRE_ARM, slot=inventory.PRIMARY,
               type_id=type_id, cur_mode=mode, ammo_count=10, brk=500, ammo_type=0)
    ground = _Ground(_open)
    ground.ws = False
    rc = SimpleNamespace(room=ground, set_ws=lambda ws: setattr(ground, "ws", ws))
    ch = progression.Character()
    for skill in ch.skill:
        skill[0] = 20
    for spec in ch.spec:
        spec[0] = 5
    sess = SimpleNamespace(on_map=False, loc=_open, pos=_row, pid=1,
                           character=lambda: ch, send=lambda *a, **k: None,
                           inv=SimpleNamespace(find=lambda obj: row))
    fighter = _PullFighter(sess)
    fighter.rc = rc
    fighter.fire_now = lambda uniq, target, cell, gun, cost, rounds, palm_cycle, mode: shot.set_result(gun)
    # Aiming duration is covered by the live suite; here only its payload matters.
    with patch.object(combat.pace, "paced", return_value=0):
        fighter.use_fire(dict(obj="7", target="0%08x" % (_row + 4)))
        return await asyncio.wait_for(shot, 1)


def _damage_target(body, stamina=1000):
    body.stats = copy.copy(body.stats)
    body.stats.hp_max = body.stats.sp_max = 1000
    body.stats.armor = 11             # below 1 HP per pellet against a level-20 attacker
    body.stats.crit_evade = 0
    body.hp, body.sp = 1000, stamina


def _damage_frames(gun, distance=4, stamina=1000, crit=False, live=None):
    rc, ground, bodies = _scene(mark=(distance, DOG))
    body = bodies["mark"]
    _damage_target(body, stamina)
    gun = gun._replace(crit=1000 if crit else 0)
    # Every pellet hits and rolls the bottom of its eligible damage range.
    with patch.object(combat.RNG, "randint", side_effect=lambda lo, hi: lo):
        _fire(rc, body, [0.0] * gun.num_shots, gun=gun, live=live)
    hits = [p for n, p in ground.sent if n == "faHit"]
    bars = [p for n, p in ground.sent if n == "usrUp"]
    return ([(p["dmg"], p["sdmg"], p["crit"]) for p in hits],
            (body.hp, body.sp), (bars[-1]["hcur"], bars[-1]["scur"]) if bars else None,
            len([n for n, p in ground.sent if n == "faShot"]))


_izh = asyncio.run(_aimed_weapon(25876))
check("IZH-27 on its optimal range: six ordinary H=15/S=15 pellets preserve both components",
      _damage_frames(_izh), ([(15, 15, 0)] * 6, (910, 910), (910, 910), 12))
check("IZH-27 critical pellets retain both components: 90 HP and 90 SP",
      _damage_frames(_izh, crit=True), ([(15, 15, 1)] * 6, (910, 910), (910, 910), 12))
check("IZH-27 outside optimal range uses both full ranges, starting at H=4/S=4",
      _damage_frames(_izh, distance=2), ([(4, 4, 0)] * 6, (976, 976), (976, 976), 12))
check("stamina runs out mid-charge: later pellets spill to HP and bars match faHit",
      _damage_frames(_izh, stamina=40),
      ([(15, 15, 0), (15, 15, 0), (20, 10, 0)] + [(30, 0, 0)] * 3, (860, 0), (860, 0), 12))
check("critical pellets exhaust stamina mid-charge without increasing health damage",
      _damage_frames(_izh, stamina=20, crit=True),
      ([(15, 15, 1), (15, 5, 1)] + [(15, 0, 1)] * 4, (910, 0), (910, 0), 12))
check("an empty charge still closes all pairs and deals neither component",
      _damage_frames(_izh, live=0), ([], (1000, 1000), None, 12))
_walther = asyncio.run(_aimed_weapon(25636, mode=1))
check("an unabsorbed Walther burst retains its health component",
      _damage_frames(_walther), ([(29, 0, 0)] * 2, (942, 1000), (942, 1000), 4))
_deagle = asyncio.run(_aimed_weapon(25657))
for stamina, lost in ((1000, 54), (20, 20), (0, 0)):
    check("Desert Eagle G critical hit with %d SP: frames and bars agree" % stamina,
          _damage_frames(_deagle, stamina=stamina, crit=True),
          ([(54, lost, 1)], (946, stamina - lost), (946, stamina - lost), 2))
_ksg = asyncio.run(_aimed_weapon(5842))
check("six KSG pellets retain both damage components",
      _damage_frames(_ksg, crit=True), ([(39, 39, 1)] * 6, (766, 766), (766, 766), 12))

_rc, _gr, _d = _scene(mark=(2, DOG), behind=(4, DOG))
for _body in _d.values():
    _damage_target(_body)
# This controlled splitter fixture retains native geometry: mutating its
# raw damage/optimal band must not keep an unrelated prepared distance curve.
# Real ordinary distance curves have their own directed resolver regressions.
_through = _izh._replace(num_shots=1, dmin=15, dmax=15, sdmin=9, sdmax=9,
                          opt_lo=0, opt_hi=0, through=True, crit=0,
                          accuracy_curve=None, accuracy_floor=None, hit_cap=.95)
(_h, _s, _hits, _k), _oth = _fire(_rc, _d["mark"], [0.0], gun=_through)
check("penetration halves H and S before the second body's armour, rounding down",
      ((_h, _s), [(h, s) for _b, h, s, _dead, _pool in _oth]), ((15, 9), [(7, 4)]))
check("a zero health critical hit deals zero to both pools",
      _damage_frames(_izh._replace(dmin=0, dmax=0, sdmin=15, sdmax=15), crit=True),
      ([(0, 0, 1)] * 6, (1000, 1000), (1000, 1000), 12))

# A real rifle's aim payload must select the rifle armour policy all the way
# through faHit, damage application and the health/stamina bars.
_rifle = asyncio.run(_aimed_weapon(25756))
check("the actual rifle payload keeps its rifle specialisation",
      _rifle.spec, combat.SPEC_OF_WEAPON[items.RIFLE])
# Isolate armour/SP arithmetic from the separately tested distance tail.
_rifle = _rifle._replace(num_shots=1, dmin=100, dmax=100, sdmin=10, sdmax=10,
                         opt_lo=0, opt_hi=0, piercing=1, through=False,
                         accuracy_curve=None, accuracy_floor=None)
with patch.object(battle_balance, 'reference_armour', return_value=148), \
        patch.object(mobs.Mob, 'armor', return_value=148):
    for _sp, _health, _stamina in ((1000, 50, 60), (20, 90, 20), (0, 110, 0)):
        check("rifle bypass and SP overflow reach both packet and bars at %d SP" % _sp,
              _damage_frames(_rifle, stamina=_sp),
              ([(_health, _stamina, 0)], (1000 - _health, _sp - _stamina),
               (1000 - _health, _sp - _stamina), 2))
    check("rifle AP rounds improve HP penetration without creating damage",
          _damage_frames(_rifle._replace(piercing=2)),
          ([(67, 43, 0)], (933, 957), (933, 957), 2))
    check("a forced critical roll outside the optimal band stays a normal hit",
          _damage_frames(_rifle, stamina=20, crit=True),
          ([(90, 20, 0)], (910, 0), (910, 0), 2))
    check("a rifle crit ignores armour without double-counting its SP component",
          _damage_frames(_rifle._replace(opt_lo=4, opt_hi=4), distance=4, stamina=20, crit=True),
          ([(100, 20, 1)], (900, 0), (900, 0), 2))
_rc, _gr, _d = _scene(mark=(3, DOG), behind=(5, DOG))
for _body in _d.values():
    _damage_target(_body)
(_h, _s, _hits, _k), _oth = _fire(_rc, _d["mark"], [0.2],
                                gun=_through._replace(through=False))
check("a capped scatter miss cannot hit a collinear body through its wider hex",
      ((_h, _s, _hits), [(h, s) for _b, h, s, _dead, _pool in _oth]),
      ((0, 0, 0), []))


check("target BigUINT: one type digit then eight of id", combat.parse_target("10000002a"), (1, 42))
check("a hex target has type 0", combat.parse_target("000000f3c"), (0, 3900))
W = 64
even = 4 * W + 5
check("facing east is 8", mobs.direction(even, even + 1, W), 8)
check("facing west is 4", mobs.direction(even, even - 1, W), 4)
check("down-right is 1", mobs.direction(even, even + W, W), 1)
check("straight down faces south", mobs.direction(even, even + 2 * W, W), 2)
check("straight up faces north", mobs.direction(even, even - 2 * W, W), 6)
check("a coincident aim keeps the facing", mobs.direction(even, even, W), 0)
check("neighbours are exactly one hex apart",
      sorted(round(mobs.hex_distance(even, n, W), 6)
             for n in progression.hex_neighbours(even, W, 128)), [1.0] * 6)
loc100 = world.location(100)
rock = next(o for o in sorted(loc100.obstacles)
            if 2 <= o % W <= W - 3
            and all(o + d not in loc100.obstacles for d in (-2, -1, 1, 2)))
check("a rock on the straight line is what faWall reports",
      mobs.line_of_fire(loc100, rock - 2, rock + 2), rock)
check("nothing between neighbours", mobs.line_of_fire(loc100, even, even + 1), None)
dog_stats = mobs.stats(82)
check("a level-1 dog has the curve's HP times the animal share",
      (dog_stats.level, dog_stats.hp_max, dog_stats.ranged, dog_stats.can_attack),
      (1, 84, False, True))
check("a box is an object: shot at, never shooting", mobs.stats(409).can_attack, False)


# A blade against a creature of one's own level (mobs.MELEE_DODGE_CUT): a
# fighter trained level by level (Ближний бой L, the spec L // 4) lands
# about seven blows in ten at every level; the curve's dodge alone left him
# at 39-44%.
class _Trained(object):
    def __init__(self, level):
        self.level = level

    def skill_level(self, i):
        return self.level

    def spec_level(self, i):
        return self.level // 4


def _parity(level):
    mob = mobs.Mob.__new__(mobs.Mob)
    mob.stats = type("S", (), {"dodge": float(mobs.LEVELS[str(level)]["dodge"])})()
    return combat.melee_hit_chance(_Trained(level), combat.SPEC_BLADE) - mob.dodge_melee()


check("a knife against a creature of one's own level lands 65-75% of blows at every level",
      [lv for lv in (1, 4, 8, 12, 16, 20) if not 65 <= _parity(lv) <= 75], [])
check("an armed bandit carries a pistol of his own",
      mobs.stats(17).weapon_type_id, 25586)


# --- a target is let go of only when it is gone ---------------------------------
# The owner's rule (2026-09-25): the aggro does not drop by itself while the
# player is in the location. There used to be two ways it did: a leash of 24
# hexes from home, and fifteen seconds of not getting at the target. Neither
# is left: only the target leaving the room or dying frees the creature
# (test_aggro_hold has the rest, on a real room and on a socket).
class _Release(object):
    """Just enough of a RoomCombat for Mob.think to talk to."""
    def __init__(self, loc):
        self.room = type("R", (), {"loc": loc})()
        self.released = 0

    def mob_release(self, mob):
        self.released += 1
        mob.target = None
    mob_reset = mob_release           # its name before the rule

    def nearest_fighter(self, cell, aggro, mob=None):
        return None

    def mob_walk(self, mob, goal, t):
        pass


class _Target(object):
    here = True

    def present(self, rc):
        return self.here
    cell = 0


def _let_go(far=0, idle=0.0, here=True):
    """How often a mob chasing a player across loc100 lets go of him on one
    tick: `far` rows from its home, `idle` seconds since it was
    provoked, with nothing it could do about him in between."""
    rc = _Release(loc100)
    m = mobs.Mob(1, 82, 10)
    m.cell = 10 + far * loc100.width
    m.target = _Target()
    m.target.here = here
    m.target.cell = m.cell + 40 * loc100.width   # far away and never approached
    t = 1000.0
    m.pressed = t - idle              # the old clock, for the code before the rule
    m.busy_until = 0.0
    m.next_attack = 0.0
    m.think(rc, t)
    return rc.released


check("a mob thirty rows from home, past the old leash of 24 hexes, keeps its target",
      _let_go(far=30), 0)
check("so does one that has not got at it for a minute", _let_go(idle=60.0), 0)
check("it lets go when the target is gone", _let_go(here=False), 1)

# The kill counter, on a scratch character in a scratch database.
_scratch = accounts.Store(os.path.join(tempfile.mkdtemp(), "scratch.db"))
_acc, _ = _scratch.register("scratch", "secret")
_cid, _ = _scratch.create_character(_acc, "scratch", 0, "1")
_q5 = quests.get(5)
_scratch_q = _scratch.take_quest(_cid, 5, _q5.fresh_progress(), 0)
check("a kill of the wrong type moves nothing", quests.kill_progress(_scratch, _cid, 999), [])
check("a dog counts", quests.kill_progress(_scratch, _cid, 82),
      [("q_di_kill_mobs", dict(q_id=_scratch_q, q_type=5, complete=0, kill_num=[1]))])
quests.kill_progress(_scratch, _cid, 82)
check("the third completes the quest", quests.kill_progress(_scratch, _cid, 82),
      [("q_di_kill_mobs", dict(q_id=_scratch_q, q_type=5, complete=1, kill_num=[3]))])
# The server's first quest: 1 in its own file, the next id when LAVA_DB_URL
# puts the scratch character in the same database.
FIRST_Q = _scratch_q + 1 if storage.using_postgres() else 1
check("a fourth is not counted", quests.kill_progress(_scratch, _cid, 82), [])


# --- ordinary medicine: room war/personal timer; battle medicine: AP -----------
# Room war blocks ordinary medicine even before a hit. Battle medicine stays usable.
class _Medic(combat.Fighter):
    rc = None           # the room's combat, set by hand: only its ws is read


class _MedicSession(object):
    def __init__(self, store, cid):
        self.char_id, self.pos, self.room, self.loc = cid, 0, None, None
        self.sent = []
        self.char = progression.Character.load(store, cid)
        self.inv = inventory.Inventory(self, store)

    def send(self, *cmd, **params):
        self.sent.append((cmd[0], params))

    def character(self):
        return self.char

    def send_player_info(self):
        self.send("userInfo_Player", afro=self.char.afro)

    def answer(self, text):
        self.send("userMsg", entry=text)


def _at_war(ws):
    return type("RC", (), {"room": type("R", (), {"ws": ws})()})()


pacific = sorted(t for t, (r, n) in items.catalogue().items()
                 if r == items.HEAL and items.no_combat(t))
check("every seasonal dose is peace-only", set(pacific) & set(new_year.DOSES),
      set(range(60100, 60121)) | set(range(60124, 60129)) | set(range(60130, 60134))
      | {new_year.FROZEN_TIME})
pacific = [t for t in pacific if t not in new_year.DOSES]
check("ordinary peace-only medicines: the 24 of the Med_Pacific_ series and nothing else",
      (len(pacific), all(items.catalogue()[t][1].startswith("Med_Pacific_") for t in pacific),
       items.no_combat(7100), items.no_combat(6055)), (24, True, False, False))


async def _heals():
    ms = _MedicSession(_scratch, _cid)
    ms.char.hp = ms.char.sp = 1
    medic = _Medic(ms)
    peace_only = inventory.oid_of(_scratch.create_item(
        _cid, 6904, items.HEAL, slot=inventory.BAG, use_count=1))
    for_war = inventory.oid_of(_scratch.create_item(
        _cid, 7100, items.HEAL, slot=inventory.BAG, use_count=1))
    medic.rc, medic.ap = _at_war(True), 100
    medic.last_hit = combat.now()
    medic.use_heal({"obj": peace_only}, inventory.USE_IDLE)
    check("room war refuses ordinary healing without spending",
          ([p["res"] for n,p in ms.sent if n == "cmdAck"], medic.healing, medic.ap),
          ([inventory.RES_NOT_READY], None, 100))
    medic.last_hit, ms.sent = -1e9, []
    medic.use_heal({"obj": peace_only}, inventory.USE_IDLE)
    check("a room at war without the personal timer refuses ordinary medicine",
          ([p["res"] for n,p in ms.sent if n == "cmdAck"],
           [str(p["heal_obj"]) for n,p in ms.sent if n == "actionStart"],
           medic.healing is not None), ([inventory.RES_NOT_READY], [], False))
    medic.cancel_timers()
    ms.sent, medic.ap, medic.last_hit = [], 100, combat.now()
    medic.use_heal({"obj": for_war}, inventory.USE_IDLE)
    check("battle medicine starts during the personal hit timer",
          ([p["res"] for n,p in ms.sent if n == "cmdAck"], medic.healing is not None),
          ([inventory.RES_OK], True))
    medic.cancel_timers()
    ms.sent, medic.ap = [], 2
    medic.use_heal({"obj": for_war}, inventory.USE_IDLE)
    check("a battle medicine without the AP: res=11, then the pool as it stands",
          ms.sent, [("cmdAck", {"res": inventory.RES_NO_AP}), ("c_ap", {"ap": 2})])
    ms.sent, medic.rc, medic.last_hit = [], _at_war(False), -1e9
    medic.use_heal({"obj": peace_only}, inventory.USE_IDLE)
    check("the peace-only one out of a fight: accepted",
          ([p["res"] for n,p in ms.sent if n == "cmdAck"], medic.healing is not None), ([0], True))
    medic.cancel_timers()
    # A historical stack can hold twenty uses although restored P medicine
    # 6071 now holds five. Its confirmed gold-priced sale must cap the payout
    # at a full current item instead of multiplying it by four.
    import gold_trade
    old = _scratch.create_item(_cid, 6071, items.HEAL, slot=inventory.BAG, use_count=20)
    si = items.params_of(6071)
    ms.loc, ms.room = loc100, SimpleNamespace(
        loc=loc100, npc=lambda n: (0, 1200, world.TRADER))
    ms.inv.trade = inventory.TradeSession(0, 1200, loc100.id)
    request = {"obj": inventory.oid_of(old)}
    ms.sent = []
    ms.inv.quote_gold_sale(request)
    quote = next(p for n, p in ms.sent if n == "cmdAck")
    expected = max(1, int(math.floor(
        gold_trade.sale_unit(6071, si) * gold_trade.sale_quality(old, si))))
    check("a historical medicine quotes no more than a full current one",
          (quote["res"], quote["price"]), (0, expected))
    ms.sent, before = [], ms.char.afro
    ms.inv.sell(dict(request, confirmation="ПРОДАТЬ", sale_token=quote["token"]))
    check("a medicine with more uses than its type sells at the whole price, never above",
          (ms.char.afro - before, [p["res"] for n, p in ms.sent if n == "cmdAck"]),
          (expected, [0]))


asyncio.run(_heals())
_scratch.close()


# --- which level a mob's experience is measured against -------------------------
# By the skill that is being trained, not by the character's best one. A
# character who has shot his way to Стрельба 6 and picks up a knife is a
# beginner with the blade: the level-1 dog is five levels beneath his gun and
# one above his knife, and it has to pay the knife as a mob one level up pays
# a beginner. Measured against the best skill it paid nothing at all -- every
# creature a melee novice can actually hit sits four and more levels under his
# gun -- and the knife never trained.
class _XpSession(object):
    def __init__(self, ch):
        self.char, self.pushed = ch, []
        self.loc = _open

    def character(self):
        return self.char

    def push_stats(self, **groups):
        self.pushed.append(groups)

    def push_vitals(self):
        pass


# These pinned base-price checks are a weekday fixture. The real calendar
# (including Saturday's +50%) is tested independently in test_weekend_experience.
_base_calendar = patch.object(progression, 'combat_calendar_multiplier', return_value=1)
_base_calendar.start()
_shooter = progression.Character()
_shooter.skill[progression.SHOOTING] = [6, 0, progression.skill_xp_max(6)]
_shooter.recalc()
_blade = combat.Fighter(_XpSession(_shooter))
_dog = mobs.Mob(1, 82, 10)
# Damage is recorded during combat; only death awards the kill's price.
_whole = dog_stats.hp_max + dog_stats.sp_max
_blade.award_xp(progression.MELEE, combat.SPEC_BLADE, _whole, _dog)
check("a knife hit records damage without awarding experience before death",
      (_shooter.skill[progression.MELEE][:2], _blade.sess.pushed), ([0, 0], []))
_grc = combat.RoomCombat.__new__(combat.RoomCombat)
_grc.room = type("R", (), {})()
_grc.room.players = {_blade.sess: None}
_dog.alive, _dog.hp = False, 0
_grc.settle_xp(_dog)
check("a knife at Ближний бой 0: the approved +1 ratio times the dog factor 0.7",
      _shooter.skill[progression.MELEE][:2], [0, 12])
_grey_dog = mobs.Mob(2, 82, 10)
_blade.award_xp(progression.SHOOTING, 2, _whole, _grey_dog)
_grey_dog.alive, _grey_dog.hp = False, 0
_grc.settle_xp(_grey_dog)
check("the same dog is worth nothing to Стрельба 6",
      _shooter.skill[progression.SHOOTING][:2], [6, 0])

# A solo gun kill pays the same price as a blade, even when the bullets
# leave the dog's stamina intact. There is no partial XP before death.
_gunner = progression.Character()
_gun = combat.Fighter(_XpSession(_gunner))
_gdog = mobs.Mob(3, 82, 10)
_gun.award_xp(progression.SHOOTING, 2, dog_stats.hp_max, _gdog)
_by_blows = _gunner.skill[progression.SHOOTING][1]
_grc.room.players = {_gun.sess: None}
_gdog.alive, _gdog.hp = False, 0
_grc.settle_xp(_gdog)
check("a gun's shots pay nothing until death, then the solo price: 12 plus carry, as for a knife",
      (_by_blows, _gunner.skill[progression.SHOOTING][:2]), (0, [0, 12]))
check("and the ledger is closed with the kill", _gdog.xp_ledger, {})
# The one death payment produces one update. Holding a killing burst's stats
# still postpones that update until the rest of the burst is complete.
check("  ..the death payment went out as one rp_info", len(_gun.sess.pushed), 1)
_one = progression.Character()
_onegun = combat.Fighter(_XpSession(_one))
_odog = mobs.Mob(4, 82, 10)
_onegun.hold_stats()
_onegun.award_xp(progression.SHOOTING, 2, dog_stats.hp_max, _odog)
_grc.room.players = {_onegun.sess: None}
_odog.alive, _odog.hp = False, 0
_grc.settle_xp(_odog)
check("  ..held through the kill: nothing yet", _onegun.sess.pushed, [])
_onegun.release_stats()
check("  ..released: one rp_info for the shooting skill, the whole 12 in it",
      (_onegun.sess.pushed, _one.skill[progression.SHOOTING][:2]),
      ([{"skills": {progression.SHOOTING}, "specs": set(), "attribs": set()}], [0, 12]))
check("  ..and a release with nothing held pushes nothing", (_onegun.release_stats(), _onegun.sess.pushed[1:]), (None, []))
_base_calendar.stop()


# --- what keeps a room at war -----------------------------------------------------
# The client greys its exit button for as long as the room is at war
# (LocationInterface.battleMode), whatever the server would answer to chWorld.
# So the war state is the rule itself: a creature after somebody here, a duel
# with a living opponent still here, or a shot or swing still in the air -- and not
# the mere memory of having fired.
class _Seat(object):
    def __init__(self):
        self.combat = combat.Fighter(self)


_room = type("R", (), {})()
_room.players = {_Seat(): None, _Seat(): None}
_rc = combat.RoomCombat.__new__(combat.RoomCombat)
_rc.room = _room
_rc.mobs = {1: mobs.Mob(1, 82, 10)}
_first, _second = [s.combat for s in _room.players]
_T = 1000.0
check("nobody hunted, aiming or duelling: peace", _rc.hostilities(_T), False)
_rc.mobs[1].target = _second
check("a creature after one player holds the whole room", _rc.hostilities(_T), True)
_rc.mobs[1].target = None
_first.aim = object()
_first.hostile_action = True
check("so does a burst still being aimed", _rc.hostilities(_T), True)
_first.aim = None
_first.engage_player(_second, _T - combat.LEAVE_COMBAT_TIMEOUT + 1)
check("and a duel inside leave_combat_timeout", _rc.hostilities(_T), True)
check("a pause does not unlock the map button", _rc.hostilities(_T + 3600), True)

_third_seat = _Seat()
_room.players[_third_seat] = None
_third = _third_seat.combat
_first.engage_player(_second, _T)
_second.dead = True
check("a dead opponent cannot keep the winner at war, even with a spectator present",
      _rc.hostilities(_T), False)
_second.dead = False
_first.engage_player(_second, _T)
_first.engage_player(_third, _T)
_second.dead = True
_second.end_duels()
check("one death leaves the duel with a different living opponent running",
      _rc.hostilities(_T), True)
_third.dead = True
_third.end_duels()
check("the final opponent's death ends the PvP tail immediately",
      _rc.hostilities(_T), False)
_rc.mobs[1].target = _first
check("a creature still attacking the winner keeps the battle running",
      _rc.hostilities(_T), True)
_rc.mobs[1].target = None
_second.dead = False
_third.dead = False
_first.engage_player(_second, _T - combat.LEAVE_COMBAT_TIMEOUT - 1)
_first.engage_player(_third, _T)
_third.end_duels()
check("ending one duel leaves the older living opponent in combat",
      _rc.hostilities(_T), True)
_first.engage_player(_second, _T)
del _room.players[_second.sess]
check("an opponent who left this room cannot hold it at war",
      _rc.hostilities(_T), False)

# --- what a burst takes off the gun ----------------------------------------------
check("half a point a round by default: a Walther's 500 last a thousand rounds",
      combat.WEAR_PER_ROUND, 0.5)
_r = random.Random(3)
check("a whole rate takes whole points and rolls nothing",
      [combat.round_wear(n, 1, _r) for n in (0, 1, 2, 5)], [0, 1, 2, 5])
check("  ..and two rounds at half a point are one point exactly",
      {combat.round_wear(2, 0.5, _r) for _ in range(50)}, {1})
_one = [combat.round_wear(1, 0.5, _r) for _ in range(4000)]
check("a single round at half a point is 0 or 1, a point every other round on average",
      (set(_one), 1800 < sum(_one) < 2200), ({0, 1}, True))
check("  ..so a thousand rounds take about the P99's 500",
      400 < sum(combat.round_wear(1, 0.5, _r) for _ in range(1000)) < 600, True)

# --- the server -----------------------------------------------------------------
# AP regeneration is raised so the bar never throttles the fight, the respawn
# is shortened, and the dice are seeded. The exit timer is left at the game's
# own fifteen seconds: a chWorld inside it has to be refused, while killing
# the last aggressive creature must end the war immediately. The wait a
# free resurrection costs goes to zero: that it is charged at all is
# test_death's business, and here it would only add fifteen seconds.
# The start cell is a server default and has moved since; these
# assertions name the market by number, so the suite says which
# world it wants.
# /goto, /give and /money are off on a served server and belong to
# the admin panel; this suite uses them to set a scene, so it asks
# for them by name.
env = dict(os.environ, LAVA_PORT=str(PORT), LAVA_HOST="127.0.0.1", LAVA_DB=DB, LAVA_CHEATS="1", LAVA_GX="5970", LAVA_GY="1730",
           # Scene changes edit HP, skills and equipment while logged out.
           # The persistent body lifecycle is tested in test_combat_linger.
           LAVA_COMBAT_LINGER="0",
           LAVA_AP_REGEN="25", LAVA_RESPAWN="4",
           LAVA_SEED="7", LAVA_START_AFRO="20000",
           # A point a round, so that one shot is one point the check can see.
           LAVA_WEAR_PER_ROUND="1")
env.pop("LAVA_LEAVE_COMBAT", None)
# Keep both ends of this socket test on the same calendar instant even
# across MSK midnight. Real damage-time transitions have their own suite.
stamp = time.time()
calendar_bonus = progression.combat_calendar_multiplier(stamp)
launch = f"""import functools, progression, runpy
progression.combat_calendar_multiplier = functools.partial(
    progression.combat_calendar_multiplier, at={stamp!r})
runpy.run_path('server.py', run_name='__main__')
"""
srv = subprocess.Popen([sys.executable, "-c", launch], cwd=HERE, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
_log = []
_drain = threading.Thread(target=lambda: _log.extend(srv.stdout), daemon=True)
_drain.start()


def connect(timeout=None):
    return testkit.connect(PORT, srv, _log, timeout)


@testkit.scene_client
class Client:
    def __init__(self, sock):
        self.s = sock
        self.buf = b""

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
        return [decode(f.decode(ENC)) for f in parts if f]

    def frames(self, wait=0.5):
        """Everything within an exact window, decoded to (name, params)."""
        deadline = time.time() + wait
        while time.time() < deadline:
            if not self._recv(deadline - time.time()):
                break
        return self._drain()

    def until(self, pred, wait=3.0):
        """Everything up to and including the first frame pred accepts, or
        everything that came before the window closed."""
        out = []
        deadline = time.time() + wait
        while time.time() < deadline:
            self._recv(deadline - time.time())
            new = self._drain()
            out += new
            if any(pred(f) for f in new):
                break
        return out

    def names(self, wait=0.5):
        return [n for n, _ in self.frames(wait)]


def named(frames, name):
    return [p for n, p in frames if n == name]


def only(frames, *names):
    """The frames of these names, in order: what a check is about, with the
    room's own traffic (a respawn, a war-state edge) left out."""
    return [(n, p) for n, p in frames if n in names]


def oids(p):
    return [str(x) for x in p["o_list"]]


def entity(target_id):
    """ss_use target for an entity: type digit 1 and the id in eight hex."""
    return "x1%08x" % target_id


def hexcell(cell):
    return "x0%08x" % cell


# The gun this suite shoots with is bought from the stall, not taken from
# the starting kit. The kit's Самострел eats "9мм даренные" and nothing else,
# and this stall does not sell them -- coupling the two only ever worked by
# accident, while the kit happened to carry an ordinary 9mm gun.
# The scenario shoots a dog from outside its aggro of five and inside the
# gun's own reach, so the gun has to reach further than six and a half cells.
# Of everything the stall sells, only the last two do; this is the cheaper.
PISTOL = 25646                       # СПС, eleven cells, a clip of eighteen
ROUNDS = 6103                        # СП-10 КС, which is what it takes
PISTOL_SI = items.params_of(PISTOL)
CLIP = PISTOL_SI["clip_size"]
COST = PISTOL_SI["fire_costs"][0]
# What holding it asks (inventory.item_level): the character's level below.
# This lower-level dog exercises reduced XP and random-loot rewards.
LEVEL = max(1, inventory.item_level(PISTOL) - inventory.GEAR_LEVEL_ALLOWANCE)
# The blade: the first rung of the knives the stalls sell (knife_lvl1_A).
KNIFE = 6229
check("the knife is a cold arm", items.root_of(KNIFE), items.COLD_ARM)


def login(c, first=False):
    c.send("hello;minor=2;major=0;")
    c.send("login;hash=@%s@;" % CRED)
    got = c.frames()
    if first:
        check("the default exit countdown sent to the client is fifteen seconds",
              [p["leave_combat_timeout"] for p in named(got, "constants")], [15])
        c.send("newPers;res=1;sex=0;name=@gunner@;")
        c.frames()
        c.send("actPlayer;")
    else:
        c.send("selPers;num=0;")
    got = c.until(lambda f: f[0] == "lcall")
    return named(got, "lcall")[0]


def enter(c):
    c.send("lenter;accept=1;")
    got = c.frames(wait=2)
    return got, named(got, "lenter")[0]["pos"]


class FireTracker:
    """combat.md 10: hits only inside a faShot pair, pairs never nested, as
    many pairs per shooter as its faAim announced, usrUp never inside."""

    def __init__(self, target=None, hp=0):
        self.target = target
        self.hp = hp
        self.shot_damage = self.punch_damage = 0
        self.expected = {}
        self.seen = {}
        self.open = None
        self.errors = []

    def feed(self, frames):
        for name, p in frames:
            sid = p.get("id", 0)
            # XP counts actual HP (no overkill) plus stamina. A bare
            # fist contributes to melee even in the pistol scene.
            if name in ("faHit", "caHit") and p["target"] == self.target and sid == 0:
                hp = min(self.hp, p["dmg"])
                self.hp -= hp
                if name == "faHit":
                    self.shot_damage += hp + p["sdmg"]
                else:
                    self.punch_damage += hp + p["sdmg"]
            if name == "faAim":
                if sid in self.expected and self.seen[sid] != self.expected[sid]:
                    self.errors.append("shooter %s: %d pairs for num_shots %d"
                                       % (sid, self.seen[sid], self.expected[sid]))
                self.expected[sid] = p.get("num_shots", 1)
                self.seen[sid] = 0
            elif name == "faShot":
                if p["status"] == 1:
                    if self.open is not None:
                        self.errors.append("pair opened inside a pair")
                    self.open = sid
                else:
                    if self.open != sid:
                        self.errors.append("pair closed by %s while %s open" % (sid, self.open))
                    self.open = None
                    self.seen[sid] = self.seen.get(sid, 0) + 1
            elif name in ("faHit", "faMiss", "faWall"):
                if self.open is None:
                    self.errors.append("%s outside a pair" % name)
            elif name == "usrUp" and self.open is not None:
                self.errors.append("usrUp inside a pair")

    def finish(self):
        for sid, n in self.expected.items():
            if self.seen.get(sid) != n:
                self.errors.append("shooter %s ended with %s pairs for %d"
                                   % (sid, self.seen.get(sid), n))
        return self.errors


def last_cell(frames, mob_id, default):
    """Where a mob's walks left it: the end of its last userMove path."""
    for n, p in reversed(frames):
        if n == "userMove" and p.get("id") == mob_id:
            return p["path"][-1]
    return default


def walk(c, loc, start, goal, avoid=()):
    """A real path (adjacent, off the obstacles) to the nearest goal cell,
    sent as the client would; returns the cell reached."""
    path = mobs.find_path(loc, start, goal, set(avoid))
    if path is None:
        raise RuntimeError("no path from %d" % start)
    if len(path) == 1:
        return start, []
    c.send("moveTo;path=|%s|;" % "|".join(str(x) for x in path))
    got = c.until(lambda f: f[0] == "userMove" and f[1].get("id") == 0)
    check("walk accepted", [n for n, _ in got if n in ("cmdAck", "breakMv")][:1], ["cmdAck"])
    return path[-1], got


try:
    c = Client(connect())
    lcall = login(c, first=True)
    check("a peaceful location is called with ws=0", lcall["ws"], 0)
    arrival, pos = enter(c)
    npc = {p["name"]: p["id"] for n, p in arrival if n.startswith("userInfo")}
    TECHNOGEEK = npc[652]
    c.send("getInfo;lvl=0;id=0;type=0;")
    got = c.frames()
    check("own bars on entry", [n for n, _ in got], ["userInfo_Player", "usrUp"])
    check("full at birth", (got[1][1]["hcur"], got[1][1]["hmax"]), (120, 120))

    # --- the level the pistol asks -----------------------------------------------
    # СПС asks Стрельба 5 of whoever holds it (inventory.py, "the level") and
    # a newborn is level 0. The shooter must meet the declared skill and
    # pistol specialisation too; INDUSTRY alone no longer permits the gun.
    # The pistol is three levels above the shooter, so it wears faster.
    # A lower-level dog's XP settles only at death, checked below.
    c.send("logout;")
    c.frames(0.3)
    c.s.close()
    store = accounts.Store(DB)
    char_id = store.db.execute("SELECT id FROM characters WHERE name = 'gunner'").fetchone()["id"]
    ch = progression.Character.load(store, char_id)
    ch.skill[progression.INDUSTRY] = [LEVEL, 0, progression.skill_xp_max(LEVEL)]
    ch.skill[progression.SHOOTING] = [LEVEL, 0, progression.skill_xp_max(LEVEL)]
    ch.spec[2][0] = 1  # SPS requires pistol specialisation 1.
    ch.recalc()
    ch.save(store)
    # A home registered before registration was restricted stays valid.
    # This fight checks resurrection there; test_home checks new registration.
    store.set_home(char_id, 102, 5970, 1730)
    store.close()
    c = Client(connect())
    login(c)
    arrival, pos = enter(c)
    npc = {p["name"]: p["id"] for n, p in arrival if n.startswith("userInfo")}
    TECHNOGEEK = npc[652]

    # --- the kit: rounds from the stall, the pistol worn and loaded ------------
    # The stall's own head, which is not the kit's pistol: it sells the models
    # the wiki named, starting at the cheapest of Вади-Хальфа's band (4-8,
    # shop_bands.py) where it stands, the black market 102 of the cell.
    head = items.stock_for(1200, 102)[0]
    stall = [p for p in named(arrival, "userInfo_Trader") if p["type_list"][:1] == [head]][0]
    testkit.contact_npc(c, stall["id"])
    c.send("ss_create;s_type=1;target=%d;" % stall["id"])
    c.frames()
    # The gun first, then its rounds, both from the stall.
    c.send("ss_upd;param=1;obj=x%x;s_status=1;" % stall["type_list"].index(PISTOL))
    got = c.frames()
    check("a pistol bought", [n for n, _ in got],
          ["cmdAck", "ss_obj_status", "ss_di_firearm", "userInfo_Player"])
    ammo_idx = stall["type_list"].index(ROUNDS)
    c.send("ss_upd;param=200;obj=x%x;s_status=1;" % ammo_idx)
    got = c.frames()
    check("200 rounds bought", [n for n, _ in got],
          ["cmdAck", "ss_obj_status", "ss_di_heap", "userInfo_Player"])
    rounds = str(got[1][1]["obj"])
    c.send("ss_upd;obj=x0;s_status=0;")
    c.frames(0.2)
    c.send("ss_get;target=0;slot=11;")
    lst = oids(c.frames()[0][1])
    # The kit's own pistol is in the hand already, so the bought one goes to
    # the other hand first and is swapped in.
    pistol = [o for o in lst[8:] if inventory.parse_oid(o)[1] == PISTOL][0]
    c.send("ss_move;obj=x%s;to=513;from=2048;" % pistol)
    c.frames()
    kit_gun = lst[6]
    if kit_gun != "0":
        c.send("ss_move;obj=x%s;to=2048;from=512;" % kit_gun)
        c.frames()
    c.send("ss_move;obj=x%s;to=512;from=513;" % pistol)
    c.frames()
    c.send("ss_use;target=x%s;obj=x%s;type=1;" % (rounds, pistol))
    got = c.frames()
    check("loading acknowledged", got[0], ("cmdAck", {"res": 0}))
    got = c.until(lambda f: f[0] == "ss_di_firearm")
    check("a full magazine", named(got, "ss_di_firearm")[0]["ammo_count"], CLIP)
    ammo = CLIP
    # A gun that has not been fired is as new as it will ever be, and the
    # client draws the bar from these two numbers.
    fresh = named(got, "ss_di_firearm")[0]
    check("and a whole gun to go with it", fresh["break"], fresh["max_break_cur"])
    brk = int(fresh["break"])

    # --- the errand, and a home to come back to ----------------------------------
    testkit.contact_npc(c, TECHNOGEEK)
    c.send("q_st;mob=%d;q_idx=%d;" % (TECHNOGEEK, quests.given_by(652).index(5)))
    got = c.frames()
    check("the dog quest is taken", [f for f in got if f[0] != "c_ap"],
          [("cmdAck", {"res": 0}),
           ("q_di_kill_mobs", dict(q_id=FIRST_Q, q_type=5, complete=0, kill_num=[0]))])
    # The old home survives, but the technogeek cannot register a new one.
    c.send("on_conv;mob=%d;op=0;" % TECHNOGEEK)
    check("the technogeek refuses home registration", c.frames(), [("cmdAck", {"res": 2})])

    # --- no fighting on the market: one refusal, nothing else --------------------
    c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, hexcell(pos + 1)))
    got = c.frames()
    check("a shot in a peaceful location is refused with one ack",
          ([n for n, _ in got], got[0][1]["res"] != 0), (["cmdAck"], True))
    c.send("ss_use;type=16;obj=x0;target=%s;" % hexcell(pos + 1))
    got = c.frames()
    check("so is a punch", ([n for n, _ in got], got[0][1]["res"] != 0), (["cmdAck"], True))

    # --- effects: the window of five must be answered ------------------------------
    c.send("e_get_si;type=3;")
    got = c.frames()
    check("e_si comes back for the type asked", (got[0][0], got[0][1]["type"]), ("e_si", 3))
    check("with a preloaded string id for its name",
          got[0][1]["name"] == quests.EMPTY_STRING_ID, True)
    check("and the immob/stun flags", (got[0][1]["immob"], got[0][1]["stun"]), (0, 0))
    c.send("e_get_di;type=3;mobi_id=0;")
    got = c.frames()
    check("e_di answered", (got[0][0], got[0][1]["type"], got[0][1]["mobi_id"]), ("e_di", 3, 0))

    # --- the dump: mobs with levels, bars and weapons -----------------------------
    c.send("userMsg;entry=@/goto 100@;group=0;")
    got = c.until(lambda f: f[0] == "lcall")
    lcall = named(got, "lcall")[0]
    check("the dump is called with ws=0 although war=1", (lcall["id"], lcall["ws"]), (100, 0))
    arrival, pos = enter(c)
    loc = world.location(100)
    check("the player stands on the entry cell", pos, loc.entry_cell())
    seq = [(n, p) for n, p in arrival]
    mob_infos = [(i, p) for i, (n, p) in enumerate(seq) if n == "userInfo"]
    check("the dump has mobs", len(mob_infos) > 5, True)
    check("every mob's userInfo is followed at once by its usrUp",
          all(seq[i + 1][0] == "usrUp" and seq[i + 1][1]["id"] == p["id"]
              and seq[i + 1][1]["hcur"] == seq[i + 1][1]["hmax"] > 0
              for i, p in mob_infos), True)
    check("the dog is level 1, the bum level 3",
          sorted({(p["name"], p["lvl"]) for _, p in mob_infos if p["name"] in (82, 411)}),
          [(82, 1), (411, 3)])
    check("an empty effect list is pushed for the player",
          named(arrival, "e_list"), [dict(mobi_id=0, effects=[])])
    spawns = {p["pos"]: p["newUser"] for p in named(arrival, "lch") if "newUser" in p}
    DOG_HOME = 4551
    dog = spawns[DOG_HOME]
    bum = [p["id"] for _, p in mob_infos if p["name"] == 411][0]
    dog_hp = [p for p in named(arrival, "usrUp") if p["id"] == dog][0]["hmax"]
    check("the dog's bar is the curve's", dog_hp, dog_stats.hp_max)

    c.send("ss_get;target=%d;slot=3;" % dog)
    check("a dog has bare paws: eight empty slots", oids(c.frames()[0][1]), ["0"] * 8)
    c.send("ss_get;target=%d;slot=3;" % bum)
    hands = oids(c.frames()[0][1])
    knife = inventory.parse_oid(hands[6])
    check("the bum holds a knife in the primary hand",
          (len(hands), hands[:6], hands[7], knife[1:]), (8, ["0"] * 6, "0", (6230, items.COLD_ARM)))
    check("a virtual serial, far above the items table", knife[0] >= mobs.VIRTUAL_BASE, True)
    c.send("ss_get_di;obj=x%s;" % hands[6])
    got = c.frames()
    check("the knife's dynamic info is answered",
          (got[0][0], str(got[0][1]["obj"]), got[0][1]["break"] > 0), ("ss_di_coldarm", hands[6], True))
    c.send("ss_get_si;type=195;")
    check("and its static info", c.frames()[0][0], "ss_si_coldarm")

    # --- the first shot: ack, aim, burst, then war state -----------------------
    check("the dog is out of its aggro radius but in pistol range",
          dog_stats.aggro < mobs.hex_distance(pos, DOG_HOME, loc.width) <= PISTOL_SI["max_range"][0],
          True)
    # A real socket: switching away and back cannot revive the old aim.
    c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, entity(dog)))
    aiming = c.until(lambda f: f[0] == "faAim" and f[1].get("id") == 0)
    check("weapon-switch scenario accepted the initial aim", bool(named(aiming, "faAim")), True)
    c.send("ss_move;obj=x%s;from=512;to=513;" % pistol)
    switched = c.until(lambda f: f[0] == "actionCancel")
    check("accepted weapon switch cancels own aim immediately",
          named(switched, "actionCancel"), [dict(release=1, stop_aim=1)])
    c.send("ss_move;obj=x%s;from=513;to=512;" % pistol)
    switched += c.frames(2.0)
    check("no old shot after switching back", named(switched, "faShot"), [])
    c.send("ss_get_di;obj=x%s;" % pistol)
    unchanged = named(c.frames(), "ss_di_firearm")[0]
    check("cancelled aim keeps rounds and durability",
          (unchanged["ammo_count"], unchanged["break"]), (ammo, brk))
    tracker = FireTracker(dog, dog_hp)
    c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, entity(dog)))
    got = c.frames(0.3)
    check("aiming at a passive mob does not start combat",
          got, [("cmdAck", {"res": 0}),
                ("faAim", dict(id=0, pos=pos, ap=50 + 5 * LEVEL, ang=mobs.direction(pos, DOG_HOME, loc.width), num_shots=1))])
    tracker.feed(got)
    # The magazine report closes the burst; the experience and the dog's
    # reaction follow it in the same breath, so the window is held open a
    # moment longer to catch them.
    got = c.until(lambda f: f[0] == "ss_di_firearm")
    # War starts with the shot. One accelerated AP tick refills the pistol
    # cost, but the AI loop may observe it up to one iteration later.
    refill_at = time.monotonic() + combat.AP_TICK + combat.AI_TICK
    got += c.frames(0.4)
    tracker.feed(got)
    names_ = [n for n, _ in got]
    first = names_.index("faShot")
    check("the first paid burst starts war after the shot",
          [i > first for i, (name, p) in enumerate(got) if name == 'lch' and p.get('ws') == 1], [True])
    burst = names_[first:first + 3]
    check("one pair around the bullet's fate",
          (burst[0], burst[1] in ("faHit", "faMiss", "faWall"), burst[2]), ("faShot", True, "faShot"))
    check("the pair is the player's, open then closed",
          [{k: v for k, v in p.items() if k != "recovery_ms"} for n, p in got if n == "faShot"], [{"id": 0, "status": 1, "num_shots": 1}, {"id": 0, "status": 0}])
    check("the human pistol shot adds no cosmetic recovery delay",
          next(p["recovery_ms"] for n, p in got if n == "faShot" and p["status"] == 0), 0)
    check("native playback receives no fast-forward frame budget",
          any("animation_frames" in p for n, p in got if n == "faShot"), False)
    hit = named(got, "faHit")
    tail = names_[first + 3:]
    if hit:
        check("a hit names the dog and its damage",
              (hit[0]["target"], hit[0]["dmg"] + hit[0]["sdmg"] > 0), (dog, True))
        check("after the pair: the dog's bars, war, AP, then the magazine",
              tail[:4], ["usrUp", "lch", "c_ap", "ss_di_firearm"])
        check("the dog's health or stamina bar dropped",
              [p["hcur"] < dog_hp or p['scur'] < dog_stats.sp_max
               for n, p in got if n == "usrUp" and p["id"] == dog], [True])
        check("no shooting XP before the dog dies",
              [p for p in named(got, "rp_info") if p.get("xp_skills_mask", 0) & 2], [])
    else:
        check("after the pair: war, AP, then the magazine", tail[:3], ["lch", "c_ap", "ss_di_firearm"])
    check("the burst cost one shot's action points", named(got, "c_ap")[0]["ap"], 50 + 5 * LEVEL - COST)
    ammo -= 1
    check("the magazine lost a round", named(got, "ss_di_firearm")[0]["ammo_count"], ammo)
    # And the gun lost a point with it. A whole point: Store writes these
    # fields through int(), so anything fractional would round to nothing and
    # the durability bar would sit full for ever, which is the fault this
    # check exists to catch.
    after_brk = int(named(got, "ss_di_firearm")[0]["break"])
    check("the +3-level gun wears four or five points for this single round",
          brk - after_brk in (4, 5), True)
    brk = after_brk
    check("the dog turns on the shooter, and the room stays at war",
          [p for n, p in got if n == "lch"], [{"ws": 1}, {"enemy": dog}])
    dog_cell = last_cell(got, dog, DOG_HOME)

    # --- leaving is refused while the exit timer runs -----------------------------------
    # The dog took the shooter as its target above and keeps him, but that is
    # not what shuts the exit: the exit timer is, which every hit given or
    # taken starts (the client's own countdown, LocationInterface.
    # startExitTimer), and which runs fifteen seconds here. A bullet that found
    # the dog has started it; one that missed has not, and then the way out
    # is still open -- so the door is tried at the first hit of the fight,
    # the player's or the dog's, whichever comes first (try_exit).
    # /home goes through the same gate and is refused too, in a line of
    # chat rather than a second cmdAck. Not checked inside this scene: the
    # fight below is scripted frame by frame, and one more command in the
    # middle gives the dog half a second it does not have in the script.
    exit_tried = []

    def try_exit(frames):
        """chWorld once a hit has gone either way: res=39 and no gmap. Only
        the player and the dog fight here, and the dog has no gun, so any
        faHit or caHit is one the player gave or took. The frames it brings
        back, for the tracker and the dog's whereabouts."""
        if exit_tried or not [n for n, _ in frames if n in ("faHit", "caHit")]:
            return []
        exit_tried.append(True)
        recovered = testkit.wait_recovery(c)
        c.send("chWorld;")
        got = c.frames(0.4)
        check("chWorld while the exit timer runs: res=39 and no gmap",
              [(n, p) for n, p in got if n in ("cmdAck", "gmap", "lcall")],
              [("cmdAck", {"res": 39})])
        return recovered + got

    recovered = testkit.wait_recovery(c)
    got += recovered
    tracker.feed(recovered)
    dog_cell = last_cell(recovered, dog, dog_cell)
    got = try_exit(got)
    remaining = refill_at - time.monotonic()
    if remaining > 0:
        got += c.frames(remaining)
    tracker.feed(got)
    dog_cell = last_cell(got, dog, dog_cell)

    # --- moving cancels the aim, at no cost --------------------------------------------
    c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, entity(dog)))
    got = c.until(lambda f: f[0] == "faAim" and f[1].get("id") == 0, 1)
    # This aim is about to be cancelled by a walk and owes no pairs.
    tracker.feed([f for f in got if not (f[0] == "faAim" and f[1].get("id") == 0)])
    dog_cell = last_cell(got, dog, dog_cell)
    check("second aim starts with fully regenerated AP",
          [p["ap"] for n, p in got if n == "faAim" and p["id"] == 0], [50 + 5 * LEVEL])
    step = [n for n in progression.hex_neighbours(pos, loc.width, loc.height)
            if n not in loc.obstacles and n != dog_cell]
    step = max(step, key=lambda n: mobs.hex_distance(n, DOG_HOME, loc.width))
    c.send("moveTo;path=|%d|%d|;" % (pos, step))
    old_pos, pos = pos, step
    got = c.frames(1.5)
    tracker.feed(got)
    dog_cell = last_cell(got, dog, dog_cell)
    echoed = [(n, p) for n, p in got
              if n in ("cmdAck", "userMove") and p.get("id", 0) == 0][:2]
    phase = echoed[1][1].get("step_ms") if len(echoed) == 2 else None
    check("the movement phase remains within its current step",
          isinstance(phase, int) and 0 <= phase < mobs.HEX_MS, True)
    check("the walk is acknowledged and echoed with authoritative AP",
          echoed, [("cmdAck", {"res": 0}),
                   ("userMove", {"id": 0, "path": [old_pos, pos],
                                 "step_ms": phase, "ap": 50 + 5 * LEVEL})])
    check("no bullet leaves after the walk",
          [p for n, p in got if n == "faShot" and p.get("id", 0) == 0], [])
    check("and nothing is charged or reported",
          [n for n, _ in got if n in ("c_ap", "ss_di_firearm")], [])
    c.send("ss_get_di;obj=x%s;" % pistol)
    got = c.until(lambda f: f[0] == "ss_di_firearm")
    tracker.feed([f for f in got if f[0] != "ss_di_firearm"])
    dog_cell = last_cell(got, dog, dog_cell)
    check("the magazine is untouched", named(got, "ss_di_firearm")[0]["ammo_count"], ammo)

    # --- the fight to the death ----------------------------------------------------------
    bites = hits_on_me = punched = 0
    ap_max = 50 + 5 * LEVEL
    dead_frames = None
    for attempt in range(60):
        if ammo == 0:
            c.send("ss_use;target=x%s;obj=x%s;type=1;" % (rounds, pistol))
            got = c.until(lambda f: f[0] == "ss_di_firearm" and str(f[1]["obj"]) == pistol, 3)
            tracker.feed(got)
            ammo = named(got, "ss_di_firearm")[-1]["ammo_count"]
            check("reloaded mid-fight", ammo, CLIP)
        c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, entity(dog)))
        got = c.until(lambda f: f[0] == "ss_di_firearm" or (f[0] == "cmdAck" and f[1]["res"] != 0), 3)
        got += c.frames(0.2) + testkit.wait_recovery(c)
        if not [p for n, p in got if n == "lch" and p.get("dead") == dog]:
            got += try_exit(got)
        if got and got[-1][0] == 'caHit' and got[-1][1].get('id') == dog:
            # TCP may split the adjacent hit/update frames across reads.
            got += c.until(lambda f: f[0] == 'usrUp' and f[1].get('id') == 0, 1)
        tracker.feed(got)
        for i, (n, p) in enumerate(got):
            if n == "userMove" and p.get("id") == dog:
                dog_cell = p["path"][-1]
            elif n == "rp_info" and p.get("ap_max"):
                ap_max = p["ap_max"]          # a level-up widens the pool
            elif n == "caHit" and p.get("id") == dog:
                bites += 1
                check("a bite lands on the player as target 0", p["target"], 0)
                check("and the player's own bars follow it at once",
                      (got[i + 1][0], got[i + 1][1].get("id")), ("usrUp", 0))
                hits_on_me += 1
            elif n == "caMiss" and p.get("id") == dog:
                bites += 1
        if [p for n, p in got if n == "lch" and p.get("dead") == dog]:
            dead_frames = got
            break
        acks = named(got, "cmdAck")
        if acks and acks[0]["res"] != 0:
            check("only 'not enough AP' may refuse a shot mid-fight", acks[0]["res"], 11)
            time.sleep(0.7)
            continue
        if named(got, "ss_di_firearm"):
            ammo = named(got, "ss_di_firearm")[-1]["ammo_count"]
        if not punched and mobs.adjacent(pos, dog_cell, loc):
            # The dog is at the player's side: a bare-handed strike, which
            # lands at once (strike_time 0) and costs 5 AP.
            c.send("ss_use;type=16;obj=x0;target=%s;" % entity(dog))
            got = c.until(lambda f: f[0] == "c_ap", 2) + c.frames(0.2) + testkit.wait_recovery(c)
            tracker.feed(got)
            dog_cell = last_cell(got, dog, dog_cell)
            names_ = [n for n, _ in got]
            swing = [(n, p) for n, p in got if n in ("caHit", "caMiss") and p.get("id", 0) == 0]
            check("a punch: ack, then one caHit or caMiss of the player's",
                  (names_[0], len(swing)), ("cmdAck", 1))
            if swing[0][0] == "caHit":
                check("the punch names the dog", swing[0][1]["target"], dog)
                check("the dog's bars follow the punch",
                      [p["id"] for n, p in got if n == "usrUp" and p["id"] == dog] != [], True)
            else:
                check("a miss names the dog's hex", swing[0][1]["hex"], dog_cell)
            # The pool refills to the maximum between actions at the test's
            # regeneration, so the punch leaves at most max - 5.
            check("the fist costs 5 AP", named(got, "c_ap")[-1]["ap"] <= ap_max - combat.FIST_AP, True)
            punched = 1
            if [p for n, p in got if n == "lch" and p.get("dead") == dog]:
                dead_frames = got
                break
    check("the dog died within sixty shots", dead_frames is not None, True)
    check("and the door was tried while the timer ran", exit_tried, [True])
    # The dog comes for him; whether it gets a bite in, let alone lands one,
    # is its luck: with the scatter (combat.cone_of) the pistol hits every
    # time this close, and two good rolls kill the dog on its way. A bite
    # that did land was checked above for the usrUp behind it; the one that
    # kills, in the death scene below, where a bite is certain.
    check("the dog came for him, or bit before it fell", bites > 0 or dog_cell != DOG_HOME, True)
    check("every burst kept its shape", tracker.finish(), [])
    names_ = [n for n, _ in dead_frames]
    i_dead = [i for i, (n, p) in enumerate(dead_frames) if n == "lch" and p.get("dead") == dog][0]
    check("the kill is reported to the journal right after lch;dead",
          dead_frames[i_dead + 1], ("q_di_kill_mobs", dict(q_id=FIRST_Q, q_type=5, complete=0,
                                                         kill_num=[1])))
    dog_cell = last_cell(dead_frames, dog, dog_cell)
    # The dog was the only creature after the player, so the room is at
    # peace the moment it falls: lch;ws=0 right behind its lch;dead, not
    # leave_combat_timeout after the last shot. Held any longer, the client
    # keeps its exit button greyed (LocationInterface.battleMode) over a
    # fight that is over.
    ws_off = lambda f: f[0] == "lch" and f[1].get("ws") == 0
    tail = list(dead_frames)
    if not any(ws_off(f) for f in tail):
        tail += c.until(ws_off, 1.5)
    check("the room leaves the war state as its last hunter falls",
          [p for n, p in tail if n == "lch" and "ws" in p], [{"ws": 0}])
    # The client keeps a fight's awards and prints them as one line on
    # lch;ws=0; the kill's own rp_info has to be in before that frame, or it
    # is printed on its own behind the line (RoomCombat.kill releases it
    # before calm()).
    paid = [p for n, p in tail if n == "rp_info" and p.get("xp_skills_mask", 0) & 2]
    check("the tracked hits account for the dog's health", tracker.hp, 0)
    share = tracker.shot_damage / (tracker.shot_damage + tracker.punch_damage)
    shooting_xp = progression.combat_mob_xp(dog_stats.level, LEVEL, share, dog_stats.xp_mult)
    # rp_info packs melee before shooting when the punch earned a whole point.
    paid_shooting = [p["xp_skills"][1 if p["xp_skills_mask"] & 1 else 0] for p in paid]
    check("the lower-level dog pays the shooting share once on death, before peace",
          paid_shooting, [int(shooting_xp * calendar_bonus + 1e-9)])
    after_death = []
    if not any(n == "lch" and p.get("lostUser") == dog for n, p in tail):
        after_death = c.until(lambda f: f[0] == "lch" and f[1].get("lostUser") == dog, 4)
    got = list(tail) + after_death
    check("one bag appears where the dog fell before its corpse disappears",
          [(n, p) for n, p in got if n == "ss_loot"
           or (n == "lch" and p.get("lostUser") == dog)],
          [("ss_loot", {"s_status": 1, "hex": [dog_cell]}), ("lch", {"lostUser": dog})])
    # From here the room's own life goes on around the checks: the dog
    # respawns whenever that falls, and the peace has to hold meanwhile;
    # both are gathered and judged at the end.
    after = list(after_death)

    # --- the bag -------------------------------------------------------------------------------
    if not progression.within_reach(pos, dog_cell, loc.width, loc.height):
        pos, got = walk(c, loc, pos, lambda cell: mobs.adjacent(cell, dog_cell, loc), avoid={dog_cell})
        after += got
    c.send("ss_create;s_type=0;target=%d;" % dog_cell)
    got = c.frames()
    after += got
    check("the bag opens", only(got, "cmdAck"), [("cmdAck", {"res": 0})])
    c.send("ss_get;slot=24;")
    got = c.frames()
    after += got
    lst = oids(named(got, "ss_ack")[0])
    divider = lst.index("0")
    bag, loot = lst[:divider], lst[divider + 1:]
    check("the bag lists the player's things, a 0, then the loot",
          (pistol not in bag, rounds in bag, len(loot) >= 1), (True, True, True))
    kinds = sorted({inventory.parse_oid(o)[1] for o in loot})
    check("a dog leaves meat, and maybe a fang or a skin",
          all(k in (216, 217, 218) for k in kinds) and 216 in kinds, True)
    # Keep a second item in the bag while taking and returning the meat.
    # Its random fang/skin rolls depend on the level gap, not the fixture.
    c.send("ss_upd;s_status=2;obj=x%s;param=1;" % rounds)
    got = c.frames()
    after += got
    check("one carried round joins the corpse's existing bag",
          only(got, "cmdAck", "ss_loot"), [("cmdAck", {"res": 0})])
    c.send("ss_get;slot=24;")
    got = c.frames()
    after += got
    lst = oids(named(got, "ss_ack")[0])
    loot = lst[lst.index("0") + 1:]
    check("the shared bag holds more than one item", len(loot) >= 2, True)
    c.send("ss_get_di;obj=x%s;" % loot[0])
    got = c.frames()
    after += got
    check("loot has dynamic info like anything else",
          [(n, p["size"]) for n, p in got if n == "ss_di_heap"], [("ss_di_heap", 1)])
    c.send("ss_upd;s_status=1;obj=x%s;param=1;" % loot[0])
    got = c.frames()
    after += got
    check("one piece taken", only(got, "cmdAck", "ss_loot", "ss_obj_status"), [("cmdAck", {"res": 0})])
    c.send("ss_get;slot=8;")
    got = c.frames()
    after += got
    check("it is in the bag under the same id", loot[0] in oids(named(got, "ss_ack")[0]), True)
    c.send("ss_upd;s_status=2;obj=x%s;param=1;" % loot[0])
    got = c.frames()
    after += got
    check("and put back", only(got, "cmdAck", "ss_loot", "ss_obj_status"), [("cmdAck", {"res": 0})])
    c.send("ss_get;slot=24;")
    got = c.frames()
    after += got
    lst = oids(named(got, "ss_ack")[0])
    check("back on the ground", loot[0] in lst[lst.index("0") + 1:], True)
    c.send("ss_upd;s_status=3;obj=x0;param=1;")
    got = c.frames()
    after += got
    check("take all: ack, then the empty bag vanishes",
          only(got, "cmdAck", "ss_loot", "ss_obj_status"),
          [("cmdAck", {"res": 0}), ("ss_loot", {"s_status": 0, "hex": [dog_cell]})])
    c.send("ss_get;slot=8;")
    got = c.frames()
    after += got
    check("everything is in the bag", all(o in oids(named(got, "ss_ack")[0]) for o in loot), True)
    c.send("ss_upd;s_status=0;obj=x0;param=1;")
    got = c.frames(0.3)
    after += got
    check("closing the bag is answered with nothing", only(got, "cmdAck", "ss_ack", "ss_loot"), [])
    # Out of the way of the dog that is about to come back, so peace can hold.
    pos, got = walk(c, loc, pos,
                    lambda cell: mobs.hex_distance(cell, DOG_HOME, loc.width) >= dog_stats.aggro + 1.5
                    and mobs.hex_distance(cell, DOG_HOME, loc.width) <= PISTOL_SI["max_range"][0] - 2)
    after += got

    # --- peace returns, the dog too ---------------------------------------------------------------
    after += c.frames(8)
    got = after
    tracker2 = FireTracker()
    tracker2.feed(got)
    check("nothing shoots while nobody fights", tracker2.finish(), [])
    check("and peace holds while the bag is emptied and the dog comes back",
          [p for n, p in got if n == "lch" and "ws" in p], [])
    back = [i for i, (n, p) in enumerate(got) if n == "lch" and p.get("newUser") == dog]
    check("the dog respawns under its old id on its spawn cell",
          [got[i][1] for i in back], [dict(newUser=dog, pos=DOG_HOME, rtype=0)])
    i = back[0]
    check("with its details and full bars right behind",
          (got[i + 1][0], got[i + 1][1]["id"], got[i + 1][1]["lvl"],
           got[i + 2][0], got[i + 2][1]["id"], got[i + 2][1]["hcur"]),
          ("userInfo", dog, 1, "usrUp", dog, dog_hp))
    # A blow that nothing answers must not hold the player: the exit is shut
    # by the timer a hit starts, not by having swung. The dog has respawned
    # and is minding its own business, so a swing at bare ground wakes nobody,
    # hits nothing, and leaves the way out open.
    ground = [n for n in progression.hex_neighbours(pos, loc.width, loc.height)
              if n not in loc.obstacles and n != DOG_HOME]
    c.send("ss_use;type=16;obj=x0;target=%s;" % hexcell(ground[0]))
    got = c.frames(1.5)
    check("the swing at empty ground was accepted",
          [p["res"] for n, p in got if n == "cmdAck"][:1], [0])
    # The swing opens the war state -- the bar has to be charged -- and with
    # nothing woken by it the room closes it again on its next tick.
    check("and the room is at peace again as soon as it has landed",
          [p for n, p in got if n == "lch" and "ws" in p], [{"ws": 1}, {"ws": 0}])
    c.send("chWorld;")
    got = c.frames()
    check("a blow nothing answered leaves the way out open",
          [n for n, _ in got], ["cmdAck", "gmap", "marks"])
    # Back into the dump before logging out: a character that logs out on
    # the map is restored with on_map set, and the next sessions fight here.
    c.send("userMsg;entry=@/goto 100@;group=0;")
    c.until(lambda f: f[0] == "lcall")
    arrival, pos = enter(c)
    c.send("getInfo;lvl=0;id=0;type=0;")
    got = c.until(lambda f: f[0] == "usrUp")
    check("the fight left the player alive", named(got, "usrUp")[0]["hcur"] > 0, True)
    c.send("logout;")
    c.frames(0.3)
    c.s.close()

    # --- a heal, on a wounded character with a bandage slipped into the bag -----------------
    store = accounts.Store(DB)
    char_id = store.db.execute("SELECT id FROM characters WHERE name = 'gunner'"
                               ).fetchone()["id"]
    heal_type = next(t for t, (root, name) in sorted(items.catalogue().items())
                     if root == items.HEAL and items.params_of(t) is not None)
    heal_row = store.create_item(char_id, heal_type, items.HEAL, slot=inventory.BAG, use_count=1)
    store.save_character_state(char_id, hp=60, sp=0)
    store.close()
    heal_oid = inventory.oid_of(heal_row)
    HEAL_SI = items.params_of(heal_type)

    c = Client(connect())
    lcall = login(c)
    check("the character is back in the dump", lcall["id"], 100)
    arrival, pos = enter(c)
    c.send("getInfo;lvl=0;id=0;type=0;")
    got = c.until(lambda f: f[0] == "usrUp")
    check("wounded as written", (named(got, "usrUp")[0]["hcur"], named(got, "usrUp")[0]["scur"]), (60, 0))
    c.send("ss_use;type=2;obj=x%s;" % heal_oid)
    got = c.frames(0.3)
    check("a bandage: one ack and confirmed bar at once",
          (named(got, "cmdAck"), [str(p["heal_obj"]) for p in named(got, "actionStart")]),
          ([{"res": 0}], [heal_oid]))
    got = c.until(lambda f: f[0] == "ss_obj_status", HEAL_SI["heal_time"] / 1000.0 + 1.5)
    got += c.frames(0.3)         # the experience follows the item's removal
    heal = named(got, "heal")
    check("then, after heal_time, an absolute heal frame for oneself",
          (len(heal), heal and heal[0]["id"], heal and heal[0]["target"]), (1, 0, 0))
    check("healed by the item's range, stamina too",
          (HEAL_SI["min_h_rest"] <= heal[0]["hp"] - 60 <= HEAL_SI["max_h_rest"],
           heal[0]["sp"] >= 0), (True, True))
    check("a single-use bandage is removed",
          [(str(p["obj"]), p["status"]) for p in named(got, "ss_obj_status")], [(heal_oid, 0)])
    check("medicine gained experience",
          [bool(p["xp_skills_mask"] & 4) for p in named(got, "rp_info")], [True])
    c.send("logout;")
    c.frames(0.3)
    c.s.close()

    # --- a knife, in the hand of a character who has only ever shot -----------------------------
    # Стрельба 6 and Ближний бой 1 (the Shilo requirement), written into the database the way a
    # character who shot his way up would have them; the pistol goes to the
    # bag and a stall's knife into the hand. A blow that does not crit lands
    # on the dog's stamina first (wiki "Ближний бой"), and the dog has as
    # much of it as of health, so the first blows take no health at all:
    # they must train the blade all the same, and the kill must bring the
    # whole to the dog's price.
    store = accounts.Store(DB)
    ch = progression.Character.load(store, char_id)
    ch.skill[progression.MELEE] = [1, 0, progression.skill_xp_max(1)]
    ch.skill[progression.SHOOTING] = [6, 0, progression.skill_xp_max(6)]
    ch.recalc()
    ch.hp = ch.sp = None
    ch.save(store)
    pistol_uniq = inventory.parse_oid(pistol)[0]
    store.update_item(pistol_uniq, slot=inventory.BAG)
    fields = inventory.new_fields(KNIFE)
    knife_root = fields.pop("root")
    fields["slot"] = inventory.PRIMARY
    knife_row = store.create_item(char_id, KNIFE, knife_root, **fields)
    store.close()
    knife = inventory.oid_of(knife_row)

    c = Client(connect())
    login(c)
    arrival, pos = enter(c)
    spawns = {p["pos"]: p["newUser"] for p in named(arrival, "lch") if "newUser" in p}
    check("the dog is home again for the knife", spawns.get(DOG_HOME), dog)
    c.send("rp_get_info;")
    rp = named(c.until(lambda f: f[0] == "rp_info"), "rp_info")[0]
    check("a shooter's hands: Стрельба 6, Ближний бой 1 of 200 (eligible for Shilo)",
          (rp["a_skills"][:2], rp["xp_skills"][:2], rp["xp_max_skills"][0]), ([1, 6], [0, 0], 200))
    # Into the dog's aggro radius; it comes the rest of the way itself.
    pos, got = walk(c, loc, pos,
                    lambda cell: mobs.hex_distance(cell, DOG_HOME, loc.width) <= dog_stats.aggro - 0.5,
                    avoid={DOG_HOME})
    dog_cell = last_cell(got, dog, DOG_HOME)
    # This is a solo kill: actual damage earns the whole price once the dog
    # dies. Neither health nor stamina damage can award it while alive.
    mirror = progression.Character()
    mirror.skill[progression.MELEE] = [1, 0, progression.skill_xp_max(1)]
    kill_reward = (progression.combat_mob_xp(dog_stats.level, 1, xp_mult=dog_stats.xp_mult)
                   * calendar_bonus)
    dog_hp = dog_stats.hp_max
    actual_harm, premature_xp, shooting_pushed, dead_frames = 0, 0, 0, None
    for attempt in range(80):
        if mobs.adjacent(pos, dog_cell, loc):
            c.send("ss_use;type=16;obj=x%s;target=%s;" % (knife, entity(dog)))
            got = c.until(lambda f: f[0] == "c_ap" or (f[0] == "cmdAck" and f[1]["res"] != 0), 2)
            got += c.frames(0.2) + testkit.wait_recovery(c)
        else:
            got = c.frames(0.4)
        dog_cell = last_cell(got, dog, dog_cell)
        for i, (n, p) in enumerate(got):
            if n == "rp_info" and p["xp_skills_mask"] & 2:
                shooting_pushed += 1
            if not (n == "caHit" and p.get("id", 0) == 0 and p["target"] == dog):
                continue
            to_hp = min(p["dmg"], dog_hp)
            dog_hp -= to_hp
            harm = to_hp + p["sdmg"]
            if harm <= 0:
                continue
            actual_harm += harm
        if [p for n, p in got if n == "lch" and p.get("dead") == dog]:
            dead_frames = got
            break
        premature_xp += sum(n == 'rp_info' and bool(p['xp_skills_mask'] & 1) for n, p in got)
    check("the dog died to the knife", dead_frames is not None, True)
    check("the blade dealt actual damage before the kill", actual_harm > 0, True)
    check("no melee experience arrives while the dog is alive", premature_xp, 0)
    mirror.gain_xp(progression.MELEE, mirror.carry_xp(progression.MELEE, kill_reward), spec_on_top=True)
    # The level-6 character now penetrates this level-1 dog's armour.
    # Pure stamina XP is covered with a controlled armoured target separately.
    check("and not one of them Стрельба", shooting_pushed, 0)
    c.send("rp_get_info;")
    rp = named(c.until(lambda f: f[0] == "rp_info"), "rp_info")[0]
    check("the equal-level dog pays its base reward with the current calendar bonus",
          (rp["a_skills"][0], rp["xp_skills"][0]),
          (1, int(25 * (890/1100) * .95 * .7 * calendar_bonus)))
    check("to exactly one solo kill's price, without per-hit experience",
          [rp["a_skills"][0], rp["xp_skills"][0]], mirror.skill[progression.MELEE][:2])
    check("while Стрельба is where it was", (rp["a_skills"][1], rp["xp_skills"][1]), (6, 0))
    # The dog was all that was after him: peace at once, and the way out.
    tail = list(dead_frames)
    if not any(ws_off(f) for f in tail):
        tail += c.until(ws_off, 1.5)
    check("a knife kill ends the war state as a shot does",
          [p for n, p in tail if n == "lch" and "ws" in p], [{"ws": 0}])
    settled_names = [n for n, _ in tail]
    dead_at = next(i for i, (n, p) in enumerate(tail) if n == "lch" and p.get("dead") == dog)
    stop_at = next(i for i, (n, p) in enumerate(tail) if n == "lch" and p.get("ws") == 0)
    check("the eligible blade's kill settles XP once, before peace",
          settled_names[dead_at + 1:stop_at].count("rp_info"), 1)
    c.send("chWorld;")
    got = c.frames()
    check("and the way out is open at once",
          [(n, p.get("res")) for n, p in got if n in ("cmdAck", "gmap")], [("cmdAck", 0), ("gmap", None)])
    c.send("userMsg;entry=@/goto 100@;group=0;")
    c.until(lambda f: f[0] == "lcall")
    arrival, pos = enter(c)
    if dog not in [p["newUser"] for p in named(arrival, "lch") if "newUser" in p]:
        c.until(lambda f: f[0] == "lch" and f[1].get("newUser") == dog, 10)
    c.send("logout;")
    c.frames(0.3)
    c.s.close()
    # The pistol back into the hand for what follows.
    store = accounts.Store(DB)
    store.update_item(knife_row["uniq"], slot=inventory.BAG)
    store.update_item(pistol_uniq, slot=inventory.PRIMARY)
    store.close()

    # --- death and resurrection ------------------------------------------------------------------
    store = accounts.Store(DB)
    store.save_character_state(char_id, hp=2, sp=0)
    store.close()
    c = Client(connect())
    login(c)
    arrival, pos = enter(c)
    spawns = {p["pos"]: p["newUser"] for p in named(arrival, "lch") if "newUser" in p}
    check("the dog is back on its cell for the newcomer", spawns.get(DOG_HOME), dog)
    c.send("ss_get;target=0;slot=2;")
    check("the pistol is still in hand", oids(c.frames()[0][1])[0], pistol)
    c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, entity(dog)))
    got = c.until(lambda f: f[0] == "lch" and f[1].get("dead") == 0, 30)
    check("the dog kills the wounded player: lch;dead=0",
          [p for n, p in got if n == "lch" and "dead" in p], [{"dead": 0}])
    bitten = [i for i, (n, p) in enumerate(got) if n == "caHit" and p.get("id") == dog]
    check("with a bite", len(bitten) >= 1, True)
    check("and the player's own bars followed the bite at once",
          [(got[i + 1][0], got[i + 1][1].get("id")) for i in bitten[-1:]], [("usrUp", 0)])
    c.send("ss_use;type=16;obj=x%s;target=%s;" % (pistol, entity(dog)))
    got = c.frames(0.5)
    check("dead: a shot is refused with an ack and nothing follows",
          [(n, p) for n, p in got if n in ("cmdAck", "faAim")], [("cmdAck", {"res": 3})])
    c.send("moveTo;path=|%d|%d|;" % (pos, pos + 1))
    # The dog's own walk home after the kill (userMove;id=<dog>) is not the
    # dead player's; only his would be the fault.
    check("dead: a walk is dropped",
          [n for n, p in c.frames(0.4)
           if n in ("cmdAck", "breakMv") or (n == "userMove" and p.get("id") == 0)], [])
    # "Частичное восстановление", pressed the moment the body falls: the
    # window's countdown is only there to press it for whoever does not.
    c.send("resurrect;res_type=0;")
    got = c.until(lambda f: f[0] == "lcall", 2)
    check("resurrection is acknowledged and the character is called home",
          [(n, p.get("res", p.get("id"))) for n, p in got if n in ("cmdAck", "lcall")],
          [("cmdAck", 0), ("lcall", 102)])
    arrival, pos = enter(c)
    c.send("getInfo;lvl=0;id=0;type=0;")
    got = c.until(lambda f: f[0] == "usrUp")
    v = named(got, "usrUp")[0]
    # A free resurrection is the penalised one: the 10% of health and of
    # stamina its window prints (combat.Fighter.resurrect). The prices and
    # the rest of what dying costs are test_death's.
    check("alive at home, on a free resurrection's tenth of HP and stamina",
          (v["hcur"], v["hcur"] < v["hmax"], v["scur"]),
          (max(1, v["hmax"] * 10 // 100), True, v["smax"] * 10 // 100))
    c.send("logout;")
    c.frames(0.3)
except Exception:
    import traceback
    fails.append("test crashed:\n" + traceback.format_exc())
finally:
    srv.terminate()
    srv.wait(timeout=5)
    _drain.join(timeout=5)
    out = "".join(_log)
    if "Traceback" in out:
        fails.append("server logged a traceback:\n" + out[out.index("Traceback"):out.index("Traceback") + 2500])
    elif fails or os.environ.get("LAVA_TEST_LOG"):
        fails.append("server log tail:\n" + out[-4000:])

print()
if fails:
    print("FAILED %d:" % len(fails))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("combat OK")
