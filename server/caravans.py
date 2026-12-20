"""Shared, persistent caravan encounters on explicitly marked world cells.

A mark is a chance to meet a caravan, never a permanent placement. A committed
dead slot has consumed its loot right in the caller's loot transaction. Live
vitals are checkpointed at other deaths and when the last player leaves.
"""
import asyncio
import json
import logging
import math
from pathlib import Path
import random
import time
import uuid
import weakref

import caravan_placement as placement
import encounters
import coasts
import mobs
import rooms as room_api
import storage
import travel
import world

log = logging.getLogger('lava')
CHANCE = .03
COOLDOWN = 1800
IDLE_TIMEOUT = 15 * 60
CHIEF_CHANCE = .35
ASTROBLEMA = 2457
DATA = Path(__file__).resolve().parents[1] / 'data' / 'caravan_locations.json'
KINDS = {
    'maghrib_8': (1949, (1930, 1931), 1929),
    'slavers_12': (1950, (1935, 1936, 1938), 1934),
    'military_16': (1951, (1940, 1941, 1943), 1939),
    'special_18': (1952, (1945, 1946, 1947, 1948), 1944),
}

# The Abri chief fires five rounds per burst alongside three guards. Apply
# the reduction once to the encounter's own profile, never to shared stats.
SLAVER_DAMAGE = {1934: .75, 1935: .9, 1936: .9, 1938: .9}


def _key(cell):
    return '%d,%d' % cell


def load_marks(path=DATA):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('version') != 1 or not isinstance(data.get('caravans'), dict):
        raise ValueError('Invalid caravan mark document')
    return _marks(data['caravans'])


def _marks(values):
    out = {}
    for key, kind in values.items():
        try:
            cell = tuple(int(part) for part in key.split(','))
        except (ValueError, AttributeError):
            raise ValueError('Invalid caravan coordinate') from None
        if (len(cell) != 2 or _key(cell) != key or not world.in_map(*cell)
                or kind not in KINDS):
            raise ValueError('Invalid caravan mark')
        out[cell] = kind
    return out


def _dump(state):
    return json.dumps(state, sort_keys=True, separators=(',', ':'))


def _state(row):
    state = json.loads(row['state_json'])
    slots = state.get('slots', ())
    if (state.get('version') != 1 or not isinstance(slots, list)
            or not slots or len(slots) > placement.MAX_ACTORS
            or [s.get('slot') for s in slots] != list(range(len(slots)))):
        raise ValueError('Invalid saved caravan slots')
    if any(type(s.get('loot_level', 0)) is not int or s.get('loot_level', 0) < 0
           for s in slots):
        raise ValueError('Invalid saved caravan contributor level')
    site = state.get('astroblema')
    if site and 'shards_allowed' in site and type(site['shards_allowed']) is not bool:
        raise ValueError('Invalid saved astroblema eligibility')
    return state


