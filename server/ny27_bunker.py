"""Server-side roster snapshot for the optional Barmaley encounter."""
from dataclasses import dataclass

RECONNECT_SECONDS = 300
MIN_LEVEL, MAX_LEVEL, MAX_GAP = 6, 18, 4
SOLO_REWARD = 70
REWARD_PERCENT = {1: SOLO_REWARD, 2: 100, 3: 110, 4: 120, 5: 125}
GUARD_HP_PERCENT = {1: 60, 2: 85, 3: 100, 4: 110, 5: 120}
BARMALEY_HP_FACTOR = 2
HP_PERCENT = {1: 60, 2: 100, 3: 150, 4: 200, 5: 250}
DAMAGE_PERCENT = {1: 65, 2: 100, 3: 110, 4: 120, 5: 125}
# Archived NY_ADMINBUNKER layouts. Level bands are specific to this season.
BUNKERS = (
    (6, 8, 970, 'Админпытошная (Вади-Хальфа)'),
    (9, 12, 971, 'Админпытошная (Абри)'),
    (13, 16, 969, 'Админпытошная (Донгола)'),
    (17, 18, 968, 'Админпытошная (Абу-Хамед)'),
)
BUNKER_IDS = frozenset(row[2] for row in BUNKERS)


def band(level):
    return next((row for row in BUNKERS if row[0] <= level <= row[1]), None)


def clearing_key(level):
    import new_year as ny
    row = band(level)
    return (ny.SNOW_MAIDEN_OASIS, row[2]) if row else ny.SNOW_MAIDEN_OASIS


# Maxibunker uses the same hex grid in all four level bands.
ALERT_RADIUS = 12
BOSS_CELL = (38, 118)
# Each row adds four rookies and two wolves for one additional participant.
POSTS = (
    (((7, 29), (13, 34), (17, 37), (27, 16), (34, 14), (40, 10),
      (46, 19), (50, 25), (30, 46), (34, 51), (10, 64), (17, 62),
      (40, 63), (47, 66), (15, 91), (19, 89), (49, 86), (56, 92)),
     ((24, 50), (52, 71), (32, 91), (26, 112), (33, 114), (43, 114))),
    (((11, 25), (43, 22), (22, 59), (51, 91)), ((35, 44), (39, 109))),
    (((29, 11), (13, 42), (54, 65), (22, 97)), ((16, 68), (48, 102))),
    (((20, 39), (35, 57), (10, 94), (40, 90)), ((52, 18), (30, 119))),
    (((23, 17), (20, 51), (43, 75), (53, 98)), ((12, 32), (31, 86))),
)
# Approach lanes by the tank building and the eastern wall.
RESERVES = ((29, 86), (59, 78))
# Visual resources only. Do not inherit the trader's or event bosses' NPC IDs.
ROLE_RESOURCES = {
    'rookie': 'mob-m18',
    'wolf': 'mob-m20',
    'barmaley': 'band_leader',
}
# Bunker-specific weapon selections. Rewards are handled separately.
ROOKIE_SMG = {
    970: 25341,  # Homemade SMG (standard mob visual)
    971: 25389,  # MP-40
    969: 25514,  # UMP
    968: 25540,  # Bizon PP-19
}
WOLF_RIFLE = {
    970: 4397,   # Standard mob assault rifle
    971: 25150,  # Homemade assault rifle
    969: 25185,  # AK-47
    968: 25319,  # FN F2000
}
# Ordinary MGs start at 16. Use the first tier for lower-level groups.
BARMALEY_MG = {16: 24989, 17: 25022, 18: 25055}  # RPD, FN M249, M60
# (health threshold, percent of max HP restored), in use order.
BARMALEY_MEDKITS = {
    970: ((60, 10),),
    971: ((60, 15),),
    969: ((60, 10), (30, 10)),
    968: ((60, 15), (30, 15)),
}
BARMALEY_HEAL_DELAY = 30
WOLF_ARMOR_MULTIPLIER = 1.15
CLOSING_NOTICE = ('Новые походы закрыты. Завершите бой до 00:00 МСК. '
                  'В полночь все участники покинут бункер.')


