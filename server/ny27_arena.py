"""Private seasonal rooms. Combat, movement and player state stay in RoomCombat."""
import asyncio
import copy
from collections import Counter, deque
import logging
import time

import mobs
import new_year as ny
from ny27_bunker import BUNKER_IDS
import ny27_patrol as patrol
import ny27_rewards as rewards
import ny27_store as ledger
from protocol import Str
import rooms
import storage
import world
import travel

ARENA = 1449
# Review the next tier when level 19 opens. Never silently reuse the 15–18 rooms.
TIERS = ((6, 10, 1294, 1290, 2429, 31532, 'pistol'),
         (11, 14, 1287, 1286, 2431, 31465, 'smg'),
         (15, 18, 1284, 1283, 2433, 31279, 'assault_rifle'))
PRIVATE_LOCATIONS = {ARENA, *BUNKER_IDS, *(i for row in TIERS for i in row[2:4])}
OASIS = ny.SNOW_MAIDEN_OASIS
log = logging.getLogger('lava')
NAMES = {'santas': 8200101, 'guard': 8200102, 'frost': 8200103}


def gifts(store, cid, day):
    row = store.db.execute('SELECT amount FROM ny27_gifts WHERE char_id=? AND day=?',
                           (cid, day)).fetchone()
    return row['amount'] if row else 0


def turn_in(store, cid, level):
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return 'Персонаж недоступен.'
        error = turn_in_locked(store, cid, level, include_past=False)
        return error or 'Подарки сданы. Снежинки в рюкзаке.'


def turn_in_locked(store, cid, level, *, include_past):
    aid = ledger.account(store.db, cid)
    now = time.time()
    past = ledger.overdue_days(store, cid, now) if include_past else []
    day = past[0] if past else ledger.day_of(now)
    if gifts(store, cid, day) != 10:
        return 'Нужно 10 подарков за текущие сутки.'
    blocked = ledger.calendar_block(store.db, aid, day)
    if blocked:
        return blocked
    if not rewards.award(store, cid, level, 'santas', day):
        return 'Сдача закрыта.'
    if not past:
        store.db.execute('UPDATE ny27_gifts SET amount=-1 WHERE char_id=? AND day=?', (cid, day))
    rewards.sync_gifts_locked(store, cid, now)
    return None


def say(room, eid, line, red=False):
    room.broadcast(('lch', dict(ny_actor=eid, ny_line=Str(line),
                                ny_color=0xff0000 if red else 0xffffff)))


