"""Personal NY_House floors. Slot numbers follow the archived XML, never transient entity IDs."""
import asyncio
import copy
import json
import secrets
from typing import NamedTuple
import time

import combat
import inventory
import items
import mobs
import movement
from protocol import BigUInt
import new_year as ny
import ny27_arena as arena
import ny27_store as ledger
import ny27_rewards as rewards
import storage
import world

CRYO = 3148
BLADE = 39765
FIRST = 0b1111
ALL = (1 << 10) - 1


# Private NY_House only. Percentages of the native stats for each map band.
# Level: courtyard pool, courtyard weapon, upstairs pool, upstairs weapon, Santa pool.
# Courtyard soldiers use ordinary PvE stamina pressure (including its damage
# factor). Upstairs soldiers keep plain ammunition alongside the boss.
FLOOR_BALANCE = {
    6:  (90, 51, 82, 50, 55),
    7:  (88, 46, 80, 49, 56),
    8:  (130, 80, 100, 66, 70),
    9:  (170, 93, 110, 85, 85),
    10: (185, 100, 120, 100, 100),
    11: (90, 35, 75, 28, 58),
    12: (120, 53, 85, 40, 70),
    13: (145, 60, 95, 45, 85),
    14: (240, 67, 115, 65, 100),
    15: (130, 33, 78, 28, 67),
    16: (135, 37, 90, 33, 77),
    17: (150, 47, 100, 40, 88),
    18: (168, 53, 112, 52, 100),
}


def tune_encounter(mob, level, upstairs, boss):
    yard_pool, yard_damage, floor_pool, floor_damage, boss_pool = FLOOR_BALANCE[level]
    st = mob.stats
    pool = boss_pool if boss else floor_pool if upstairs else yard_pool
    # The high-level Santa needs a larger health pool, not extra stamina.
    hp_pool = pool * 2 if boss and level >= 15 else pool
    st.hp_max = mob.hp = round(st.hp_max * hp_pool / 100)
    st.sp_max = mob.sp = round(st.sp_max * pool / 100)
    if boss:
        return
    damage = floor_damage if upstairs else yard_damage
    st.plain_weapon = upstairs
    st.prefer_optimal = True
    st.range = max(mode['opt_hi'] for mode in st.balanced_modes)
    # Mode dictionaries are shared by all mobs of this type, including camps.
    st.balanced_modes = [
        dict(mode, dmin=max(1, round(mode['dmin'] * damage / 100)),
             dmax=max(1, round(mode['dmax'] * damage / 100)))
        for mode in st.balanced_modes
    ]


def tier(level):
    return next((row for row in arena.TIERS if row[0] <= level <= row[1]), None)


FLOORS = frozenset(loc for band in arena.TIERS for loc in band[2:4])
# Right beside the sewer hatch (50, 118). Slots follow the original XML
# order so a returning player keeps the same collected gifts.
COURTYARD_ENTRY = 118 * 64 + 51
COURTYARD_GUARDS = ((55, 92), (43, 96), (38, 95), (54, 105))
# Only the two accessible clusters of XML outzones. The global door table
# guesses low-confidence links to other level bands from the filenames.
STAIRS = frozenset((5992, 5993, 6056, 6058, 6120, 6121,
                    6492, 6493, 6556, 6558, 6620, 6621))


def remaining_hint(fight, rc):
    if not fight.slots:
        return ''
    if len(fight.slots) == 1:
        last = rc.mobs.get(next(iter(fight.slots)))
        if last is not None:
            width = rc.room.loc.width
            return f' Последний противник на гексе {last.cell % width}, {last.cell // width}.'
    return f' На этаже осталось врагов: {len(fight.slots)}.'


def stairs_error(player, fight, now):
    import travel
    if (not isinstance(fight, Mansion) or fight.upstairs or fight.cid != player.char_id
            or player.ny_key != fight.key or player.room is not fight.runtime.rooms.rooms.get(fight.key)
            or player.room.loc.id != fight.key[0] or player not in player.room.players):
        return 'Переход недоступен.'
    cell = player.live_cell()
    if cell not in STAIRS or travel.side_at(player.loc, cell) != 'a':
        return 'Подойди к переходу на второй этаж.'
    store = fight.runtime.store
    if not fight.done or fight.slots or fight.cleared & FIRST != FIRST:
        return 'Сначала победи всю охрану первого этажа.' + remaining_hint(fight, player.room.combat)
    return entry_error(store, player, now)