def entry_open(now):
    import new_year as ny
    return ny.enabled('quests', now) and now < ny.BUNKER_LAST_ENTRY


def guard_positions(loc, size, players, occupied=(), *, reserve=None):
    """Keep authored posts fixed. Move blocked posts to the nearest free hex."""
    from progression import hex_neighbours
    import travel

    if loc.id not in BUNKER_IDS or size not in REWARD_PERCENT:
        raise ValueError('Unexpected bunker or party size')
    width, height = loc.width, loc.height
    if reserve is None:
        posts = [(role, point) for row in POSTS[:size]
                 for role, points in zip(('rookie', 'wolf'), row) for point in points]
        posts.append(('barmaley', BOSS_CELL))
    else:
        posts = [('wolf' if i == size else 'rookie', RESERVES[(reserve + i) % len(RESERVES)])
                 for i in range(size + 1)]
    anchors = [y * width + x for _, (x, y) in posts]
    exits = travel.exit_sides(loc)
    blocked = set(loc.entries).union(exits, occupied)
    for player in players:
        blocked.add(player)
        blocked.update(hex_neighbours(player, width, height))
    positions = []
    for cell in anchors:
        if cell in blocked or cell in loc.obstacles:
            positions.append(None)
        else:
            positions.append(cell)
            blocked.add(cell)
    for i, cell in enumerate(positions):
        if cell is not None:
            continue
        queue = [anchors[i]]
        seen = set(queue)
        for candidate in queue:
            if candidate not in blocked and candidate not in loc.obstacles:
                positions[i] = candidate
                blocked.add(candidate)
                break
            for n in hex_neighbours(candidate, width, height):
                if n not in seen and n not in loc.obstacles and n not in exits:
                    seen.add(n)
                    queue.append(n)
        else:
            return None
    return tuple((role, cell) for (role, _), cell in zip(posts, positions))