class Fight:
    def __init__(self, runtime, route, players, now):
        self.runtime, self.route = runtime, route
        self.day = ledger.day_of(now)
        self.levels = {s.char_id: s.skill_level() for s in players}
        self.private_drops = set()
        self.key = (ARENA, id(self))
        self.done = False
        self.contributors = Counter()
        self.fallen_members = set()
        self.fallen_offline_until = {}
        self.bunker_qualified = self.bunker_recipients = frozenset()
        self.bunker_won_at = None
        self.threat = deque()
        self.frost = patrol.Frost()
        self.next_choice = 0
        self.last_seen = None
        self.mob = None
        self.started = False
        self.timeout = None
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
            self.despawn(rc, self.mob)

    def despawn(self, rc, mob):
        if mob is self.mob:
            self.mob = None
        falling = self.route in ('bunker', 'santas') and mob.hp <= 0
        if falling:
            rc.retire_event_mob(mob)
        else:
            if mob.aim:
                mob.aim.cancel()
            mob.alive = False
            if getattr(rc.room, 'motion', None):
                rc.room.motion.forget(mob)
        rc.mobs.pop(mob.eid, None)
        rc.room.npcs.pop(mob.eid, None)
        if not falling:
            rc.room.broadcast(('lch', dict(lostUser=mob.eid)))
        rc.calm()

    def finish(self, room):
        if not room.players and room.combat and self.private_drops:
            rc = room.combat
            for cell, bag in list(rc.loot.items()):
                stale = self.private_drops.intersection(bag.until)
                if stale:
                    for uid in stale:
                        bag.until[uid] = 0
                    rc.expire_bag(cell)
        if not self.done:
            self.done = True
            if self.timeout:
                self.timeout.cancel()
            if self.route == 'frost':
                self.runtime.bot.finish(time.time())
            if room.combat:
                self.remove(room.combat)
            for s in list(room.players):
                if self.route == 'bunker':
                    s.answer('Штурм завершён. Чтобы вернуться на поляну, выйди через дверь или нажми «На глобальную карту».')
                    if s.char_id in self.bunker_recipients:
                        s.answer('Доступные награды можно забрать у Снегурочки.')
                elif self.route == 'santas':
                    s.answer('Испытание завершено. Выход на карту вернёт ко входу.')
                else:
                    s.answer('Испытание завершено. /нг выход')

    def reserve_bunker_reward_locked(self, store, cid):
        """Use the character and victory snapshot, including after a death respawn."""
        if not self.done or self.bunker_won_at is None or cid not in self.bunker_recipients:
            return False
        from ny27_bunker import BunkerRun
        return BunkerRun.from_roster(self.levels).reserve_reward_locked(
            store, cid, won_at=self.bunker_won_at)

    def complete_bunker(self, rc, won_at):
        # Defeat can move the player to the oasis before the winning hit.
        # Do not infer death from absence or from having used the return.
        present = {s.char_id for s in rc.room.players if not s.closed
                   and not s.resume_loading and getattr(s, '_bunker_deadline', None) is None
                   and s.ny_key == self.key and s.room is rc.room and not s.combat.dead}
        fallen_online = self.fallen_members.difference(self.fallen_offline_until)
        self.bunker_recipients = self.bunker_qualified.intersection(present | fallen_online)
        self.bunker_won_at = won_at
        self.finish(rc.room)
        return True

    def victory(self, rc, mob):
        if self.done or mob is not self.mob:
            return
        won_at = time.time()
        if not ny.enabled('quests', won_at):
            self.finish(rc.room)
            return
        if self.key[0] in BUNKER_IDS or getattr(getattr(rc.room, 'loc', None), 'id', None) in BUNKER_IDS:
            # Snapshot before despawn. Never award the legacy guard calendar day.
            from ny27_bunker import qualified_contributors
            if (not self.started or mob.hp > 0 or not hasattr(mob, 'barmaley_phase')
                    or rc.room.ny_fight is not self or self.runtime.rooms.rooms.get(self.key) is not rc.room
                    or rc.mobs.get(mob.eid) is not mob):
                return
            self.bunker_qualified = qualified_contributors(self, mob)
            if self.route == 'bunker' and len(rc.mobs) > 1:
                self.despawn(rc, mob)
                for player in rc.room.players:
                    player.answer('Бармалей повержен! Добейте его охрану.')
                return True
            return self.complete_bunker(rc, won_at)
        pool = self.mob.stats.hp_max + self.mob.stats.sp_max
        # A disconnect after contributing must not void earned credit.
        eligible = {cid for cid, amount in self.contributors.items() if 100 * amount >= pool}
        with storage.atomic(rc.store.db):
            for cid in sorted(eligible):
                rewards.award(rc.store, cid, self.levels[cid], self.route)
        for s in rc.room.players:
            if s.char_id in eligible:
                s.answer('Испытание пройдено. Награды — /нг приз и /нг подарок.')
            else:
                s.answer('Для награды нужен вклад от 1% запаса здоровья и выносливости босса.')
        self.finish(rc.room)
        return True

    def step(self, rc, t):
        import combat
        now = time.time()
        if self.done:
            return
        fighters = [f for f in rc.fighters() if f.present(rc) and not f.dead]
        if not ny.enabled('quests', now) or self.started and not fighters:
            self.finish(rc.room)
            return
        if not self.started:
            if len(fighters) < len(self.levels):
                return
            self.spawn(rc)
            self.started = True
            for s in rc.room.players:
                s.answer('Для награды наберите 1% от здоровья и выносливости босса уроном или лечением союзников.')
            if self.route == 'frost' and self.mob:
                say(rc.room, self.mob.eid, 'Поймали! Проверим вашу команду!')
        mob = self.mob
        if mob is None or mob.aim is not None:
            return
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