def mission(store, cid):
    import ny27_quests as story
    return next((r for r in store.quests(cid) if r['type'] == story.DAILY_TURN), None)


def attempt_level(store, cid, fallback):
    task = mission(store, cid)
    return mission_level(task, fallback) if task else fallback


def mission_level(task, fallback):
    return json.loads(task['progress_json']).get('mansion_level', fallback)


def reset_attempt(store, sess):
    cid = sess.char_id
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            raise ValueError('Missing mansion owner')
        # Cancellation already removed the task. Death keeps it for a retry.
        task = mission(store, cid)
        if task:
            store.update_quest(task['q_id'], {'obj_num': [0]}, False)
        store.db.execute('DELETE FROM ny27_mansion WHERE char_id=?', (cid,))
        now = time.time()
        # Match turn_in_locked: the oldest unclaimed set belongs to this task.
        past = ledger.overdue_days(store, cid, now)
        day = past[0] if past else ledger.day_of(now)
        store.db.execute('DELETE FROM ny27_gifts WHERE char_id=? AND (amount BETWEEN 1 AND 9 '
                         'OR (day=? AND amount=10))', (cid, day))
        with rewards.item_updates(sess, store, (ny.STOLEN_GIFT,)):
            rewards.sync_gifts_locked(store, cid, now)


def entry_error(store, player, now):
    if not ny.enabled('quests', now) or now >= ny.LAST_ENTRY:
        return 'Вход в особняк закрыт.'
    task = mission(store, player.char_id)
    if not task:
        return 'Возьми у Деда Мороза задание «Похищенные подарки».'
    if not tier(mission_level(task, player.skill_level())):
        return 'Особняк доступен с 6-го по 18-й уровень.'
    day = ledger.day_of(now)
    blocked = ledger.calendar_block(store.db, player.account['id'], day)
    if blocked:
        return blocked
    if ledger.overdue_days(store, player.char_id, now) or not 0 <= arena.gifts(store, player.char_id, day) < 10:
        return 'Отнеси подарки Деду Морозу.'


def progress(store, cid, day):
    row = store.db.execute('SELECT cleared FROM ny27_mansion WHERE char_id=?', (cid,)).fetchone()
    if row:
        return row['cleared']
    # Preserve partial counts from the former sequential arena on upgrade.
    return (1 << max(0, arena.gifts(store, cid, day))) - 1


# The field encounters share models only. Gifts belong to the private floors.
# The soldier immediately follows the boss in each archived mansion band.
FIELD_ELVES = frozenset(row[4] + 1 for row in arena.TIERS)


class CampSanta(NamedTuple):
    level: int
    hp: int
    gun: int
    defense_source: int | None
    armor_override: int | None = None

    @property
    def armor(self):
        if self.armor_override is not None:
            return self.armor_override
        return mobs.stats(self.defense_source).armor


# Keyed by camp centre, never by the level of a passing player or patrol.
_PISTOL, _SMG, _RIFLE = (row[5] for row in arena.TIERS)
CAMP_SANTA_PROFILES = {
    80: CampSanta(2, 464, _PISTOL, 586),
    81: CampSanta(4, 500, _PISTOL, None, armor_override=35),
    84: CampSanta(6, 560, _PISTOL, None, armor_override=58),
    85: CampSanta(8, 640, _SMG, None, armor_override=80),
    88: CampSanta(10, 720, _SMG, 590),
    92: CampSanta(12, 840, _SMG, 591),
    93: CampSanta(14, 900, _RIFLE, 592),
    98: CampSanta(16, 1020, _RIFLE, 593),
    132: CampSanta(18, 1080, _RIFLE, 764),
    168: CampSanta(18, 1080, _RIFLE, 1024),
    263: CampSanta(18, 1279, _RIFLE, 1736),
}


# Camp level cap, then inclusive counts of opals, rubies and emeralds.
CAMP_SANTA_GEMS = (
    (5, ((2, 5), (2, 3), (2, 4))),
    (10, ((4, 8), (4, 9), (4, 7))),
    (14, ((8, 14), (8, 15), (8, 13))),
    (18, ((12, 19), (12, 20), (12, 20))),
)


def camp_santa_loot(camp_level, rng):
    """Use the camp's tier, independent of player level and loot multipliers."""
    if type(camp_level) is not int or not 1 <= camp_level <= 18:
        return ()
    limits = next(bounds for cap, bounds in CAMP_SANTA_GEMS if camp_level <= cap)
    loot = tuple((tid, rng.randint(lo, hi))
                 for tid, (lo, hi) in zip((6944, 6949, 6954), limits))
    # One complete pair per eligible corpse, regardless of party size or scanner.
    if ny.enabled('quests'):
        loot += tuple((tid, 1) for tid in ny.CAMP_TOYS)
    return loot


