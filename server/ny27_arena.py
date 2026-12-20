"""Private seasonal rooms. Combat, movement and player state stay in RoomCombat."""
import asyncio
import copy
from collections import Counter, deque
import logging
import time

import mobs
import new_year as ny
import ny27_patrol as patrol
import ny27_rewards as rewards
import ny27_store as ledger
from protocol import Str
import rooms
import storage
import world
import travel

ARENA = 1449
OASIS = 1448
log = logging.getLogger('lava')
NAMES = {'santas': 8200101, 'guard': 8200102, 'frost': 8200103}


def gifts(store, cid, day):
    row = store.db.execute('SELECT amount FROM ny27_gifts WHERE char_id=? AND day=?',
                           (cid, day)).fetchone()
    return row['amount'] if row else 0


def collect(store, cid, day):
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return 0
        now = time.time()
        if day != ledger.day_of(now) or not ny.enabled('quests', now):
            return 0
        current = gifts(store, cid, day)
        if current < 0 or current >= 10:
            return 0
        count = current + 1
        store.db.execute('INSERT INTO ny27_gifts(char_id,day,amount) VALUES(?,?,?)'
                         ' ON CONFLICT(char_id,day) DO UPDATE SET amount=excluded.amount',
                         (cid, day, count))
    return count


def turn_in(store, cid, level):
    day = ledger.day_of(time.time())
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid) or gifts(store, cid, day) != 10:
            return 'Нужно 10 подарков за текущие сутки.'
        if not rewards.award(store, cid, level, 'santas', day):
            return 'Сдача закрыта.'
        store.db.execute('UPDATE ny27_gifts SET amount=-1 WHERE char_id=? AND day=?', (cid, day))
    return 'Подарки сданы. Баланс — /нг коллекция. Награды — /нг приз.'


def say(room, eid, line, red=False):
    room.broadcast(('lch', dict(ny_actor=eid, ny_line=Str(line),
                                ny_color=0xff0000 if red else 0xffffff)))