def prepare_guard(run, mob, role):
    """Equip a new bunker guard before combat, keeping global mob stats untouched."""
    from copy import copy
    import battle_balance

    weapon = {'rookie': run.rookie_weapon, 'wolf': run.wolf_weapon,
              'barmaley': run.barmaley_weapon}[role]
    if hasattr(mob, 'bunker_medkit'):
        return
    st = copy(mob.stats)
    st.melee_only, st.ranged = False, True
    scale = 1
    if role == 'barmaley':
        import mobs
        highest, _ = run.difficulty
        first = min(BARMALEY_MG)
        if highest < first:
            scale = mobs.LEVELS[str(highest)]['dmg_max'] / mobs.LEVELS[str(first)]['dmg_max']
    # Apply once before rounding each firing mode. Armour depends on role only.
    scale *= run.damage_percent / 100
    battle_balance.equip_selected_weapon(st, scale, weapon['weapon_class'], weapon['weapon_type_id'])
    if role == 'wolf':
        st.armor *= WOLF_ARMOR_MULTIPLIER
    if len(run.members) == 1:
        st.sp_max = max(1, (st.sp_max * run.hp_percent + 50) // 100)
        mob.sp = min(mob.sp, st.sp_max)
    percent = run.hp_percent if role == 'barmaley' else run.guard_hp_percent
    if percent != 100 or role == 'barmaley':
        # Keep any existing damage. Repeated preparation exits above.
        old_max = st.hp_max
        st.hp_max = (old_max * percent + 50) // 100
        if role == 'barmaley':
            st.hp_max *= BARMALEY_HP_FACTOR
        if mob.hp > 0:
            mob.hp = max(1, mob.hp + st.hp_max - old_max)
    mob.stats = st
    mob.bunker_medkit = role == 'wolf'
    if role == 'barmaley':
        # This encounter keeps lost HP even when the party briefly disengages.
        mob.no_passive_hp_recovery = True
        mob.barmaley_medkits = BARMALEY_MEDKITS[run.bunker[0]]
        mob.barmaley_heal_at = 0
        mob.barmaley_phase = False


def record_contribution(fight, fighter, amount, now, *, patient=None):
    """Called for actual losses of the boss or effective healing of a teammate."""
    boss = fight.mob
    room = fighter.sess.room
    if (amount <= 0 or not fight.started or fight.done or not boss
            or not hasattr(boss, 'barmaley_phase') or not boss.alive or boss.hp <= 0
            or room is None or room.ny_fight is not fight
            or fight.runtime.rooms.rooms.get(fight.key) is not room
            or room.combat.mobs.get(boss.eid) is not boss):
        return
    for actor in (fighter,) if patient is None else (fighter, patient):
        sess = actor.sess
        if (sess not in room.players or sess.room is not room or sess.ny_key != fight.key
                or sess.char_id not in fight.levels or sess.combat is not actor or actor.dead):
            return
    if patient is not None and patient.sess.char_id == fighter.sess.char_id:
        return
    fight.record(fighter, amount, now)


def qualified_contributors(fight, boss):
    """Contribution gate only. Daily limits and presence are separate checks."""
    if (not fight.started or boss is not fight.mob or not hasattr(boss, 'barmaley_phase')):
        return frozenset()
    pool = boss.stats.hp_max + boss.stats.sp_max
    return frozenset(cid for cid in fight.levels
                     if 0 < pool <= 100 * fight.contributors.get(cid, 0))


def can_resume(sess, rooms):
    """Reuse a single existing body, never recreate the encounter by map ID."""
    import new_year as ny
    room = sess.room
    fight = getattr(room, 'ny_fight', None)
    return bool(fight and fight.started and not fight.done
                and sess.ny_key == fight.key and rooms.rooms.get(fight.key) is room
                and room.loc.id == sess.loc.id and room.loc.id in BUNKER_IDS
                and sess in room.players and sess.char_id in fight.levels
                and not sess.combat.dead and ny.enabled('quests'))


def fallen_connection(sess, *, loaded=False):
    """Preserve the original reconnect deadline even if the body dies offline."""
    ref = getattr(sess, 'bunker_death', None)
    room = ref() if ref else None
    fight = getattr(room, 'ny_fight', None)
    if not fight or fight.done or sess.char_id not in fight.fallen_members:
        return
    import asyncio
    now = asyncio.get_running_loop().time()
    deadlines = fight.fallen_offline_until
    if not loaded:
        deadline = getattr(sess, '_bunker_deadline', None)
        deadlines.setdefault(sess.char_id, deadline if deadline is not None else now + RECONNECT_SECONDS)
    elif (not sess.closed and not sess.resume_loading and sess.char_id in deadlines
          and now < deadlines[sess.char_id] and fight.runtime.rooms.rooms.get(fight.key) is room):
        del deadlines[sess.char_id]


def remember_return(room, sess):
    """A door exit grants a route back, never fallen-player reward eligibility."""
    from weakref import ref, WeakValueDictionary
    fight = getattr(room, 'ny_fight', None)
    if (room.loc.id not in BUNKER_IDS or not fight or not fight.started or fight.done
            or sess not in room.players or sess.char_id not in fight.levels):
        return None
    sess.bunker_death = ref(room)
    manager = fight.runtime.rooms
    if not hasattr(manager, 'bunker_fallen'):
        manager.bunker_fallen = WeakValueDictionary()
    manager.bunker_fallen[sess.char_id] = room
    return fight


def note_death(rc, sess):
    fight = remember_return(rc.room, sess)
    if fight:
        fight.fallen_members.add(sess.char_id)
        if sess.closed or sess.resume_loading or getattr(sess, '_bunker_deadline', None) is not None:
            fallen_connection(sess)


def restore_death(manager, cid):
    from weakref import ref
    room = getattr(manager, 'bunker_fallen', {}).get(cid)
    fight = getattr(room, 'ny_fight', None)
    if (fight and not fight.done and manager.rooms.get(fight.key) is room
            and cid in fight.levels):
        return ref(room)
    return None


def return_room(sess):
    import new_year as ny
    ref = getattr(sess, 'bunker_death', None)
    room = ref() if ref else None
    fight = getattr(room, 'ny_fight', None)
    if (not fight or fight.done or not fight.started or sess.closed or sess.combat.dead
            or sess.char_id not in fight.levels or not ny.enabled('quests')
            or fight.runtime.rooms.rooms.get(fight.key) is not room
            or sess.char_id in fight.fallen_offline_until
            or sess.char_id in getattr(room, 'bunker_returned', ())):
        return None
    if not any(other.char_id != sess.char_id and other.char_id in fight.levels
               and not other.closed and not other.combat.dead for other in room.players):
        return None
    return room


def finish_if_defeated(rc):
    """Only the current encounter may close when its last fighter dies."""
    fight = getattr(rc.room, 'ny_fight', None)
    if (fight and not fight.done and rc.room.loc.id in BUNKER_IDS
            and not any(not f.dead for f in rc.fighters())):
        fight.finish(rc.room)


def enter_barmaley_phase(rc, mob):
    """Latch before healing so crossing 30% twice cannot stack the bonus."""
    if (getattr(mob, 'barmaley_phase', None) is not False
            or not mob.alive or mob.hp <= 0 or mob.hp * 10 > mob.hp_max * 3
            or rc.mobs.get(mob.eid) is not mob):
        return
    import ny27_arena
    mob.barmaley_phase = True
    ny27_arena.say(rc.room, mob.eid, 'На абордаж, канальи!', red=True)


def try_bunker_medkit(rc, mob, now):
    """Use one personal charge per action, even after crossing both thresholds."""
    enter_barmaley_phase(rc, mob)
    kits = getattr(mob, 'barmaley_medkits', ())
    if kits:
        if now < mob.barmaley_heal_at:
            return False
        threshold, percent = kits[0]
    elif getattr(mob, 'bunker_medkit', False):
        threshold, percent = 50, 15
    else:
        return False
    if (not mob.alive or mob.hp <= 0 or mob.hp * 100 > mob.hp_max * threshold
            or mob.ap < 10 or mob.aim is not None or now < mob.busy_until
            or rc.mobs.get(mob.eid) is not mob):
        return False
    if kits:
        mob.barmaley_medkits = kits[1:]
        mob.barmaley_heal_at = now + BARMALEY_HEAL_DELAY
    else:
        mob.bunker_medkit = False
    mob.ap -= 10
    mob.hp += mob.hp_max * percent // 100
    mob.busy_until = now + 1
    rc.push_vitals(mob)
    return True


TICKET_WINS = (5, 10, 15)
MILESTONES = (1, 3, *TICKET_WINS)
SNOWFLAKES_PER_WIN = 2
THIRD_WIN_ROUNDS = 50
THIRD_WIN_MEDKITS = 5
AFRO_BY_LEVEL = ((6, 8, 15_000), (9, 12, 30_000), (13, 16, 55_000), (17, 18, 80_000))


@dataclass(frozen=True)
class BunkerAmmo:
    type_id: int
    rounds: int
    name: str


def bunker_afro(level, percent):
    base = next(value for lo, hi, value in AFRO_BY_LEVEL if lo <= level <= hi)
    return base * percent // 100


def bunker_ammo(level):
    if not MIN_LEVEL <= level <= MAX_LEVEL:
        raise ValueError('Invalid bunker level')
    if level <= 8:
        return BunkerAmmo(6156, 15, '12-й калибр ЭК')
    if level <= 12:
        return BunkerAmmo(6152, 20, '9 мм НАТО ЭК')
    if level <= 16:
        return BunkerAmmo(6158, 20, '7,62×39 мм ЭК')
    if level == 17:
        return BunkerAmmo(6157, 25, '5,56×45 мм НАТО ЭК')
    return BunkerAmmo(6155, 25, '7,62×51 мм НАТО ЭК')


def victories(db, aid):
    return db.execute(
        "SELECT COUNT(*) AS victories FROM ny27_rewards "
        "WHERE account_id=? AND substr(reward,1,9)='barmaley_'", (aid,)
    ).fetchone()['victories']


@dataclass(frozen=True)
class BunkerReward:
    """One credited victory always includes the basic supplies."""
    victory: int
    level: int
    reward_percent: int

    @property
    def afro(self):
        return bunker_afro(self.level, self.reward_percent)

    @property
    def ammo(self):
        ammo = bunker_ammo(self.level)
        if self.reward_percent == SOLO_REWARD:
            return BunkerAmmo(ammo.type_id, ammo.rounds * SOLO_REWARD // 100, ammo.name)
        return ammo

    @property
    def base_supplies(self):
        # Standard merchant items, in individual units rather than shop packs.
        medkit = next(tid for cap, tid in ((7, 6074), (11, 6075), (15, 6076), (18, 6077))
                      if self.level <= cap)
        ammo = self.ammo
        kits = 2 if self.reward_percent == SOLO_REWARD else 3
        return ((ammo.type_id, ammo.rounds), (medkit, kits))

    @property
    def bonus(self):
        if self.victory == 3:
            ammo, med = self.base_supplies
            return ((ammo[0], THIRD_WIN_ROUNDS), (med[0], THIRD_WIN_MEDKITS))
        if self.victory in TICKET_WINS:
            from ny27_rewards import gold_ticket
            ticket = gold_ticket(self.level)
            if ticket is None:
                raise ValueError('Missing gold lottery for bunker entry level')
            return ((ticket, 1),)
        return ()

    @property
    def supplies(self):
        # Combined budget across the main quest and the separate milestone.
        amounts = dict(self.base_supplies)
        for tid, count in self.bonus:
            amounts[tid] = amounts.get(tid, 0) + count
        return tuple(amounts.items())

    @property
    def includes_snowflakes(self):
        return 1 <= self.victory <= MILESTONES[-1]

    @property
    def snowflakes(self):
        return SNOWFLAKES_PER_WIN if self.includes_snowflakes else 0

    @property
    def vaccine_id(self):
        import new_year as ny
        return ny.BARMALEY_VACCINE if self.victory == 1 else None

    @property
    def milestone(self):
        return self.victory if self.victory in MILESTONES else None


@dataclass(frozen=True)
class BunkerRun:
    """Only confirmed participants, with character IDs and levels read by the server."""
    members: tuple[tuple[int, int], ...]

    @classmethod
    def from_roster(cls, levels_by_character):
        members = tuple(sorted(levels_by_character.items()))
        if len(members) not in REWARD_PERCENT:
            raise ValueError(f'Для похода нужно от {min(REWARD_PERCENT)} до {max(REWARD_PERCENT)} игроков.')
        levels = [level for _, level in members]
        low, high = min(levels), max(levels)
        if low < MIN_LEVEL or high > MAX_LEVEL:
            raise ValueError(f'В бункер допускаются персонажи {MIN_LEVEL}–{MAX_LEVEL} уровней.')
        if high - low > MAX_GAP:
            raise ValueError(f'Разница уровней в отряде — {high - low}. Допустимо до {MAX_GAP}.')
        return cls(members)

    @property
    def difficulty(self):
        return max(level for _, level in self.members), len(self.members)

    @property
    def bunker(self):
        highest, _ = self.difficulty
        return next((location, title) for low, high, location, title in BUNKERS
                    if low <= highest <= high)

    @property
    def rookie_weapon(self):
        return {'weapon_class': 'smg', 'weapon_type_id': ROOKIE_SMG[self.bunker[0]]}

    @property
    def wolf_weapon(self):
        return {'weapon_class': 'assault_rifle', 'weapon_type_id': WOLF_RIFLE[self.bunker[0]]}

    @property
    def barmaley_weapon(self):
        highest, _ = self.difficulty
        gun = BARMALEY_MG[max(highest, min(BARMALEY_MG))]
        return {'weapon_class': 'machine_gun', 'weapon_type_id': gun}

    @property
    def hp_percent(self):
        return HP_PERCENT[len(self.members)]

    @property
    def guard_hp_percent(self):
        return GUARD_HP_PERCENT[len(self.members)]

    @property
    def damage_percent(self):
        return DAMAGE_PERCENT[len(self.members)]

    @property
    def reward_percent(self):
        return REWARD_PERCENT[len(self.members)]

    def personal_reward(self, cid):
        """Personal level and full multiplier, independent of the other recipients."""
        return dict(self.members)[cid], self.reward_percent

    def reserve_reward_locked(self, store, cid, *, won_at):
        """For eligible winners only. Use the same transaction for the personal payout.

        Capture won_at once per victory on the server. Retries must reuse it,
        even across midnight. Roll back if saving the entitlement fails.
        """
        import new_year as ny
        import ny27_store as ledger
        level, percent = self.personal_reward(cid)
        if not ny.enabled('quests', won_at):
            return False
        period = ledger.day_of(won_at)
        if not store.lock_quest_character(cid):
            return False
        aid = ledger.account(store.db, cid)
        if not ledger.grant_locked(store.db, aid, cid, f'barmaley_{period}', level):
            return False
        count = victories(store.db, aid)
        return BunkerReward(count, level, percent)

    def confirmation(self, cid, *, rewarded=False):
        highest, size = self.difficulty
        personal, percent = self.personal_reward(cid)
        description = (
            f'{self.bunker[1]}. В отряде {size} чел. Сложность похода рассчитана по уровню старшего участника ({highest}) с учётом размера отряда. '
            f'Здоровье охраны — {self.guard_hp_percent}%, Бармалея — {self.hp_percent * BARMALEY_HP_FACTOR}%. '
            f'Урон — {self.damage_percent}% от базового. Броня от численности не зависит. '
        )
        if size == 1:
            if rewarded:
                return 'Сегодня награда уже начислена. Сброс в 00:00 МСК.'
            return (f'{self.bunker[1]}. Одиночный поход. Здоровье охраны — {self.guard_hp_percent}%, Бармалея — {self.hp_percent * BARMALEY_HP_FACTOR}%. '
                    f'Урон — {self.damage_percent}%. {bunker_afro(personal, percent)} афро, '
                    f'патронов — {BunkerReward(0, personal, percent).ammo.rounds}, 2 аптечки. '
                    'За первую победу — сыворотка. За 3, 5, 10 и 15 побед загляни к Снегурочке.')
        if rewarded:
            return description + 'Сегодня награда уже начислена. Сброс в 00:00 МСК. Можно помочь отряду без повторной награды.'
        payout = BunkerReward(0, personal, percent)
        ammo = payout.ammo
        amount = f'{bunker_afro(personal, percent):,}'.replace(',', ' ')
        return description + (
            'Для награды набери 1% от суммы максимальных HP и SP Бармалея. '
            'В зачёт идут урон боссу и лечение союзников в бою с ним. Самолечение не учитывается. '
            'При победе отряда гибель не лишит тебя награды за вклад. '
            'После обрыва связи у тебя 5 минут на возврат. Успей войти до победы отряда, иначе награды не будет. '
            'Награда один раз в сутки на аккаунт. Сброс в 00:00 МСК. День определяется по времени победы. '
            f'Твоя личная награда за {personal}-й уровень не делится между участниками. '
            f'Афро — {percent}% от базовых начислений. Отдельной добычи с врагов нет. '
            f'{amount} афро с учётом размера отряда. '
            f'Патроны «{ammo.name}» — {ammo.rounds} шт. и {payout.base_supplies[1][1]} боевые аптечки (G) по уровню. '
            'Бонус отряда не распространяется на эти патроны, аптечки, квестовые предметы и снежинки. '
            f'За каждую из первых {MILESTONES[-1]} зачётных побед на аккаунт — по {SNOWFLAKES_PER_WIN} снежинки. '
            'Основные награды — за 1, 3, 5, 10 и 15-ю победы. '
            f'За 3-ю дополнительно — {THIRD_WIN_ROUNDS} патронов ЭК и {THIRD_WIN_MEDKITS} боевых аптечек (G) по уровню. '
            'За 5-ю, 10-ю и 15-ю победы аккаунта — по 1 билету Золотой лотереи по твоему уровню при входе. '
            'С 16-й победы до конца события за первую победу дня по-прежнему дают афро, аптечки и патроны.'
        )