def claim_drop(store, cid, slot, now):
    # The pickup transaction moves the actual gift. Do not mint another copy.
    held = progress(store, cid, ledger.day_of(now))
    if credit(store, cid, held, slot, sync=False) is None:
        raise ValueError('Mansion gift no longer available')


def credit(store, cid, expected, slot, *, sync=True):
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return None
        now = time.time()
        if not ny.enabled('quests', now) or not 0 <= slot < 10:
            return None
        day = ledger.day_of(now)
        if ledger.calendar_block(store.db, ledger.account(store.db, cid), day):
            return None
        if not 0 <= arena.gifts(store, cid, day) < 10 or progress(store, cid, day) != expected:
            return None
        bit = 1 << slot
        if expected & bit:
            return None
        cleared = expected | bit
        store.db.execute('INSERT INTO ny27_gifts(char_id,day,amount) VALUES(?,?,?)'
                         ' ON CONFLICT(char_id,day) DO UPDATE SET amount=excluded.amount',
                         (cid, day, cleared.bit_count()))
        if cleared == ALL:
            store.db.execute('DELETE FROM ny27_mansion WHERE char_id=?', (cid,))
        else:
            store.db.execute('INSERT INTO ny27_mansion(char_id,cleared) VALUES(?,?)'
                             ' ON CONFLICT(char_id) DO UPDATE SET cleared=excluded.cleared',
                             (cid, cleared))
        if sync:
            rewards.sync_gifts_locked(store, cid, now)
        return cleared


def page_drop(rc, mob, cid, *, private=False):
    import ny27_quests as story
    store, now = rc.store, time.time()
    if not cid or not ny.enabled('quests', now) or not store.lock_quest_character(cid):
        return None
    task = next((r for r in store.quests(cid) if r['type'] == story.BOOK_BIND), None)
    if not task or task['complete']:
        return None
    aid = ledger.account(store.db, cid)
    if ledger.claimed(store.db, aid, ledger.book_day_key(True, now)):
        return None
    qid = task['q_id']
    held = {r['type_id'] for r in store.db.execute(
        'SELECT type_id FROM items WHERE char_id=? AND type_id BETWEEN ? AND ?',
        (cid, ny.BOOK_PAGES[0], ny.BOOK_PAGES[-1]))}
    # Avoid duplicates already waiting in the same encounter.
    reason = f'ny_story:{qid}' if private else f'ny_page:{qid}'
    held.update(r['type_id'] for r in store.db.execute(
        'SELECT i.type_id FROM ground g JOIN items i ON i.uniq=g.uniq '
        'WHERE g.drop_owner=? AND g.drop_reason=? AND g.loc=? AND g.expires_at>?',
        (cid, reason, rc.place[0], now)))
    missing = [tid for tid in ny.BOOK_PAGES if tid not in held]
    if not missing or (private and secrets.randbelow(2)):
        return None
    tid = secrets.choice(missing)
    row = store.create_item(combat.LOOT_OWNER, tid, **inventory.new_fields(tid))
    until = {row['uniq']: min(ny.EXPIRY, now + combat.LOOT_LIFETIME)}
    store.lay_down(until, rc.place, mob.cell, drop_owner=cid, drop_reason=reason)
    return row, until


