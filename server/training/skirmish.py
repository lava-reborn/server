"""Local-only bounded PvP load: two disposable teams, one owned timer.

Actors use ordinary player combat and private stores. Clan badges identify
the teams visually; they confer no ownership or rewards in the live store.
"""
import asyncio
import copy
import logging
import time
import uuid

import accounts
import combat
import mobs
import storage
from training.bot import LocalOpponent, copied_equipment, turn

# A single path search can take several milliseconds. Finish the current
# decision, then let the socket loop run before starting another expensive one.
LOAD_SLICE = 0.008
# Space out initial pairs so Flash can build models between introductions.
# Only the local load generator waits, never the player or live combat.
LOAD_PAIR_INTERVAL = 0.050


class Skirmish:
    def __init__(self, owner, pairs, minutes, *, levels=None, endurance=False):
        self.owner, self.room = owner, owner.room
        self.endurance = endurance
        self.owner_id = owner.char_id
        if endurance:
            self.loot_tag = 'test-load-' + uuid.uuid4().hex
            self.character = copy.deepcopy(owner.character())
            self.equipment = copied_equipment(owner)
            if not hasattr(self.room, '_load_matches'):
                self.room._load_matches = set()
            self.room._load_matches.add(self)
        self.pairs, self.levels = pairs, levels
        self.reserved_slots = pairs * 2
        self.deadline = combat.now() + minutes * 60
        self.closed, self.timer = False, None
        self.actors, self.pending = {}, {}
        self._empty_store = None
        self._next_turn = 0
        owner.local_test_skirmish = self
        try:
            if endurance:
                self._empty_store = accounts.Store.temporary()
            self._spawn_batch()
        except Exception:
            self.exit()
            raise

    def _spawn_batch(self):
        # Yield between pairs. Start AI only once both teams are complete.
        start = len(self.actors)
        stop = min(start + 2, self.reserved_slots) if self.endurance else self.reserved_slots
        for index in range(start, stop):
            self.actors[index] = LocalOpponent(self.owner, index=index, controller=self)
        self.arm(LOAD_PAIR_INTERVAL if stop < self.reserved_slots else None)

    def new_load_store(self):
        # Migrate once per match. Never copy a player or a previous bot's state.
        db = storage.SqliteDB(':memory:')
        try:
            self._empty_store.db.raw.backup(db.raw)
            return accounts.Store(db=db)
        except Exception:
            db.close()
            raise

    def name(self, index):
        return 'Боец %s-%02d' % ('А' if index % 2 == 0 else 'Б', index // 2 + 1)

    def level(self, index):
        return self.levels[index // 2 % len(self.levels)] if self.levels else None

    def spawn_cell(self, index):
        if not self.levels and not self.endurance:
            return self.owner.live_cell()
        loc = self.room.loc
        x = min(2, loc.width - 1) if index % 2 == 0 else max(0, loc.width - 3)
        y = (index // 2 + 1) * loc.height // (self.pairs + 1)
        return y * loc.width + x

    def affiliation(self, index):
        team = index % 2
        return (900000000 + self.owner.char_id % 1000000 * 2 + team,
                'Испытатели %s' % ('А' if team == 0 else 'Б'))

    def arm(self, delay=None):
        if not self.closed:
            self.timer = asyncio.get_running_loop().call_later(
                combat.AI_TICK if delay is None else delay, self.step)

    def target(self, source):
        if self.endurance and self.owner.room is self.room and not self.owner.combat.dead:
            # Native duels are established by a real hostile action, including
            # a miss, and are cleared on death/leave. Idle observers stay neutral.
            duel = source.enemy.combat.duels.get(self.owner.combat)
            if duel is not None and combat.now() - duel < 8 and self.owner in self.room.players:
                return self.owner.combat
        candidates = [b.enemy.combat for index, b in self.actors.items()
                      if index % 2 != source.index % 2 and not b.closed
                      and not b.enemy.combat.dead and b.enemy in self.room.players]
        return min(candidates, key=lambda actor: (
            mobs.hex_distance(source.enemy.pos, actor.cell, self.room.loc.width), actor.eid),
            default=None)

    def died(self, actor):
        if self.closed or self.actors.get(actor.index) is not actor or actor.index in self.pending:
            return
        self.pending[actor.index] = combat.now()
        if self.endurance and actor.enemy.combat.dead:
            from training import load_profile
            try:
                load_profile.drop_pack(self.room.combat, actor.enemy, self.loot_tag)
            except Exception:
                logging.exception('Local load bot backpack drop failed')

    def step(self):
        self.timer = None
        if (self.closed or self.owner.closed or self.owner.char_id != self.owner_id
                or not self.endurance and (self.owner.room is not self.room or self.owner.combat.dead)
                or combat.now() >= self.deadline):
            self.exit()
            return
        try:
            if len(self.actors) < self.reserved_slots:
                self._spawn_batch()
                return
            now = combat.now()
            # A load bot owns a full private SQLite profile. Rebuild only one
            # per callback; extra wakeups must not accelerate surviving bots.
            can_turn = not self.endurance or now >= getattr(self, '_turn_due', now)
            resume = self._next_turn
            cutoff = time.perf_counter() + LOAD_SLICE if self.endurance else None
            deferred = None
            rebuilt = more = False
            for index, actor in tuple(self.actors.items()):
                died = self.pending.get(index)
                if died is not None:
                    if now - died >= 2.5 and not actor.closed:
                        actor.exit()
                    if now - died >= 5:
                        if self.endurance and rebuilt:
                            more = True
                            continue
                        rebuilt = True
                        # Reuse this slot's reserved player/item identities.
                        # Closing its private store bounds every repeated life.
                        self.actors[index] = LocalOpponent(self.owner, index=index, controller=self)
                        del self.pending[index]
                elif can_turn and index >= resume and deferred is None and not actor.closed:
                    if cutoff is not None and index > resume and time.perf_counter() >= cutoff:
                        deferred = index
                    else:
                        turn(actor)
            if deferred is not None:
                self._next_turn = deferred
                self.arm(0)
                return
            self._next_turn = 0
            if self.endurance and (more or not can_turn):
                if can_turn:
                    self._turn_due = combat.now() + combat.AI_TICK
                # A zero-delay timer yields to the next loop iteration without
                # paying the platform's minimum sleep once per player.
                self.arm(0 if more else max(0, self._turn_due - combat.now()))
            else:
                self.arm()
        except Exception:
            self.exit()
            raise

    def exit(self):
        if self.closed:
            return
        self.closed = True
        if self.endurance:
            self.room._load_matches.discard(self)
            self.equipment = self.character = None
            from training import load_profile
            try:
                load_profile.clear_packs(self.room.combat, self.loot_tag)
            except Exception:
                logging.exception('Local load bot loot cleanup failed')
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        for actor in tuple(self.actors.values()):
            try:
                actor.exit()
            except Exception:
                # One failed cleanup must not strand the other private actors.
                logging.exception('Local skirmish actor cleanup failed')
        self.actors.clear()
        self.pending.clear()
        if getattr(self.owner, 'local_test_skirmish', None) is self:
            self.owner.local_test_skirmish = None
        if self._empty_store is not None:
            self._empty_store.close()
            self._empty_store = None
