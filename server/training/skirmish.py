"""Local-only bounded PvP load: two disposable teams, one owned timer.

Actors use ordinary player combat and private stores. Clan badges identify
the teams visually; they confer no ownership or rewards in the live store.
"""
import asyncio
import logging

import combat
import mobs
from training.bot import LocalOpponent, turn


class Skirmish:
    def __init__(self, owner, pairs, minutes, *, levels=None):
        self.owner, self.room = owner, owner.room
        self.pairs, self.levels = pairs, levels
        self.deadline = combat.now() + minutes * 60
        self.closed, self.timer = False, None
        self.actors, self.pending = {}, {}
        owner.local_test_skirmish = self
        try:
            for index in range(pairs * 2):
                self.actors[index] = LocalOpponent(owner, index=index, controller=self)
            self.arm()
        except Exception:
            self.exit()
            raise

    def name(self, index):
        return 'Боец %s-%02d' % ('А' if index % 2 == 0 else 'Б', index // 2 + 1)

    def level(self, index):
        return self.levels[index // 2 % len(self.levels)] if self.levels else None

    def spawn_cell(self, index):
        if not self.levels:
            return self.owner.live_cell()
        loc = self.room.loc
        x = min(2, loc.width - 1) if index % 2 == 0 else max(0, loc.width - 3)
        y = (index // 2 + 1) * loc.height // (self.pairs + 1)
        return y * loc.width + x

    def affiliation(self, index):
        team = index % 2
        return (900000000 + self.owner.char_id % 1000000 * 2 + team,
                'Испытатели %s' % ('А' if team == 0 else 'Б'))

    def arm(self):
        if not self.closed:
            self.timer = asyncio.get_running_loop().call_later(combat.AI_TICK, self.step)

    def target(self, source):
        candidates = [b.enemy.combat for index, b in self.actors.items()
                      if index % 2 != source.index % 2 and not b.closed
                      and not b.enemy.combat.dead and b.enemy in self.room.players]
        return min(candidates, key=lambda actor: (
            mobs.hex_distance(source.enemy.pos, actor.cell, self.owner.loc.width), actor.eid),
            default=None)

    def died(self, actor):
        if not self.closed and self.actors.get(actor.index) is actor:
            self.pending.setdefault(actor.index, combat.now())

    def step(self):
        self.timer = None
        if (self.closed or self.owner.closed or self.owner.room is not self.room
                or self.owner.combat.dead or combat.now() >= self.deadline):
            self.exit()
            return
        try:
            now = combat.now()
            for index, actor in tuple(self.actors.items()):
                died = self.pending.get(index)
                if died is not None:
                    if now - died >= 2.5 and not actor.closed:
                        actor.exit()
                    if now - died >= 5:
                        # Reuse this slot's reserved player/item identities.
                        # Closing its private store bounds every repeated life.
                        self.actors[index] = LocalOpponent(self.owner, index=index, controller=self)
                        del self.pending[index]
                elif not actor.closed:
                    turn(actor)
            self.arm()
        except Exception:
            self.exit()
            raise

    def exit(self):
        if self.closed:
            return
        self.closed = True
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
