"""Persistent deadlines for one field elf per camp or mine, independent of boss hours."""
import asyncio
import copy
import logging
import math
import random
import time
from typing import NamedTuple

import camp_elites
import camp_loot
import combat
import mobs
import new_year as ny
import ny27_arena as arena
from ny27_mansion import FIELD_ELVES, CAMP_SANTA_PROFILES
import rooms
import storage
import world


log = logging.getLogger("lava")
LIFETIME = 30 * 60
RETRY = 60


class Mine(NamedTuple):
    miners: tuple[int, ...]
    reference: int
    floors: tuple[int, ...]


# One persisted encounter per mine, shared by every floor. Use the first
# floor as its key, disjoint from the camp centres. No retired mine rooms.
MINES = {
    # Only gold-sand miners. The Nubian looters and the diggers in 116
    # are not miners carrying sand. Ore shafts have separate guards.
    613: Mine((838, 839), 85, (613, 617, 1012, 1016, 1024, 1215, 1017, 1018, 1019)),
    614: Mine((840, 841), 98, (614, 616, 1013, 1015, 1023, 1214, 1020, 1021, 1022)),
    615: Mine((930, 931), 132, (615, 1014, 1216, 1254, 1273)),
}
FIELD_PROFILES = {**CAMP_SANTA_PROFILES,
                  **{key: CAMP_SANTA_PROFILES[mine.reference] for key, mine in MINES.items()}}


class State(NamedTuple):
    camp: int
    revision: int
    deadline: int
    location: int | None
    home_cell: int | None

    @property
    def active(self):
        return self.location is not None


class Schedule:
    def __init__(self, store, rng=None):
        self.db = store.db
        self.rng = rng if rng is not None else random.SystemRandom()

    def _next(self, now):
        return now + self.rng.randint(25 * 60, 35 * 60)

    def load(self, now):
        """Seed missing camps once. Only persistent location/cell ids survive a restart."""
        if not ny.enabled('quests', now):
            return {}
        with storage.atomic(self.db):
            states = {row['camp']: State(**dict(row)) for row in self.db.execute(
                'SELECT camp,revision,deadline,location,home_cell FROM ny27_camp_santas')
                if row['camp'] in FIELD_PROFILES}
            for camp in FIELD_PROFILES.keys() - states.keys():
                self.db.execute('INSERT INTO ny27_camp_santas(camp,revision,deadline)'
                                ' VALUES (?,0,?) ON CONFLICT(camp) DO NOTHING',
                                (camp, math.floor(now)))
                states[camp] = self.current(camp)
        return states

    def current(self, camp):
        row = self.db.execute('SELECT camp,revision,deadline,location,home_cell'
                              ' FROM ny27_camp_santas WHERE camp=?', (camp,)).fetchone()
        return State(**dict(row)) if row else None

    def _advance(self, state, deadline, location=None, home_cell=None):
        # A stale death, timeout or repeated callback must never reroll a newer timer.
        with storage.atomic(self.db):
            changed = self.db.execute(
                'UPDATE ny27_camp_santas SET revision=revision+1,deadline=?,location=?,home_cell=?'
                ' WHERE camp=? AND revision=?',
                (deadline, location, home_cell, state.camp, state.revision))
            if changed.rowcount != 1:
                return None
        return State(state.camp, state.revision + 1, deadline, location, home_cell)

    def spawn_due(self, state, now, eligible):
        """Pass only idle, replaceable mobs grouped by side location. Publish on success."""
        if (state.active or now < state.deadline or state.camp not in FIELD_PROFILES
                or not ny.enabled('quests', now)):
            return None
        mine = MINES.get(state.camp)
        if mine:
            locations = [loc for loc in mine.floors if eligible.get(loc)]
        else:
            side = camp_loot.SIDES.get(state.camp)
            locations = [loc for loc, cells in eligible.items()
                         if cells and loc != state.camp and (loc == side or any(
                             row.get('patrol') == state.camp for row in world.placed_in(loc)))]
        if not locations:
            return self._advance(state, math.ceil(now) + RETRY)
        loc = self.rng.choice(locations)
        cell = self.rng.choice(eligible[loc])
        return self._advance(state, math.ceil(now) + LIFETIME, loc, cell)

    def finish(self, state, now, *, killed=False, in_combat=False):
        if not state.active or state.camp not in FIELD_PROFILES:
            return None
        if not killed and (in_combat or now < min(state.deadline, ny.CLOSE)):
            return None
        # A living elf changes patrol on the next tick. A kill still earns the full cooldown.
        deadline = self._next(math.ceil(now)) if killed else math.ceil(now)
        return self._advance(state, deadline)