class Mansion(arena.Fight):
    def __init__(self, runtime, player, now):
        super().__init__(runtime, 'santas', [player], now)
        self.cid = player.char_id
        self.account_id = player.account['id']
        store = runtime.store
        previous = getattr(player.room, 'ny_fight', None)
        with storage.atomic(store.db):
            if not store.lock_quest_character(self.cid):
                raise ValueError('Недоступно.')
            task = mission(store, self.cid)
            if not task:
                raise ValueError('Возьми задание у Деда Мороза.')
            self.qid = task['q_id']
            state = json.loads(task['progress_json'])
            self.level = state.setdefault('mansion_level', self.levels[self.cid])
            self.levels[self.cid] = self.level
            store.update_quest(self.qid, state, task['complete'])
        _, _, lower, upper, self.boss, self.gun, self.weapon_class = tier(self.level)
        self.cleared = progress(runtime.store, self.cid, self.day)
        self.missed_first = self.cleared & FIRST != FIRST
        if (isinstance(previous, Mansion) and previous.qid == self.qid and previous.done
                and not previous.upstairs and previous.cleared & FIRST == FIRST):
            self.cleared |= FIRST
        self.upstairs = self.cleared & FIRST == FIRST
        self.key = (upper if self.upstairs else lower, id(self))
        self.ceiling = 2 * (110 + 15 * self.level)
        self.slots = {}
        self.page_drops = {}  # serial -> page, scoped to this private floor
        self.phase_until = None
        self.healed = False
        self.next_cryo = 0
        self.blade_until = 0

    def open(self, players):
        player, = players
        room = self.runtime.rooms.get(self.key)
        room.ny_fight = self
        cells = [cell for cell, kind in room.loc.spawns if kind in (self.boss, self.boss+1)]
        if len(cells) != (6 if self.upstairs else 4):
            raise ValueError('Unexpected NY_House layout')
        for eid, npc in list(room.npcs.items()):
            if npc.root != world.MOB:
                continue
            slot = cells.index(npc.cell) + (4 if self.upstairs else 0)
            if self.cleared & (1 << slot):
                del room.npcs[eid]
            else:
                if not self.upstairs:
                    x, y = COURTYARD_GUARDS[slot]
                    room.npcs[eid] = npc._replace(cell=y * room.loc.width + x)
                self.slots[eid] = slot
        # A player can collect upstairs gifts before returning for a missed courtyard bag.
        floor = ALL ^ FIRST if self.upstairs else FIRST
        if len(self.slots) != (floor & ~self.cleared).bit_count():
            raise ValueError('Missing NY_House combatants')
        rc = combat.room_combat(room, self.runtime.store)
        for mob in rc.mobs.values():
            self.equip(mob)
        self.timeout = asyncio.get_running_loop().call_later(45, self.check_loaded, room)
        from ny27_quests import MANSION_TOWN
        if player.loc.id in (arena.OASIS, MANSION_TOWN):
            player.ny_origin = (player.loc.id, player.live_cell(), player.gx, player.gy)
        player.ny_key = self.key
        player.go_to(room.loc.id, pos=None if self.upstairs else COURTYARD_ENTRY)

    def equip(self, mob):
        st = mob.stats = copy.copy(mob.stats)
        st.level = self.level
        st.role = 'mob'
        st.armor = min(st.armor, self.level * 1.5)
        tune_encounter(mob, self.level, self.upstairs, mob.type_id == self.boss)
        if mob.type_id != self.boss:
            return
        self.mob = mob
        mob.on_burst = self.after_burst
        if hasattr(st, 'balanced_modes'):
            del st.balanced_modes
        self.set_boss_weapon(st, self.gun)
        st.aggro = 14
        st.ap_max = mob.ap = st.ap_max + 30
        self.base_crit = st.crit

    def _boss_room(self, rc):
        # A field Santa may share the same model, never the mansion abilities.
        return (self.upstairs and rc.room.loc.id == self.key[0]
                and getattr(rc.room, 'ny_fight', None) is self)

    def set_boss_weapon(self, st, weapon):
        st.weapon_type_id = weapon
        st.ranged = weapon != BLADE
        st.melee_only = not st.ranged
        st.weapon_class = {BLADE: 'knife', CRYO: 'pistol'}.get(weapon, self.weapon_class)
        st.shots = 3 if weapon == self.gun and self.weapon_class != 'pistol' else 1
        st.dmg_min, st.dmg_max = ((2*self.level, 4*self.level) if weapon == BLADE
                                  else (self.level, 2*self.level))
        if st.ranged:
            st.range = items.params_of(weapon)['end_opt_range'][0 if st.shots == 1 else 1]

    def switch(self, rc, weapon):
        if not self._boss_room(rc):
            return
        mob = self.mob
        if mob.stats.weapon_type_id == weapon:
            return
        self.set_boss_weapon(mob.stats, weapon)
        rc.room.broadcast(('ss_obj_move', dict(id=mob.eid, obj=BigUInt(mob.weapon_oid()),
                                               to=inventory.PRIMARY, **{'from': inventory.PRIMARY})))

    def after_burst(self, rc, target, landed, t):
        if not self.mob or self.mob.stats.weapon_type_id != CRYO or not self._boss_room(rc):
            return
        self.next_cryo = t + 45
        if landed and target.is_player and target.present(rc) and not target.immobilized():
            self.blade_until = target.cryo_until = t + 3
            movement.stop_immobilized(target)
            self.switch(rc, BLADE)
            self.mob.next_attack = t + .3
        else:
            self.switch(rc, self.gun)

    def boss_step(self, rc, t):
        if not self._boss_room(rc):
            return
        mob = self.mob
        if mob.hp * 2 <= mob.hp_max and self.phase_until is None:
            self.phase_until = t + 300
            mob.stats.crit = 50
            arena.say(rc.room, mob.eid, 'Дедушка добрый. Был.', True)
        if self.phase_until is not None and t >= self.phase_until:
            mob.stats.crit = self.base_crit
        if (not self.healed and mob.hp * 2 <= mob.hp_max and mob.ap >= 10
                and mob.aim is None and t >= mob.busy_until):
            self.healed = True
            mob.ap -= 10
            mob.hp += mob.hp_max * 15 // 100
            mob.busy_until = t + 1
            rc.push_vitals(mob)
            arena.say(rc.room, mob.eid, 'Перерыв на оливье!')
        if mob.aim is not None or t < mob.busy_until or t < self.blade_until:
            return
        target = mob.target
        close = (target and target.present(rc)
                 and mobs.hex_distance(mob.cell, target.cell, rc.room.loc.width) <= 5
                 and combat.shot_wall(rc.room.loc, mob.cell, target.cell) is None)
        self.switch(rc, CRYO if close and t >= self.next_cryo else self.gun)

    def step(self, rc, t):
        if self.done:
            return
        if not ny.enabled('quests'):
            self.finish(rc.room)
            return
        if not any(f.present(rc) and not f.dead for f in rc.fighters()):
            if self.started:
                self.finish(rc.room)
            return
        self.started = True
        if self.mob:
            self.boss_step(rc, t)
        for mob in list(rc.mobs.values()):
            mob.think(rc, t)

    def record(self, fighter, amount, now):
        # Solo targeting uses ordinary retaliation, without a group threat ledger.
        pass

    def remove(self, rc):
        for mob in list(rc.mobs.values()):
            self.despawn(rc, mob)

    def roll_page(self, rc, mob):
        if mob.type_id == self.boss:
            return None
        return page_drop(rc, mob, self.cid, private=True)

    def victory(self, rc, mob):
        if self.done or mob.eid not in self.slots:
            return
        slot = self.slots[mob.eid]
        now = time.time()
        with storage.atomic(rc.store.db):
            if not ny.enabled('quests', now) or not rc.store.lock_quest_character(self.cid):
                return
            task = mission(rc.store, self.cid)
            if not task or task['q_id'] != self.qid or task['complete']:
                return
            gift = rc.store.create_item(combat.LOOT_OWNER, ny.STOLEN_GIFT, **inventory.new_fields(ny.STOLEN_GIFT))
            until = {gift['uniq']: min(ny.EXPIRY, now + combat.LOOT_LIFETIME)}
            rc.store.lay_down(until, rc.place, mob.cell, drop_owner=self.cid,
                              drop_reason=f'ny_gift:{slot}:{self.qid}')
            drop = self.roll_page(rc, mob)
        self.cleared |= 1 << slot
        self.private_drops.add(gift['uniq'])
        del self.slots[mob.eid]
        self.despawn(rc, mob)
        if not self.slots:
            self.done = True
            self.timeout.cancel()
        rc.add_to_bag(mob.cell, [gift], until)
        if drop:
            row, until = drop
            self.private_drops.add(row['uniq'])
            self.page_drops[row['uniq']] = row['type_id']
            rc.add_to_bag(mob.cell, [row], until)
        if not self.done:
            for player in rc.room.players:
                player.answer(remaining_hint(self, rc).strip())
            return True

        # A defeated guard leaves a bag. Only a pickup counts towards the quest.
        if self.upstairs and self.missed_first:
            hint = 'Забери подарки из мешков. На первом этаже остались подарки.'
            short = 'Вернись через люк за подарками первого этажа.'
        elif self.cleared == ALL:
            hint = 'Забери подарки из мешков. Когда соберёшь все 10, вернись к Деду Морозу.'
            short = 'Проверь мешки и вернись к Деду Морозу.'
        else:
            hint = 'Забери подарки из мешков и поднимись на второй этаж. Оба перехода внизу карты.'
            short = 'Забери подарки и поднимись на второй этаж.'
        if any(u in self.page_drops for bag in rc.loot.values() for u in bag.uniqs):
            hint += ' В мешках остались страницы.'
        for player in rc.room.players:
            player.answer(hint + ' За пропущенными подарками можно вернуться через люк.')
            player.send('medicineNotice', message=short)
        return True