class Fight:
    def __init__(self, runtime, route, players, now):
        self.runtime, self.route = runtime, route
        self.day = ledger.day_of(now)
        self.levels = {s.char_id: s.skill_level() for s in players}
        self.key = (ARENA, id(self))
        self.done = False
        self.contributors = Counter()
        self.threat = deque()
        self.frost = patrol.Frost()
        self.next_choice = 0
        self.last_seen = None
        self.mob = None
        self.started = False
        self.timeout = None
        self.next_spawn = 0
        self.zone = None

    def open(self, players):
        import combat
        room = self.runtime.rooms.get(self.key)
        room.ny_fight = self
        combat.room_combat(room, self.runtime.store)
        self.timeout = asyncio.get_running_loop().call_later(45, self.check_loaded, room)
        for i, sess in enumerate(players):
            sess.ny_key = self.key
            pos = 95 * room.loc.width + 22 + i
            if sess.on_map:
                x, y = sess.current_pos()
                sess.ny_origin = (travel.destination(int(x), int(y)), None, int(x), int(y))
                sess.meet(ARENA, pos, int(x), int(y))
            else:
                sess.ny_origin = (sess.loc.id, sess.live_cell(), sess.gx, sess.gy)
                sess.go_to(ARENA, pos=pos)

    def check_loaded(self, room):
        if not room.players:
            self.finish(room)
            self.runtime.rooms.rooms.pop(self.key, None)
        elif not self.started:
            self.finish(room)

    def spawn(self, rc):
        high, low = max(self.levels.values()), min(self.levels.values())
        solo = self.route == 'santas'
        kind = (2429 if high <= 10 else 2431 if high <= 14 else 2433)
        if self.route == 'guard':
            kind = 4907 if high <= 10 else 4921
        cell = 95 * rc.room.loc.width + 38
        occupied = {s.combat.cell for s in rc.room.players}
        cell = next((cell + j for j in range(8) if cell + j not in occupied and cell + j not in rc.room.loc.obstacles), None)
        if cell is None:
            return
        eid = self.runtime.rooms.ids.npc()
        mob = mobs.Mob(eid, kind, cell)
        # Never mutate the shared archived profile or use its regular boss loot.
        st = mob.stats = copy.copy(mob.stats)
        st.level, st.role, st.aggro = high, 'mob', 0
        st.can_attack = True
        st.moves, st.ranged, st.melee_only = True, False, True
        st.attack_time, st.attack_ap = .7, 8
        self.ceiling = 2 * (110 + 15 * low)
        st.dmg_min, st.dmg_max = int(self.ceiling * .07), int(self.ceiling * .14)
        if solo:
            pool = self.ceiling
            st.dmg_min, st.dmg_max = max(1, low), 2 * high
        else:
            pool = patrol.boss_pool(patrol.FOUR_DPS[high], len(self.levels))
        st.hp_max = mob.hp = pool * 2 // 5
        st.sp_max = mob.sp = pool - st.hp_max
        self.mob = mob
        self.last_seen = None
        self.next_choice = 0
        self.threat.clear()
        rc.mobs[eid] = mob
        rc.room.npcs[eid] = rooms.NPC(cell, kind, world.MOB)
        for s in list(rc.room.players):
            if rooms.send_to(s, 'lch', dict(newUser=eid, pos=cell, rtype=world.MOB)):
                rooms.send_npc_info_to(s, eid)

    def record(self, fighter, amount, now):
        cid = fighter.sess.char_id
        if self.mob and amount > 0 and cid in self.levels and not self.done:
            self.contributors[cid] += amount
            self.threat.append((now, cid, amount))

    def remove(self, rc):
        if self.mob:
            mob, self.mob = self.mob, None
            if mob.aim:
                mob.aim.cancel()
            mob.alive = False
            if getattr(rc.room, 'motion', None):
                rc.room.motion.forget(mob)
            rc.mobs.pop(mob.eid, None)
            rc.room.npcs.pop(mob.eid, None)
            rc.room.broadcast(('lch', dict(lostUser=mob.eid)))
            rc.calm()

    def finish(self, room):
        if not self.done:
            self.done = True
            if self.timeout:
                self.timeout.cancel()
            if self.route == 'frost':
                self.runtime.bot.finish(time.time())
            if room.combat:
                self.remove(room.combat)
            for s in list(room.players):
                s.answer('Испытание завершено. /нг выход')

    def victory(self, rc):
        if self.done or self.mob is None:
            return
        if not ny.enabled('quests'):
            self.finish(rc.room)
            return
        if self.route == 'santas':
            cid = next(iter(self.levels))
            count = collect(rc.store, cid, self.day)
            self.remove(rc)
            for s in rc.room.players:
                s.answer(f'Подарки {count}/10.' + (' Сдайте Снегурочке — /нг сдать.' if count == 10 else ''))
            if 0 < count < 10:
                self.next_spawn = time.monotonic() + 2
                return
        else:
            pool = self.mob.stats.hp_max + self.mob.stats.sp_max
            eligible = {s.char_id for s in rc.room.players
                        if not s.closed and 100 * self.contributors[s.char_id] >= pool}
            with storage.atomic(rc.store.db):
                for cid in sorted(eligible):
                    rewards.award(rc.store, cid, self.levels[cid], self.route)
            for s in rc.room.players:
                if s.char_id in eligible:
                    s.answer('Испытание пройдено. /нг приз — проверить награды.')
                else:
                    s.answer('Для награды нужен вклад от 1% запаса здоровья и выносливости босса.')
        self.finish(rc.room)

    def step(self, rc, t):
        import combat
        now = time.time()
        if self.done:
            return
        fighters = [f for f in rc.fighters() if f.present(rc) and not f.dead]
        if (not ny.enabled('quests', now) or self.started and not fighters
                or self.route == 'santas' and self.day != ledger.day_of(now)):
            self.finish(rc.room)
            return
        if not self.started:
            if len(fighters) < len(self.levels):
                return
            self.spawn(rc)
            self.started = True
            if self.route != 'santas':
                for s in rc.room.players:
                    s.answer('Для награды наберите 1% от здоровья и выносливости босса уроном или лечением союзников.')
            if self.route == 'frost' and self.mob:
                say(rc.room, self.mob.eid, 'Поймали! Проверим вашу команду!')
        mob = self.mob
        if mob is None:
            if time.monotonic() >= self.next_spawn:
                self.spawn(rc)
            return
        if mob.aim is not None:
            return
        if self.route != 'santas':
            pct = 100 * (mob.hp + mob.sp) / (mob.hp_max + mob.sp_max)
            # A wave may finish after the target moves. Never start it through a wall.
            if (self.frost.cast_at is None and self.frost.thresholds
                    and pct <= self.frost.thresholds[0]):
                focus = next((f for f in [mob.target, *fighters] if f in fighters
                              and combat.shot_wall(rc.room.loc, mob.cell, f.cell) is None), None)
                if focus is None:
                    self.choose_target(rc, fighters, mob, t)
                    return
                self.zone = focus.cell
            action, payload = self.frost.action(t, pct)
            if action == 'warn':
                say(rc.room, mob.eid, payload[1], True)
                for f in fighters:
                    if mobs.hex_distance(self.zone, f.cell, rc.room.loc.width) <= 2:
                        say(rc.room, f.eid, 'Выйди из зоны! Радиус 2', True)
                return
            if action == 'wait':
                return
            if action == 'wave':
                for f in fighters:
                    if (mobs.hex_distance(self.zone, f.cell, rc.room.loc.width) <= 2
                            and combat.shot_wall(rc.room.loc, self.zone, f.cell) is None):
                        damage = int(self.ceiling * payload)
                        sp = min(f.sp_now(), damage)
                        rc.room.broadcast(('caHit', dict(id=mob.eid, target=f.eid, dmg=damage-sp, sdmg=sp, crit=0)))
                        rc.hit_landed(mob, f)
                        killed = f.apply_damage(damage-sp, sp)
                        rc.push_vitals(f)
                        if killed:
                            rc.kill(f, mob)
                mob.next_attack = t + 1
                return
        self.choose_target(rc, fighters, mob, t)

    def choose_target(self, rc, fighters, mob, t):
        import combat
        if t >= self.next_choice or (mob.target is not None and mob.target not in fighters):
            self.next_choice = t + 3
            while self.threat and self.threat[0][0] < t - 10:
                self.threat.popleft()
            visible = {f: 0 for f in fighters if combat.shot_wall(rc.room.loc, mob.cell, f.cell) is None}
            by_id = {f.sess.char_id: f for f in visible}
            for _, cid, points in self.threat:
                if cid in by_id:
                    visible[by_id[cid]] += points
            chosen = patrol.target(mob.target, visible)
            if chosen is None:
                mob.target = None
                self.next_choice = t + 2
            elif chosen is not mob.target:
                rc.aggro(mob, chosen, t)
        if mob.target is not None:
            if t < mob.busy_until:
                return
            if combat.shot_wall(rc.room.loc, mob.cell, mob.target.cell) is None:
                self.last_seen = mob.target.cell
                mob.think(rc, t)
                return
            mob.target = None
            self.next_choice = t
        # Search the last visible hex, never follow a hidden player through cover.
        if self.last_seen is not None and t >= mob.busy_until:
            if mobs.hex_distance(mob.cell, self.last_seen, rc.room.loc.width) <= 1:
                self.last_seen = None
            else:
                rc.mob_walk(mob, lambda c: mobs.hex_distance(
                    c, self.last_seen, rc.room.loc.width) <= 1, t)
                mob.busy_until = max(mob.busy_until, t + 2)