def toy_owner(mob, killer):
    # Damage is keyed by character across reconnects. First contributor wins ties.
    damage = {cid: entry[0] for cid, entry in mob.xp_ledger.items()
              if isinstance(cid, int) and cid > 0 and entry[0] > 0}
    if damage:
        return max(damage, key=damage.get)
    if killer is not None and killer.is_player:
        return killer.sess.char_id


def toy_task(store, cid, now):
    import ny27_quests as story
    import ny27_store as ledger
    if not cid or not ny.enabled('quests', now):
        return None
    task = next((r for r in store.quests(cid) if r['type'] == story.CAMP_TOYS and not r['complete']), None)
    if task and not ledger.claimed(store.db, store.character(cid)['account_id'], story.toy_day_key(now)):
        return task


def quest_loot(rc, mob, loot):
    cid = getattr(mob, 'toy_owner', None)
    now = time.time()
    missing = set()
    if cid and rc.store.lock_quest_character(cid):
        task = toy_task(rc.store, cid, now)
        if task:
            mob.toy_reason = f"ny_toys:{task['q_id']}"
            missing = {tid for tid in ny.CAMP_TOYS if not rc.store.items_of(cid, type_id=tid)}
            missing.difference_update(r['type_id'] for r in rc.store.db.execute(
                'SELECT i.type_id FROM ground g JOIN items i ON i.uniq=g.uniq '
                'WHERE g.drop_owner=? AND g.drop_reason=? AND g.loc=? AND g.expires_at>?',
                (cid, mob.toy_reason, rc.place[0], now)))
    return tuple(pair for pair in loot if pair[0] not in ny.CAMP_TOYS or pair[0] in missing)


def lay_loot(rc, mob, loot, until):
    toys = {r['uniq']: min(until[r['uniq']], ny.EXPIRY) for r in loot if r['type_id'] in ny.CAMP_TOYS}
    until.update(toys)
    if toys:
        rc.store.lay_down(toys, rc.place, mob.cell, drop_owner=mob.toy_owner, drop_reason=mob.toy_reason)
    rc.store.lay_down({u: end for u, end in until.items() if u not in toys}, rc.place, mob.cell)


def settle_kill(rc, mob, now):
    """Advance the same encounter once, in the transaction that lays down the bag."""
    state = mob.camp_santa
    if (mob.type_id not in FIELD_ELVES or state.location != rc.room.loc.id
            or state.home_cell != mob.home or not state.active
            or not getattr(rc.store.db, '_atomic_depth', 0)):
        return False
    return Schedule(rc.store).finish(state, now, killed=True) is not None


# Ordinary ranged fighters used as damage references. The base is capped at
# 18 and uses its outpost's level-18 fighter rather than a level-20 gunner.
_ATTACK = {80: 265, 81: 279, 84: 298, 85: 309, 88: 325, 92: 1564,
           93: 372, 98: 406, 132: 775, 168: 1034, 263: 1034}


def _fighter(eid, state, original):
    profile = FIELD_PROFILES[state.camp]
    tier = next(row for row in arena.TIERS if row[5] == profile.gun)
    santa = mobs.Mob(eid, tier[4] + 1, original.home)
    reference = MINES[state.camp].reference if state.camp in MINES else state.camp
    st = santa.stats = copy.copy(mobs.stats(_ATTACK[reference]))
    st.type_id, st.name = santa.type_id, mobs.stats(santa.type_id).name
    st.level, st.hp_max, st.armor = profile.level, profile.hp, profile.armor
    if profile.defense_source is not None:
        source = mobs.stats(profile.defense_source)
        st.dodge, st.crit_evade = source.dodge, source.crit_evade
    st.weapon_type_id, st.weapon_class = profile.gun, tier[6]
    st.role, st.plain_weapon = 'mob', True
    # Keep local detection rules even when damage comes from another fighter.
    st.aggro = original.stats.aggro
    santa.proximity_aggro = original.proximity_aggro
    santa.reset()
    santa.cell = original.cell
    santa.camp_santa = state
    santa.replaced_mob = original
    return santa


def _remove(rc, mob):
    mob.alive = False
    mob.away = True
    rc.mobs.pop(mob.eid)
    rc.room.npcs.pop(mob.eid, None)
    if getattr(rc.room, 'motion', None) is not None:
        rc.room.motion.forget(mob)
    rc.room.broadcast(('lch', dict(lostUser=mob.eid)))


def _return(rc, original):
    if rc.mobs.get(original.eid) is original and not original.alive and not original.away:
        rc.respawn(original)


def restore(rc, santa, *, killed):
    """The corpse path already announced lostUser. A peaceful expiry must do it here."""
    original = getattr(santa, 'replaced_mob', None)
    if original is None or rc.mobs.get(santa.eid) is not santa:
        return
    if killed:
        rc.mobs.pop(santa.eid)
    else:
        _remove(rc, santa)
    original.away = False
    rc.mobs[original.eid] = original
    if killed:
        asyncio.get_running_loop().call_later(combat.RESPAWN_DELAY, _return, rc, original)
    else:
        _return(rc, original)