class Caravans:
    def __init__(self, rooms, store, *, marks=None, clock=time.time,
                 rng=None, placement_rng=None, loop=None):
        self.rooms, self.store = rooms, store
        self.marks = load_marks() if marks is None else _marks(marks)
        self.clock = clock
        self.rng = rng if rng is not None else random.Random()
        self.placement_rng = placement_rng if placement_rng is not None else random.Random()
        self.loop = loop
        self.armed = weakref.WeakKeyDictionary()
        self.rolled = weakref.WeakKeyDictionary()
        self.expiry = weakref.WeakKeyDictionary()
        rooms.caravans = self

    @staticmethod
    def is_actor(mob):
        return getattr(mob, 'caravan_slot', None) is not None

    @classmethod
    def is_guard(cls, mob):
        return cls.is_actor(mob) and not mob.caravan_camel

    def _loop(self):
        return self.loop if self.loop is not None else asyncio.get_running_loop()

    def begin_visit(self, sess):
        self.disarm(sess)
        self.rolled[sess] = {}

    def disarm(self, sess):
        armed = self.armed.pop(sess, None)
        if armed is not None and armed['timer'] is not None:
            armed['timer'].cancel()

    @staticmethod
    def _allowed(sess):
        return (bool(sess.char_id) and not sess.closed and sess.on_map
                and not getattr(sess, 'eden_sentence', None))

    def arm(self, sess, sx=None, sy=None, tx=None, ty=None, speed=None):
        """One cached roll per marked cell of this map visit, across reroutes."""
        self.disarm(sess)
        if not self._allowed(sess) or not sess.leg:
            return
        leg = sess.leg
        if sx is None:
            started, sx, sy, vx, vy = leg
            total = max(0, sess.arrival.when() - started)
            tx, ty, speed = sx + vx*total, sy + vy*total, math.hypot(vx, vy)
        if speed <= 0:
            return
        crossed = encounters.crossings(sx, sy, tx, ty, speed)
        total = math.hypot(tx-sx, ty-sy) / speed
        rolled = self.rolled.setdefault(sess, {})
        queue = []
        for index, (entered, cell) in enumerate(crossed):
            if cell not in self.marks or coasts.is_coastal_cell(*cell):
                continue
            if cell not in rolled:
                rolled[cell] = self.rng.random() < CHANCE
            if not rolled[cell]:
                continue
            # Remain inside even a short diagonal cell, and recheck at callback.
            left = crossed[index+1][0] if index+1 < len(crossed) else total
            if left <= entered:
                if cell != (math.floor(tx), math.floor(ty)):
                    continue
                when = leg[0] + total
            else:
                when = leg[0] + entered + min(.05/speed, (left-entered)/2)
            queue.append((when, cell))
        if queue:
            armed = dict(leg=leg, queue=queue, timer=None,
                         endpoint=(tx,ty), deadline=leg[0]+total)
            self.armed[sess] = armed
            self._schedule(sess, armed)

    def _schedule(self, sess, armed):
        if not armed['queue'] or self.armed.get(sess) is not armed:
            if self.armed.get(sess) is armed:
                self.armed.pop(sess, None)
            return
        when, cell = armed['queue'].pop(0)
        armed['timer'] = self._loop().call_later(
            max(0, when-self._loop().time()), self._spring, sess, armed, cell)

    def _spring(self, sess, armed, cell):
        if self.armed.get(sess) is not armed:
            return
        try:
            if not self._allowed(sess) or not self._valid_leg(sess, armed['leg']):
                self.disarm(sess)
                return
            if tuple(map(math.floor, sess.current_pos())) == cell:
                if self.start(sess, cell, armed['leg']) is not None:
                    self.disarm(sess)
                    return
        except storage.CommitError:
            # Unknown commit is never retried with another generation here.
            log.exception('Could not confirm caravan creation on %s', cell)
            self.disarm(sess)
            return
        except Exception:
            log.exception('Caravan interception on %s failed', cell)
        self._schedule(sess, armed)

    def _valid_leg(self, sess, leg):
        if sess.leg is leg:
            return True
        armed = self.armed.get(sess)
        # Session.arrive is queued first. An exact boundary endpoint therefore
        # completes the leg before our same-time callback; accept only this
        # still-armed, stationary endpoint, never a delayed previous cell.
        return (sess.leg is None and armed is not None and armed['leg'] is leg
                and getattr(sess, 'arrival', None) is None
                and self._loop().time() >= armed['deadline']
                and all(abs(a-b) < 1e-8 for a,b in zip(sess.current_pos(),armed['endpoint'])))

    def _read(self, key, *, lock=False):
        sql = 'SELECT * FROM caravan_encounters WHERE cell=?'
        if lock and storage.using_postgres(self.store.db):
            sql += ' FOR UPDATE'
        return self.store.db.execute(sql, (key,)).fetchone()

    @staticmethod
    def _active(row, state=None):
        if row is None:
            return False
        state = state if state is not None else _state(row)
        return not state.get('expired', False) and any(not s['dead'] for s in state['slots'])

    @staticmethod
    def _occupied(room, *, previous=False):
        out = {sess.live_cell() for sess in room.players}
        old = set(getattr(room, 'caravan_slots', {})) if previous else set()
        if previous:
            old.add(getattr(room, 'caravan_astroblema', None))
        out.update(n.cell for eid, n in room.npcs.items() if eid not in old)
        return out

    def _new_state(self, room, kind, side, *, layout=None):
        camel, guards, chief = KINDS[kind]
        # One joint roll, stored in the generation: joining/restoring never rerolls.
        has_chief = self.placement_rng.random() < CHIEF_CHANCE
        count = self.placement_rng.choice((1, 2))
        first_guards = (*guards, chief) if has_chief else guards
        groups = [(camel, first_guards)] + [(camel, guards)]*(count-1)
        ranges = {t:mobs.stats(t).range for c, g in groups for t in (c, *g)}
        occupied = self._occupied(room, previous=True)
        if layout is None:
            layout = placement.prepare(room.loc, occupied=occupied)
        result = placement.plan(room.loc, groups, side, occupied=occupied,
                                ranges=ranges, rng=self.placement_rng, layout=layout)
        if result is None and count == 2:
            result = placement.plan(room.loc, groups[:1], side, occupied=occupied,
                                    ranges=ranges, rng=self.placement_rng, layout=layout)
        if result is None:
            return None
        slots = []
        for group_id, group in enumerate(result.groups):
            for index, (cell, type_id) in enumerate(group.spawns):
                st = mobs.stats(type_id)
                slots.append(dict(slot=len(slots), type_id=type_id, group=group_id,
                                  camel=index == 0, home=cell, cell=cell,
                                  hp=st.hp_max, sp=st.sp_max, ap=st.ap_max, dead=False,
                                  loot_level=0))
        site = None
        if has_chief:
            landmark = placement.landmark_cell(room.loc, result.spawns,
                occupied=occupied, rng=self.placement_rng, layout=layout)
            if landmark is None:
                return None
            site = dict(cell=landmark, claimed=False)
        return dict(version=1, slots=slots, astroblema=site)

    def start(self, sess, cell, leg=None):
        """After a successful roll: create or join this cell's normal room."""
        if (not self._allowed(sess) or cell not in self.marks
                or coasts.is_coastal_cell(*cell)):
            return None
        if leg is not None and (not self._valid_leg(sess, leg)
                or tuple(map(math.floor, sess.current_pos())) != cell):
            return None
        kind, key = self.marks[cell], _key(cell)
        loc_id = world.pack(*cell)
        if not world.passable(*cell) or world.location_at(*cell) != loc_id:
            return None
        room = self.rooms.get(loc_id, restore_caravan=False)
        row, state = self.restore_room(room)
        layout = None
        if not self._active(row, state):
            if room.players:
                return None  # Never create a new pack under existing occupants.
            if row is not None and row['ready_at'] > self.clock():
                return None
            side = encounters.entered_cell_over(leg, cell) if leg else travel.W
            layout = placement.prepare(room.loc, occupied=self._occupied(room, previous=True))
            state = self._new_state(room, kind, side, layout=layout)
            if state is None:
                return None
            raw, generation = _dump(state), uuid.uuid4().hex
            with storage.atomic(self.store.db):
                current = self._read(key, lock=True)
                if current is None:
                    self.store.db.execute(
                        'INSERT INTO caravan_encounters(cell,generation,kind,state_json,ready_at,idle_until) '
                        'VALUES(?,?,?,?,0,?) ON CONFLICT(cell) DO NOTHING',
                        (key, generation, kind, raw, self.clock() + IDLE_TIMEOUT))
                elif not self._active(current) and current['ready_at'] <= self.clock():
                    self.store.db.execute(
                        'UPDATE caravan_encounters SET generation=?,kind=?,state_json=?,ready_at=0,idle_until=? '
                        'WHERE cell=? AND generation=? AND state_json=?',
                        (generation, kind, raw, self.clock() + IDLE_TIMEOUT,
                         key, current['generation'], current['state_json']))
            # Never publish actors before commit was confirmed.
            row, state = self.restore_room(room)
        if not self._active(row, state):
            return None
        side = encounters.entered_cell_over(leg, cell) if leg else travel.W
        if room.combat is not None:
            spawns = [(m.cell, m.type_id) for m in room.combat.mobs.values()
                      if self.is_actor(m) and m.alive]
        else:
            spawns = [(n.cell, n.type_id) for eid,n in room.npcs.items()
                      if eid in room.caravan_slots]
        ranges = {t:mobs.stats(t).range for c,t in spawns}
        pos = placement.free_entry(room.loc, side, spawns,
                                    occupied=self._occupied(room), ranges=ranges, layout=layout)
        if pos is None:
            return None
        sess.meet(loc_id, pos, *cell)
        return room

    def restore_room(self, room):
        """Attach a fresh durable snapshot and return it for this operation only."""
        if type(room.key) is not int:
            return None, None
        cell = world.unpack(room.key)
        if cell not in self.marks or world.pack(*cell) != room.key:
            return None, None
        row = self._read(_key(cell))
        if row is None:
            return None, None
        if not row['idle_until']:
            # Existing encounters get one initial grace period on upgrade.
            # CAS prevents another restoration/restart from renewing it.
            self.store.db.execute(
                'UPDATE caravan_encounters SET idle_until=? WHERE cell=? AND generation=? AND idle_until=0',
                (self.clock() + IDLE_TIMEOUT, row['cell'], row['generation']))
            self.store.db.commit()
            row = self._read(row['cell'])
        state = _state(row)
        room.caravans = self
        room.caravan_cell = _key(cell)
        if not state.get('expired') and row['idle_until'] <= self.clock():
            self.expire_room(room, row['generation'])
            row = self._read(row['cell'])
            state = _state(row)
        if state.get('expired'):
            self._clear_expired(room, row, state)
            return row, state
        self._arm_expiry(room, row)
        if getattr(room, 'caravan_generation', None) == row['generation']:
            room.caravan_snapshot = row['state_json']
            room.caravan_state = state
            self._discard_claimed(room, state)
            self._restore_astroblema(room, state)
            return row, state
        # A new generation replaces only old caravan actors, never ground/players.
        for eid in getattr(room, 'caravan_slots', {}):
            room.npcs.pop(eid, None)
            if room.combat is not None:
                old = room.combat.mobs.pop(eid, None)
                if old is not None:
                    self._stop(room, old)
            room.broadcast(('lch', dict(lostUser=eid)))
        room.caravan_generation = row['generation']
        room.caravan_snapshot = row['state_json']
        room.caravan_state = state
        room.caravan_slots = {}
        for slot in state['slots']:
            if not slot['dead']:
                eid = self.rooms.ids.npc()
                room.caravan_slots[eid] = slot['slot']
                room.npcs[eid] = room_api.NPC(slot['cell'], slot['type_id'], world.MOB)
        if room.combat is not None:
            self.bind_combat(room.combat)
        for eid in room.caravan_slots:
            npc = room.npcs[eid]
            room.broadcast(('lch', dict(newUser=eid, pos=npc.cell, rtype=npc.root)))
            for sess in list(room.players):
                room_api.send_npc_info_to(sess, eid)
        self._restore_astroblema(room, state)
        return row, state

    def _arm_expiry(self, room, row, *, delay=None):
        previous = self.expiry.get(room)
        if previous is not None:
            if previous[0] == row['generation']:
                return
            previous[1].cancel()
        wait = max(0, row['idle_until'] - self.clock()) if delay is None else delay
        if delay is None and wait == 0 and room.players:
            return  # The last departure will recheck the overdue encounter.
        handle = self._loop().call_later(wait, self.expire_room, room, row['generation'])
        self.expiry[room] = row['generation'], handle

    def damage_landed(self, combat, mob):
        """One indexed deadline write per actual hit; no slot JSON rewrite.

        Both groups share the generation's deadline. The original timer is
        retained and consults the durable deadline when it wakes up.
        """
        if self._group_slot(combat, mob) is None:
            return False
        until = self.clock() + IDLE_TIMEOUT
        # A failed housekeeping write must neither interrupt damage nor let
        # this loaded encounter expire during a fight. The same timer retries
        # the pending deadline under the encounter lock.
        try:
            with storage.atomic(self.store.db):
                changed = self.store.db.execute(
                    'UPDATE caravan_encounters SET idle_until=CASE WHEN idle_until<? THEN ? ELSE idle_until END'
                    ' WHERE cell=? AND generation=? AND ready_at=0',
                    (until, until, mob.caravan_cell, mob.caravan_generation))
        except Exception:
            combat.room.caravan_pending_deadline = (mob.caravan_generation, until)
            log.exception('Could not checkpoint caravan damage in %s', mob.caravan_cell)
            return False
        return changed.rowcount == 1

    def room_left(self, room):
        """The last player's departure releases an overdue idle encounter."""
        generation = getattr(room, 'caravan_generation', None)
        if not room.players and generation is not None:
            self.expire_room(room, generation)

    def expire_room(self, room, generation):
        """End this generation atomically, then remove only its own figures."""
        previous = self.expiry.get(room)
        if previous is not None and previous[0] == generation:
            self.expiry.pop(room, None)
            previous[1].cancel()
        try:
            with storage.atomic(self.store.db):
                row = self._read(_key(world.unpack(room.key)), lock=True)
                if row is None or row['generation'] != generation:
                    return
                state = _state(row)
                if not state.get('expired'):
                    pending = getattr(room, 'caravan_pending_deadline', None)
                    if pending is not None and pending[0] == generation and pending[1] > row['idle_until']:
                        self.store.db.execute(
                            'UPDATE caravan_encounters SET idle_until=? WHERE cell=? AND generation=?',
                            (pending[1], row['cell'], generation))
                        row = dict(row, idle_until=pending[1])
                    if row['idle_until'] > self.clock():
                        self._arm_expiry(room, row)
                        return
                    if room.players:
                        return  # Presence blocks cleanup without resetting the damage clock.
                    rc = room.combat
                    if (rc is not None and getattr(room, 'caravan_generation', None) == generation
                            and self._live_state(row, rc, strict=True) is None):
                        # A real death must finish its existing loot transaction;
                        # expiry never consumes an uncommitted kill's loot right.
                        self._arm_expiry(room, row, delay=30)
                        return
                    state['expired'] = True
                    if state.get('astroblema'):
                        state['astroblema']['claimed'] = True
                    ready = row['ready_at'] or self.clock() + COOLDOWN
                    self.store.db.execute(
                        'UPDATE caravan_encounters SET state_json=?,ready_at=? WHERE cell=? AND generation=?',
                        (_dump(state), ready, row['cell'], generation))
            # Publication follows confirmed commit; retries also reconcile an
            # unknown commit without generating loot or a replacement caravan.
            self._clear_expired(room, row, state)
        except Exception:
            log.exception('Could not expire caravan %s in %s', generation, room.key)
            if getattr(room, 'caravan_generation', generation) == generation:
                self._arm_expiry(room, {'generation': generation}, delay=30)

    def _clear_expired(self, room, row, state):
        previous = self.expiry.pop(room, None)
        if previous is not None:
            previous[1].cancel()
        corpses = {}
        removed = False
        for eid, index in getattr(room, 'caravan_slots', {}).items():
            mob = room.combat.mobs.get(eid) if room.combat is not None else None
            if mob is not None and not mob.alive:
                corpses[eid] = index
                continue  # Let the normal corpse/loot callback finish.
            room.npcs.pop(eid, None)
            if mob is not None:
                self._stop(room, mob)
                room.combat.mobs.pop(eid, None)
            room.broadcast(('lch', dict(lostUser=eid)))
            removed = True
        site = getattr(room, 'caravan_astroblema', None)
        if site is not None:
            room.npcs.pop(site, None)
            room.broadcast(('lch', dict(lostUser=site)))
            removed = True
        room.caravan_astroblema = None
        room.caravan_generation = row['generation']
        room.caravan_snapshot = _dump(state)
        room.caravan_state = state
        room.caravan_slots = corpses
        if removed and room.combat is not None:
            room.combat.calm()

    @staticmethod
    def _astroblema_unlocked(state):
        # A committed death of this encounter's sole chief unlocks the site.
        # Live/cached actors do not decide the right; persisted slots do.
        chiefs = [slot for slot in state['slots']
                  if slot['type_id'] in placement.BASHI_TYPES]
        return len(chiefs) == 1 and chiefs[0]['dead'] is True

    def _restore_astroblema(self, room, state):
        site = state.get('astroblema')
        visible = bool(site and not site['claimed'] and self._astroblema_unlocked(state))
        eid = getattr(room, 'caravan_astroblema', None)
        room.caravan_astroblema = eid
        if eid is not None and (not visible or getattr(room, 'astroblema_generation', None)
                                != room.caravan_generation):
            room.npcs.pop(eid, None)
            room.broadcast(('lch', dict(lostUser=eid)))
            room.caravan_astroblema = eid = None
        if visible and eid is None:
            eid = self.rooms.ids.npc()
            room.caravan_astroblema = eid
            room.astroblema_generation = room.caravan_generation
            room.npcs[eid] = room_api.NPC(site['cell'], ASTROBLEMA, world.COMMONER)
            room.broadcast(('lch', dict(newUser=eid, pos=site['cell'], rtype=world.COMMONER)))
            for sess in list(room.players):
                room_api.send_npc_info_to(sess, eid)

    def astroblema_available(self, room, eid=None):
        if (getattr(room, 'caravans', None) is not self
                or getattr(room, 'caravan_astroblema', None) is None
                or (eid is not None and eid != room.caravan_astroblema)):
            return False
        row = self._read(room.caravan_cell)
        if row is None or row['generation'] != room.caravan_generation:
            return False
        if row['idle_until'] <= self.clock() and not room.players:
            return False
        state = _state(row)
        site = state.get('astroblema')
        return bool(site and not site['claimed'] and self._astroblema_unlocked(state))

    def astroblema_shards_allowed(self, room, eid, level):
        """Plan the reward under the quest lock; None denotes an unavailable site."""
        if not getattr(self.store.db, '_atomic_depth', 0):
            raise RuntimeError('Astroblema reward requires the quest transaction')
        if not self.astroblema_available(room, eid):
            return None
        row = self._read(room.caravan_cell, lock=True)
        if row is None or row['generation'] != room.caravan_generation:
            return None
        state = _state(row)
        site = state.get('astroblema')
        if not site or site['claimed'] or not self._astroblema_unlocked(state):
            return None
        chief = next(s for s in state['slots'] if s['type_id'] in placement.BASHI_TYPES)
        # A legacy, already dead chief has no contributor snapshot. Still apply
        # the collector cutoff, and never treat an explicit False as missing.
        return (site.get('shards_allowed', True)
                and mobs.loot_level_factor(mobs.stats(chief['type_id']).level - level) > 0)

    def claim_astroblema(self, room, eid):
        """Consume one shared site inside the quest's existing transaction."""
        if not getattr(self.store.db, '_atomic_depth', 0):
            raise RuntimeError('Astroblema claim requires the quest transaction')
        if not self.astroblema_available(room, eid):
            return False
        row = self._read(room.caravan_cell, lock=True)
        if row is None or row['generation'] != room.caravan_generation:
            return False
        state = _state(row)
        site = state.get('astroblema')
        if not site or site['claimed'] or not self._astroblema_unlocked(state):
            return False
        site['claimed'] = True
        changed = self.store.db.execute(
            'UPDATE caravan_encounters SET state_json=? '
            'WHERE cell=? AND generation=? AND state_json=?',
            (_dump(state), room.caravan_cell, room.caravan_generation, row['state_json']))
        return changed.rowcount == 1

    @staticmethod
    def _stop(room, mob):
        mob.target = None
        mob.walk = None
        mob.away = True
        if mob.aim is not None:
            mob.aim.cancel()
            mob.aim = None
        if getattr(room, 'motion', None) is not None:
            room.motion.forget(mob)

    def _discard_claimed(self, room, state):
        for eid, index in room.caravan_slots.items():
            if not state['slots'][index]['dead']:
                continue
            room.npcs.pop(eid, None)
            if room.combat is not None:
                mob = room.combat.mobs.get(eid)
                if mob is not None and mob.alive:
                    self._stop(room, mob)
                    mob.alive, mob.hp = False, 0

    def _group_slot(self, combat, mob):
        """The current native actor's slot, never a foreign or stale figure."""
        room = combat.room
        index = getattr(mob, 'caravan_slot', None)
        state = getattr(room, 'caravan_state', None)
        if (getattr(room, 'caravans', None) is not self
                or type(index) is not int or not isinstance(state, dict) or state.get('expired')
                or combat.mobs.get(getattr(mob, 'eid', None)) is not mob
                or getattr(mob, 'caravan_generation', None) != getattr(room, 'caravan_generation', None)
                or getattr(mob, 'caravan_cell', None) != getattr(room, 'caravan_cell', None)
                or getattr(room, 'caravan_slots', {}).get(mob.eid) != index):
            return None
        slots = state.get('slots', ())
        if not 0 <= index < len(slots):
            return None
        slot = slots[index]
        if (not isinstance(slot, dict) or slot.get('slot') != index
                or slot.get('type_id') != mob.type_id or slot.get('dead')
                or slot.get('camel') != getattr(mob, 'caravan_camel', None)
                or type(slot.get('group')) is not int or slot['group'] < 0):
            return None
        return slot

    def group_members(self, combat, mob):
        """Alive members of this actor's persisted group in this one room."""
        source = self._group_slot(combat, mob)
        if source is None or not mob.alive:
            return ()
        members = []
        for candidate in combat.mobs.values():
            slot = self._group_slot(combat, candidate)
            if (slot is not None and slot['group'] == source['group']
                    and candidate.alive and candidate.hp > 0 and not candidate.away):
                members.append(candidate)
        return tuple(sorted(members, key=lambda actor: actor.caravan_slot))

    def entry_guards(self, combat, fighter):
        candidates = [m for m in combat.mobs.values()
                      if self.is_guard(m) and m.alive and m.stats.can_attack]
        nearest = combat.nearest_guards(fighter, candidates, 2)
        if not nearest or nearest[0].type_id not in SLAVER_DAMAGE:
            return nearest
        # A first shot at either sentry should not wake a second escort.
        # An intentional attack on another group still provokes its members.
        group = self.group_members(combat, nearest[0])
        return combat.nearest_guards(fighter, [m for m in candidates if m in group], 2)

    def provoke_group(self, combat, mob, attacker, t):
        """A paid hostile action wakes only this camel's own escort."""
        import holdings                 # late: preserve native friendly-guard rules
        if (not attacker.is_player or not attacker.present(combat)
                or holdings.defender_friendly(combat, mob, attacker)):
            return 0
        provoked = 0
        for member in self.group_members(combat, mob):
            if member.caravan_camel:
                # Escort retaliation does not provoke the camel. Only direct
                # damage or a player within one hex activates its own defence.
                continue
            elif member.stats.can_attack and member.target is not attacker:
                combat.aggro(member, attacker, t, retaliation=True)
                provoked += int(member.target is attacker)
        return provoked

    def bind_combat(self, combat):
        import battle_balance
        room = combat.room
        for eid, index in getattr(room, 'caravan_slots', {}).items():
            slot = room.caravan_state['slots'][index]
            if slot['dead']:
                continue
            mob = combat.mobs.get(eid)
            if mob is None:
                mob = combat.mobs[eid] = mobs.Mob(eid, slot['type_id'], slot['cell'])
            if self.is_actor(mob):
                continue
            if mob.type_id in SLAVER_DAMAGE:
                profile = mobs.MobStats(mob.type_id, balanced=False)
                battle_balance.configure_mob(profile, damage_scale=SLAVER_DAMAGE[mob.type_id])
                mob.stats = profile
            mob.caravan_slot = index
            mob.caravan_generation = room.caravan_generation
            mob.caravan_cell = room.caravan_cell
            mob.caravan_camel = slot['camel']
            mob.proximity_aggro = False
            # Freeze a legacy live snapshot where it was saved, without a
            # teleport onto another actor that may now occupy its old home.
            mob.home = slot['cell'] if slot['camel'] else slot['home']
            mob.cell = slot['cell']
            # Saved encounters may predate a lower stamina maximum. Clamp
            # without refilling damage already taken or changing health.
            stamina = min(slot['sp'], mob.sp_max) if slot['camel'] else slot['sp']
            mob.hp, mob.sp, mob.ap = slot['hp'], stamina, slot['ap']
            mob.loot_level = slot.get('loot_level', 0)

    def _live_state(self, row, combat, *, strict=False, levels_only=False):
        state = _state(row)
        actors = {m.caravan_slot:m for m in combat.mobs.values() if self.is_actor(m)
                  and m.caravan_generation == row['generation']}
        for slot in state['slots']:
            mob = actors.get(slot['slot'])
            if slot['dead'] or mob is None:
                continue
            slot['loot_level'] = max(slot.get('loot_level', 0), mob.loot_level)
            if levels_only:
                continue
            if not mob.alive or mob.hp <= 0:
                if strict:
                    return None  # The loot transaction must settle this death first.
                continue
            slot.update(cell=mob.cell, hp=mob.hp, sp=mob.sp, ap=mob.ap)
        return state

    def checkpoint(self, combat, mob):
        """FIRST inside loot atomic; False means this slot may not drop again."""
        if not self.is_actor(mob):
            return True
        if not getattr(self.store.db, '_atomic_depth', 0):
            raise RuntimeError('Caravan loot claim requires the caller transaction')
        row = self._read(mob.caravan_cell, lock=True)
        if row is None or row['generation'] != mob.caravan_generation:
            return False
        state = _state(row)
        if state.get('expired'):
            return False
        index = mob.caravan_slot
        if not 0 <= index < len(state['slots']):
            return False
        slot = state['slots'][index]
        if slot['dead'] or slot['type_id'] != mob.type_id or mob.alive or mob.hp > 0:
            return False
        if row['state_json'] == combat.room.caravan_snapshot:
            state = self._live_state(row, combat)
            slot = state['slots'][index]
        slot.update(dead=True, hp=0, cell=mob.cell, sp=mob.sp, ap=mob.ap,
                    loot_level=max(slot.get('loot_level', 0), mob.loot_level))
        # A stale room may not have seen an earlier high-level contributor.
        mob.loot_level = slot['loot_level']
        site = state.get('astroblema')
        if site and mob.type_id in placement.BASHI_TYPES and self._astroblema_unlocked(state):
            # Commit the strongest-contributor decision with this sole chief's
            # death. A low-level collector cannot launder a grey kill.
            site['shards_allowed'] = (getattr(mob, 'loot_multiplier', 1) > 0
                and mobs.loot_level_factor(mob.stats.level - slot['loot_level']) > 0)
        ready = self.clock() + COOLDOWN if all(s['dead'] for s in state['slots']) else 0
        changed = self.store.db.execute(
            'UPDATE caravan_encounters SET state_json=?,ready_at=? '
            'WHERE cell=? AND generation=? AND state_json=?',
            (_dump(state), ready, mob.caravan_cell, mob.caravan_generation, row['state_json']))
        return changed.rowcount == 1

    def after_checkpoint(self, combat):
        # No precommit cache mutation: rollback/unknown commit can safely retry.
        if getattr(combat.room, 'caravans', None) is self:
            self.restore_room(combat.room)

    def recover_ground(self, combat, cell):
        """Re-publish durable loot without another creation or expiry reset."""
        combat.recover_ground(cell)

    def save_room(self, combat):
        room = combat.room
        if getattr(room, 'caravans', None) is not self:
            return True
        with storage.atomic(self.store.db):
            row = self._read(room.caravan_cell, lock=True)
            if row is None or row['generation'] != room.caravan_generation:
                return False
            if row['state_json'] != room.caravan_snapshot:
                # Refuse stale vitals while retaining monotonic contributor
                # levels before the last visitor leaves this local room.
                state = self._live_state(row, combat, levels_only=True)
                raw = _dump(state)
                if raw != row['state_json']:
                    self.store.db.execute(
                        'UPDATE caravan_encounters SET state_json=? '
                        'WHERE cell=? AND generation=? AND state_json=?',
                        (raw, room.caravan_cell, room.caravan_generation, row['state_json']))
                return False
            state = self._live_state(row, combat, strict=True)
            if state is None:
                return False
            changed = self.store.db.execute(
                'UPDATE caravan_encounters SET state_json=? '
                'WHERE cell=? AND generation=? AND state_json=?',
                (_dump(state), room.caravan_cell, room.caravan_generation, row['state_json']))
            if changed.rowcount != 1:
                return False
        self.after_checkpoint(combat)
        return True