def _busy(rc, mob):
    if mob.target is not None or mob.aim is not None or mob.spit_target is not None:
        return True
    for fighter in rc.fighters():
        attack = getattr(fighter, 'pending_attack', None)
        if attack is None or (fighter.aim is None and fighter.strike is None):
            continue
        target, cell = attack
        if target is mob or (target is None and cell == mob.cell):
            return True
    return False


class FieldCamps:
    """One local timer for all camps, including rooms with no map viewers."""
    def __init__(self, runtime):
        self.rooms, self.store = runtime.rooms, runtime.store
        self.schedule = runtime.camp_schedule
        self.states, self.live = {}, {}
        self.handle = None
        self.locations = {}

    def _index(self):
        for camp in CAMP_SANTA_PROFILES:
            self.locations[camp] = set()
            if camp in camp_loot.SIDES:
                self.locations[camp].add(camp_loot.SIDES[camp])
        for loc, rows in world.placements().items():
            for row in rows:
                camp = row.get('patrol')
                if camp in self.locations and loc != camp:
                    self.locations[camp].add(loc)

        for key, mine in MINES.items():
            self.locations[key] = set(mine.floors)

    def _candidates(self, camp, loc):
        mine = MINES.get(camp)
        if mine and loc not in mine.floors:
            return {}
        room = self.rooms.get(loc)
        if not room.loc.war or room.ws or getattr(room, 'ny_fight', None):
            return {}
        rc = combat.room_combat(room, self.store)
        protected = camp_elites.QUEST_TARGETS.get(camp, ())
        return {mob.home: (rc, mob) for mob in rc.mobs.values()
                if mob.alive and not mob.away and mob.eid in room.npcs
                and (not mine or mob.type_id in mine.miners)
                and mob.stats.role == 'mob' and mob.stats.can_attack
                and mob.type_id not in protected and mob.type_id not in (1749, 1750, 1751, 2170)
                and mob not in rc.bosses and mob not in rc.escorts
                and not hasattr(mob, 'camp_santa') and not mob.homing and not mob.walk
                and not mob.xp_ledger and not _busy(rc, mob)}

    def _install(self, state, rc, original):
        santa = _fighter(self.rooms.ids.npc(), state, original)
        _remove(rc, original)
        rc.mobs[santa.eid] = santa
        rc.room.npcs[santa.eid] = rooms.NPC(santa.cell, santa.type_id, world.MOB)
        self.live[state.camp] = (rc, santa)
        for viewer in list(rc.room.players):
            rooms.send_to(viewer, 'lch', dict(newUser=santa.eid, pos=santa.cell, rtype=world.MOB))
            rooms.send_npc_info_to(viewer, santa.eid)

    def _update(self, state, now):
        camp = state.camp
        if state.active:
            encounter = self.live.get(camp)
            if encounter:
                rc, santa = encounter
                if not santa.alive:
                    if not getattr(santa, '_corpse_done', False):
                        return
                    del self.live[camp]
                    self.states[camp] = self.schedule.current(camp)
                    return
                if (now < state.deadline and now < ny.CLOSE) or _busy(rc, santa):
                    return
            elif now < state.deadline and now < ny.CLOSE:
                pair = self._candidates(camp, state.location).get(state.home_cell)
                if pair:
                    self._install(state, *pair)
                return
            following = self.schedule.finish(state, now)
            if encounter:
                restore(rc, santa, killed=False)
                del self.live[camp]
        else:
            if now < state.deadline or not ny.enabled('quests', now):
                return
            locations = list(self.locations[camp])
            self.schedule.rng.shuffle(locations)
            for loc in locations:
                available = self._candidates(camp, loc)
                if available:
                    following = self.schedule.spawn_due(state, now, {loc: tuple(available)})
                    if following:
                        self.states[camp] = following
                        self._install(following, *available[following.home_cell])
                    break
            else:
                following = self.schedule.spawn_due(state, now, {})
        self.states[camp] = following or self.schedule.current(camp)

    def tick(self, now):
        if not self.states and ny.enabled('quests', now):
            self._index()
            self.states = self.schedule.load(now)
        for camp, state in self.states.items():
            if state.active or now >= state.deadline:
                try:
                    self._update(state, now)
                except Exception:
                    log.exception('Field Santa update failed in camp %s', camp)

    def start(self):
        self.stop()
        try:
            self.tick(time.time())
        except Exception:
            log.exception('Field Santa schedule unavailable')
        if time.time() < ny.CLOSE or self.live:
            self.handle = asyncio.get_running_loop().call_later(1 if self.states else 60, self.start)

    def stop(self):
        if self.handle is not None:
            self.handle.cancel()
            self.handle = None
