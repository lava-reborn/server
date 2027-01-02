"""Timed combat effects shared by ordinary characters and private clones."""
import asyncio
from dataclasses import dataclass
from functools import lru_cache
import json
import logging
import math
import time
from pathlib import Path

import items
import new_year
import progression
import storage
import item_templates

log = logging.getLogger("lava")

FIRST = 90000
MAX_EFFECTS = 32
# Transient combat conditions project the existing authoritative deadline;
# they never become consumables, persistent buffs or character-stat bonuses.
CAMEL_SPIT_EFFECT = 200_001
BOSS_SWITCH_EFFECT = 200_002
BOSS_PARTICIPATION_EFFECT = 200_003
CRYO_EFFECT = 200_004
STATUS_EFFECTS = {
    CRYO_EFFECT: dict(name=8_200_004, text='Заморозка', deadline='cryo_until',
                      duration=3, immob=1, stun=0, res_icon=1),
    CAMEL_SPIT_EFFECT: dict(name=8_200_001, text='Плевок верблюда',
    deadline='immobile_until', duration=5, immob=1, stun=0, res_icon=1),
    BOSS_SWITCH_EFFECT: dict(name=8_200_002, text='Смена персонажа заблокирована',
    duration=180, immob=0, stun=0, res_icon=1),
    BOSS_PARTICIPATION_EFFECT: dict(name=8_200_003, text='Участие в бою с боссом ограничено',
    duration=180, immob=0, stun=0, res_icon=1)}


def strings():
    return {value['name']: value['text'] for value in STATUS_EFFECTS.values()}

PATH = Path(__file__).resolve().parents[1] / 'data/training_effects.json'
ARRAYS = {'attribs': 5, 'skills': 5, 'specs': 15}
SCALARS = ('hp', 'sp', 'od', 'cp', 'ce', 'armor')
# Ordinary articles only; event rewards and unidentified long variants stay out.
EXPERIENCE_UP = (3112, 3113, 3114, 3561)
EXPERIENCE_DOWN = (3201, 3202, 3203, 3205, 3206, 3207)
SCANNERS = (3789, 3826)
ONLINE_ONLY = EXPERIENCE_UP + EXPERIENCE_DOWN + SCANNERS + new_year.ONLINE
MAX_EXPERIENCE_MULTIPLIER = 1.7
MAX_TOTAL_EXPERIENCE_MULTIPLIER = 2.5

# Native effects/*.swf IDs shared by the item tooltip and the active panel.
HOLIDAY_ICONS = {
    'od': 1, 'drop': 2, 'cp': 3, 'xp': 4, 'hp': 5, 'sp': 9, 'anti_xp': 10,
    'ce': 12, 'str': 13, 'dex': 15, 'ice': 18, 'per': 21, 'int': 22, 'sta': 23,
}


@lru_cache(maxsize=1)
def definitions():
    raw = json.loads(PATH.read_text(encoding='utf-8'))['definitions']
    result = {}
    for key, value in raw.items():
        type_id = int(key)
        if not 0 < value['duration'] <= 86400 or not 0 <= value['interval'] <= value['duration']:
            raise ValueError('Invalid effect duration: ' + key)
        bonus = value['bonuses']
        if any(len(bonus[k]) != length for k, length in ARRAYS.items()):
            raise ValueError('Invalid effect array: ' + key)
        numbers = [x for key in ARRAYS for x in bonus[key]] + [bonus[key] for key in SCALARS]
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 <= x <= 10000 for x in numbers):
            raise ValueError('Invalid effect value: ' + str(type_id))
        result[type_id] = value
    for type_id in EXPERIENCE_UP + EXPERIENCE_DOWN + SCANNERS:
        row = items.wiki()[type_id]
        modifiers = {key: 1 + row.get(field, 0) / 100 for key, field in
                     (('mob_exp', 'exp_mobs_pct'), ('pl_exp', 'exp_players_pct'), ('mob_drop', 'loot_pct'))}
        if type_id in EXPERIENCE_UP:
            if any(not 1 < modifiers[key] <= MAX_EXPERIENCE_MULTIPLIER for key in ('mob_exp', 'pl_exp')):
                raise ValueError('Invalid experience booster: ' + str(type_id))
            family = 'experience_up'
        else:
            family = 'mob_drop' if type_id in SCANNERS else 'experience_down'
        result[type_id] = dict(duration=row['bonus_act_time'], interval=0, bonuses=zero(),
                               family=family, modifiers=modifiers, self_only=True)
    # Match the ordinary consumables to the same native artwork as their
    # seasonal equivalents. A generic AP icon is misleading for these.
    icons = {'max_health': 'hp', 'max_stamina': 'sp', 'action_points': 'od',
             'critical_probability': 'cp', 'critical_evade': 'ce',
             'experience_up': 'xp', 'experience_down': 'anti_xp', 'mob_drop': 'drop'}
    for value in result.values():
        stats = [key for key, amount in zip(new_year.ATTRIBUTES, value['bonuses']['attribs']) if amount]
        key = icons.get(value['family']) or (stats[0] if len(stats) == 1 else None)
        value['res_icon'] = HOLIDAY_ICONS[key] if key else 14
    return result


@lru_cache(maxsize=1)
def live_definitions():
    """Only gameplay includes seasonal doses. Ordinary vendors and training use definitions()."""
    result = definitions().copy()
    vaccine = zero()
    # Direct critical percentage points are applied at the final combat gate.
    vaccine.update(attribs=[10] * 5, hp=100, sp=100, armor=100)
    result[new_year.BARMALEY_VACCINE] = dict(duration=new_year.VACCINE_SECONDS, interval=0,
                                             family='barmaley_vaccine', bonuses=vaccine, res_icon=17,
                                             modifiers={}, self_only=True)
    for source, dose in new_year.DOSES.items():
        bonuses = zero()
        modifiers = {}
        if dose.stat == 'ice':
            bonuses.update(hp=dose.value, sp=70)
        elif dose.stat in new_year.ATTRIBUTES:
            bonuses['attribs'][new_year.ATTRIBUTES.index(dose.stat)] = dose.value
        elif dose.stat in ('xp', 'anti_xp'):
            modifiers = dict(mob_exp=1 + dose.value / 100, pl_exp=1 + dose.value / 100)
        elif dose.stat == 'drop':
            modifiers = dict(mob_drop=dose.value)
        else:
            bonuses[dose.stat] = dose.value
        result[source] = dict(duration=dose.minutes * 60, interval=0, bonuses=bonuses,
                              res_icon=HOLIDAY_ICONS[dose.stat],
                              family={'ice': 'ice_cream', 'per': 'perception', 'sta': 'constitution'}.get(
                                  dose.stat, result[dose.base]['family']), modifiers=modifiers, self_only=True)
    return result


def definition(type_id):
    return live_definitions().get(item_templates.source_type(type_id))


def strength(value):
    """Comparable strength within one effect family."""
    bonus = value['bonuses']
    return (sum(sum(bonus[k]) for k in ARRAYS) + sum(bonus[k] for k in SCALARS)
            + sum(abs(v - 1) for v in value.get('modifiers', {}).values()))


def zero():
    return dict(**{key: [0] * length for key, length in ARRAYS.items()},
                **{key: 0 for key in SCALARS})


def multiplier(session, name, *, bonus=0):
    manager = getattr(session, 'effects', None)
    values = []
    if manager is not None:
        clock = manager.clock()
        values = [live_definitions()[active.source].get('modifiers', {}).get(name, 1)
                  for active in manager.active.values() if active.deadline > clock
                  and not (manager._paused_at is not None and active.source in ONLINE_ONLY)]
    if name in ('mob_exp', 'pl_exp'):
        # INTUX is capped independently; additive weekend/residence bonuses
        # follow it under the server-wide cap, then reductions apply.
        boost = min(MAX_EXPERIENCE_MULTIPLIER, math.prod(value for value in values if value > 1))
        return min(MAX_TOTAL_EXPERIENCE_MULTIPLIER, boost + bonus) * math.prod(
            value for value in values if value <= 1)
    return math.prod(values)


def skill_xp_factor(session):
    """Only reductions apply outside combat. Combat already prices them at damage time."""
    manager = getattr(session, 'effects', None)
    if manager is None or not manager.active:
        return 1
    clock = manager.clock()
    return math.prod(definition(a.source)['modifiers']['mob_exp']
                     for a in manager.active.values()
                     if a.deadline > clock and a.source in EXPERIENCE_DOWN + (new_year.ICICLE,))


REUSE_SECONDS = 2
XP_FAMILIES = ('experience_up', 'experience_down')
CRIT_FAMILIES = ('critical_probability', 'critical_evade')


def cross_season_crit(source, old_source):
    return (live_definitions()[source]['family'] in CRIT_FAMILIES
            and (source in new_year.DOSES) != (old_source in new_year.DOSES))


def reuse_status(target, value):
    """Use the committed deadline, even when a periodic refresh keeps its phase."""
    manager = getattr(target.sess, 'training_effects', None) or getattr(target.sess, 'effects', None)
    current = manager.active.get(value['family']) if manager else None
    if not current:
        return None
    old = live_definitions()[current.source]
    applied = (current.started if current.source in new_year.DOSES else current.deadline - old['duration'])
    elapsed = manager.active_clock(current.source) - applied
    if elapsed < REUSE_SECONDS:
        ms = round((REUSE_SECONDS - max(0, elapsed)) * 1000)
        return dict(source=current.source, time_ms=max(1, ms))
    return None


def use_error(fighter, target, type_id):
    if item_templates.source_type(type_id) == new_year.BARMALEY_VACCINE:
        if (type_id != new_year.BARMALEY_VACCINE or fighter is not target
                or getattr(fighter.sess, 'training_effects', None) is not None):
            return 'Вакцина доступна только для себя вне тренировки.'
        if fighter.rc is None:
            return 'Применить вакцину можно на локации.'
    if type_id in new_year.DOSES:
        now = time.time()
        if now < new_year.OPEN:
            return 'Новогодние баффы доступны с 20 декабря.'
        if now >= new_year.EXPIRY:
            return new_year.EXPIRED
        if getattr(fighter.sess, 'training_effects', None) is not None:
            return 'Праздничные дозы недоступны на тренировке.'
    value = definition(type_id)
    if value is None:
        return None
    if value.get('self_only') and target is not fighter:
        return 'Этот предмет можно применить только к себе.'
    params = items.params_of(type_id)
    if 'buff_level' in params:
        required = params['buff_level']
        if fighter.character().level < required:
            return 'Для применения нужен уровень персонажа: %d.' % required
        return None
    # Registered/private templates retain their explicit independent gates.
    required = params.get('need_pvp_rep', 0)
    if required > fighter.character().rep:
        return 'Для применения нужен навык бойца: %d.' % required
    import inventory
    mask = params.get('need_skills_m', 0)
    levels = inventory.unpacked(mask, params.get('need_skills'), progression.SKILLS)
    for skill, needed in enumerate(levels):
        if mask & (1 << skill) and fighter.character().skill_level(skill) < needed:
            return 'Для применения нужен навык «%s» %d.' % (progression.SKILL_TITLES[skill], needed)
    return None


@dataclass
class Active:
    source: int
    started: float
    deadline: float


class Effects:
    persistent = True
    attribute = 'effects'

    def __init__(self, session):
        self.session = session
        self.char_id = session.char_id
        self.active = {}
        self.bonus = zero()
        self.timer = None
        self.status_timer = None
        self._paused_at = None

    def clock(self):
        return time.time() if self.persistent else asyncio.get_running_loop().time()

    def active_clock(self, source):
        if self._paused_at is not None and source in ONLINE_ONLY:
            return self._paused_at
        return self.clock()

    def load(self):
        self._paused_at = None
        if self.persistent:
            store, char_id = self.session.combat.store, self.char_id
            clock = self.clock()
            active = {}
            with storage.atomic(store.db):
                for row in store.effects_for(char_id):
                    value = live_definitions().get(row['source'])
                    anchor = (row['checkpoint_at'] if row['source'] in ONLINE_ONLY
                              and row['checkpoint_at'] is not None else clock)
                    shift = max(0, clock - anchor)
                    deadline = new_year.effect_end(row['source'], row['deadline'] + shift)
                    if value and deadline > clock and row['deadline'] > anchor:
                        current = Active(row['source'], row['started'] + shift, deadline)
                        active[value['family']] = current
                        if shift or deadline != row['deadline']:
                            store.put_effect(char_id, value['family'], current.source,
                                             current.started, current.deadline, checkpoint_at=clock)
                    else:
                        store.db.execute('DELETE FROM char_effects WHERE char_id=? AND family=?',
                                         (char_id, row['family']))
                # Older saves could contain both directions. Keep the latest dose.
                if all(key in active for key in XP_FAMILIES):
                    obsolete = min(XP_FAMILIES, key=lambda key: active[key].started)
                    del active[obsolete]
                    store.db.execute('DELETE FROM char_effects WHERE char_id=? AND family=?',
                                     (char_id, obsolete))
            self.active = active
        self.refresh(notify=False)

    def pause(self):
        """Freeze development boosters; a lingering body's other buffs expire."""
        if self.status_timer is not None:
            self.status_timer.cancel()
            self.status_timer = None
        if not self.persistent or self._paused_at is not None:
            return
        self._paused_at = self.clock()
        # A failed expiry write may leave rows after the last in-memory
        # effect is gone. Flush those too, before this player leaves heartbeat.
        try:
            self.session.combat.store.checkpoint_effects([self.char_id], self._paused_at)
        except Exception:
            # The heartbeat checkpoint remains usable after a failed
            # disconnect write; never prevent room/socket cleanup.
            log.exception('Saving paused effects failed for character %s', self.char_id)
        if self.timer is not None and all(row.source in ONLINE_ONLY for row in self.active.values()):
            self.timer.cancel()
            self.timer = None

    def resume(self):
        if self._paused_at is None:
            return
        clock = self.clock()
        shift = max(0, clock - self._paused_at)
        active = {family: Active(row.source, row.started + shift,
                                 new_year.effect_end(row.source, row.deadline + shift))
                  if row.source in ONLINE_ONLY else row for family, row in self.active.items()}
        store = self.session.combat.store
        with storage.atomic(store.db):
            for family, row in active.items():
                if row.source in ONLINE_ONLY:
                    store.put_effect(self.char_id, family, row.source, row.started,
                                     row.deadline, checkpoint_at=clock)
        self.active = active
        self._paused_at = None
        self.refresh(notify=False)

    def close(self, notify=False):
        self.pause()
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        self.active.clear()
        if notify:
            self.refresh()
        else:
            self.bonus = zero()

    def check(self, source):
        value = live_definitions()[source]
        self.active = {key: active for key, active in self.active.items()
                       if active.deadline > self.active_clock(active.source)}
        if value['family'] in XP_FAMILIES:
            for family in XP_FAMILIES:
                if family in self.active and family != value['family']:
                    raise ValueError('Нельзя одновременно повышать и снижать опыт.')
        # Cornbread affects two attributes. Replacing just one would silently
        # remove the other. The vaccine is an independent additive effect.
        if source != new_year.BARMALEY_VACCINE and any(value['bonuses']['attribs']):
            for family, active in self.active.items():
                if (family == value['family'] or active.source == new_year.BARMALEY_VACCINE
                        or (source in new_year.DOSES) == (active.source in new_year.DOSES)):
                    continue
                other = live_definitions()[active.source]['bonuses']['attribs']
                if any(a and b for a, b in zip(value['bonuses']['attribs'], other)):
                    raise ValueError('На эту характеристику уже действует другое угощение.')
        current = self.active.get(value['family'])
        if current:
            if source == new_year.BARMALEY_VACCINE:
                raise ValueError('Вакцина уже действует.')
            old = live_definitions()[current.source]
            if source in new_year.DOSES or current.source in new_year.DOSES:
                remaining = current.deadline - self.active_clock(current.source)
                clock = self.active_clock(source)
                end = new_year.effect_end(source, clock + value['duration'])
                if strength(old) == strength(value) and remaining >= end - clock:
                    raise ValueError('Этот эффект уже действует.')
            if strength(old) > strength(value) and not cross_season_crit(source, current.source):
                raise ValueError('Уже действует более сильный эффект этого типа')
        elif len(self.active) >= MAX_EFFECTS:
            raise ValueError('Слишком много активных эффектов')

    def add(self, source):
        self.check(source)
        value = live_definitions()[source]
        clock = self.clock()
        old = self.active.get(value['family'])
        started = old.started if old and old.source == source and value['interval'] else clock
        self.active[value['family']] = Active(
            source, started, new_year.effect_end(source, clock + value['duration']))
        self.refresh()

    def refresh(self, notify=True):
        character = self.session.character()
        previous = getattr(character, self.attribute, None)
        previous_od = (previous['od'] if self.persistent and previous is not None
                       else self.bonus['od'])
        if self.timer:
            self.timer.cancel()
            self.timer = None
        clock = self.clock()
        if self.persistent and self.active:
            try:
                self.session.combat.store.checkpoint_effects(
                    [self.char_id], clock,
                    frozen_sources=ONLINE_ONLY if self._paused_at is not None else ())
            except Exception:
                # The online heartbeat retries this checkpoint every second.
                # Persistence must not prevent expiry or the next effect timer.
                log.exception('Saving online effects failed for character %s', self.char_id)
        self.active = {key: active for key, active in self.active.items()
                       if active.deadline > self.active_clock(active.source)}
        total = zero()
        additive = {}
        vaccine = None
        next_event = None
        for active in self.active.values():
            value = live_definitions()[active.source]
            if self._paused_at is not None and active.source in ONLINE_ONLY:
                continue
            interval = value['interval']
            pulses = min(value['duration'] // interval, int((clock - active.started) // interval)) if interval else 1
            if active.source == new_year.BARMALEY_VACCINE:
                vaccine = value['bonuses']
                next_event = active.deadline if next_event is None else min(next_event, active.deadline)
                continue
            for key in ARRAYS:
                total[key] = [max(old, delta * pulses) for old, delta in zip(total[key], value['bonuses'][key])]
            # Apply the ice cream supplement after the strongest regular bonus,
            # independent of activation order and database row order on login.
            for key in SCALARS:
                amount = value['bonuses'][key] * pulses
                if active.source == new_year.ICE_CREAM and key in ('hp', 'sp'):
                    additive[key] = amount
                else:
                    total[key] = max(total[key], amount)
            event = active.deadline
            if interval and pulses < value['duration'] // interval:
                event = min(event, active.started + (pulses + 1) * interval)
            next_event = event if next_event is None else min(next_event, event)
        for key, amount in additive.items():
            total[key] += amount
        if vaccine:
            total['attribs'] = [a + b for a, b in zip(total['attribs'], vaccine['attribs'])]
            for key in ('hp', 'sp', 'armor'):
                total[key] += vaccine[key]
        self.bonus = total
        # Quest transactions copy character state; never attach the live session/timer.
        setattr(character, self.attribute, self.bonus if self.persistent else self)
        if self.persistent:
            # Gear already contains the previous flat effect bonuses. Replace
            # only that contribution; expiry must not depend on inventory SQL.
            before = previous if previous is not None else zero()
            for field, key in (('hp', 'hp'), ('st', 'sp'), ('od', 'od'), ('cp', 'cp'), ('ce', 'ce')):
                name = 'bonus_' + field
                setattr(character, name, getattr(character, name) + total[key] - before[key])
        else:
            self.session.inv.refresh_gear(push=False)
        if character.hp is not None:
            character.hp = min(character.hp, character.hp_max)
        if character.sp is not None:
            character.sp = min(character.sp, character.sp_max)
        fighter = self.session.combat
        ap_changed = total['od'] != previous_od
        if ap_changed and fighter.amax_sent is not None:
            # Keep the native room's equipment ceiling, adjusting only this effect.
            fighter.amax_sent += total['od'] - previous_od
        fighter.ap = min(fighter.ap, character.ap_ceiling, fighter.ap_max)
        # A disconnected body remains in combat. Keep its absolute expiry
        # timer until close() removes the body; only development boosters pause.
        if next_event is not None:
            self.timer = asyncio.get_running_loop().call_later(max(0.01, next_event - clock), self.refresh)
        if notify:
            self.session.push_stats()
            self.session.push_vitals()
            if ap_changed:
                fighter.c_ap(amax=True)
            else:
                fighter.c_ap()
            self.send_list()

    def status_deadlines(self):
        fighter = self.session.combat
        clock = asyncio.get_running_loop().time()
        deadlines = {} if getattr(fighter, 'dead', False) else {
            kind: getattr(fighter, value['deadline'], 0)
            for kind, value in STATUS_EFFECTS.items() if 'deadline' in value}
        remaining = getattr(self.session, 'boss_switch_until', 0) - time.time()
        if remaining > 0:
            import boss_switch
            lock = boss_switch.restriction(fighter.store, self.session)
            kind = (BOSS_PARTICIPATION_EFFECT if lock is not None and lock['kind'] == 'ip'
                    else BOSS_SWITCH_EFFECT)
            deadlines[kind] = clock + remaining
        return {kind: deadline for kind, deadline in deadlines.items() if deadline > clock}

    def send_list(self):
        if self.status_timer is not None:
            self.status_timer.cancel()
            self.status_timer = None
        deadlines = self.status_deadlines()
        if deadlines and self._paused_at is None:
            loop = asyncio.get_running_loop()
            self.status_timer = loop.call_later(
                max(0.01, min(deadlines.values()) - loop.time()), self.send_list)
        types = [FIRST + active.source for active in self.active.values()]
        # Flash shows only the first few rows until the player scrolls.
        vaccine = FIRST + new_year.BARMALEY_VACCINE
        if vaccine in types:
            types.remove(vaccine)
            types.insert(0, vaccine)
        self.session.send('e_list', mobi_id=0, effects=types + list(deadlines))

    def static(self, effect_type):
        source = effect_type - FIRST
        status = STATUS_EFFECTS.get(effect_type)
        value = (dict(duration=status['duration'], interval=0, bonuses=zero()) if status
                 else live_definitions().get(source))
        if value is None:
            return False
        bonus = value['bonuses']
        name = status['name'] if status else items.STRING_ID_OFFSET + source
        params = dict(type=effect_type, name=name,
                      work_time=value['duration'] * 1000, update_delta=value['interval'] * 1000,
                      max_hp=bonus['hp'], max_sp=bonus['sp'], max_od=bonus['od'],
                      critical_probability=bonus['cp'], critical_evade=bonus['ce'], armor=bonus['armor'],
                      mob_exp=1, pl_exp=1, mob_drop=1, pl_drop=1,
                      res_icon=value.get('res_icon', 1), immob=0, stun=0)
        if source == new_year.BARMALEY_VACCINE:
            params.update(critical_probability=new_year.VACCINE_CRIT_POINTS,
                          critical_evade=new_year.VACCINE_CRIT_POINTS)
        params.update(value.get('modifiers', {}))
        if status:
            params.update({key: status[key] for key in ('immob', 'stun', 'res_icon')})
        for key, length in ARRAYS.items():
            selected = {i for i, number in enumerate(bonus[key]) if number}
            params[key + '_mask'], params[key] = progression.packed(bonus[key], selected, length)
        self.session.send('e_si', **params)
        return True

    def dynamic(self, effect_type):
        status = STATUS_EFFECTS.get(effect_type)
        if status:
            deadline = self.status_deadlines().get(effect_type, 0)
            remaining = max(0, deadline - asyncio.get_running_loop().time())
            elapsed = max(0, round((status['duration'] - remaining) * 1000))
            self.session.send('e_di', mobi_id=0, type=effect_type, time=elapsed,
                              immob=int(remaining > 0 and status['immob']), stun=status['stun'])
            return True
        source = effect_type - FIRST
        if source not in live_definitions():
            return False
        active = next((value for value in self.active.values() if value.source == source), None)
        elapsed = 0
        if active:
            # Flash subtracts elapsed time from the cached full duration.
            # A seasonal dose may end early at the event cutoff.
            start = (active.deadline - live_definitions()[source]['duration']
                     if source in new_year.DOSES else active.started)
            elapsed = int((self.active_clock(source) - start) * 1000)
        self.session.send('e_di', mobi_id=0, type=effect_type, time=max(0, elapsed), immob=0, stun=0)
        return True


def activate(fighter, uniq, target, ap_cost, peace_damage=None):
    """Apply a validated effect and consume its dose in one transaction."""
    import inventory
    fighter.healing = None
    row = fighter.store.item(uniq)
    if (row is None or row['char_id'] != fighter.sess.char_id or row['use_count'] <= 0 or fighter.dead
            or target.dead or not target.is_player
            # Only self-buffs may reach a player during interception protection.
            or not target.present(fighter.rc, allow_preparing=target is fighter)
            or target.sess.room is not fighter.sess.room or fighter.ap < ap_cost
            or target is not fighter and not progression.within_reach(
                fighter.cell, target.cell, fighter.sess.loc.width, fighter.sess.loc.height)):
        fighter.sess.send('actionCancel', release=1)
        return
    source = item_templates.source_type(row['type_id'])
    peace = items.no_combat(row['type_id'])
    if (combat_blocked(fighter, peace) or peace and peace_damage is not None and peace_damage != (
            getattr(fighter, 'damage_revision', 0) + getattr(fighter, 'hit_revision', 0),
            getattr(target, 'damage_revision', 0) + getattr(target, 'hit_revision', 0))):
        fighter.sess.send('actionCancel', release=1)
        return
    effect = definition(row['type_id'])
    if effect is None:
        fighter.sess.send('actionCancel', release=1)
        return
    error = use_error(fighter, target, row['type_id'])
    if error:
        fighter.sess.send('actionCancel', release=1)
        fighter.sess.answer(error)
        return
    receiver = getattr(target.sess, 'effects', None)
    if receiver is None:
        fighter.sess.send('actionCancel', release=1)
        return
    try:
        receiver.check(source)
        previous = receiver.active.get(effect['family'])
        if previous and (source in new_year.DOSES or previous.source in new_year.DOSES):
            remaining = previous.deadline - receiver.active_clock(previous.source)
            weaker = strength(live_definitions()[previous.source]) > strength(effect)
            if weaker or remaining > effect['duration']:
                # Require a second deliberate use of the same dose and same active
                # interval. Network retries and double clicks cannot confirm.
                stamp = (uniq, source, previous.source, previous.deadline)
                pending = getattr(receiver, '_ny_replace', None)
                now = time.monotonic()
                if not pending or pending[0] != stamp or now - pending[1] > 15:
                    receiver._ny_replace = (stamp, now)
                    warning = 'Новый эффект слабее.' if weaker else 'Остаток эффекта будет потерян.'
                    raise ValueError(warning + ' Повторите через 2 с для замены.')
                if now - pending[1] < 2:
                    raise ValueError('Подождите 2 с перед подтверждением замены.')
                receiver._ny_replace = None
    except ValueError as reason:
        fighter.sess.send('actionCancel', release=1)
        fighter.sess.answer(str(reason))
        return
    with storage.atomic(fighter.store.db):
        for char_id in sorted({fighter.sess.char_id, target.sess.char_id}):
            if not fighter.store.lock_quest_character(char_id):
                fighter.sess.send('actionCancel', release=1)
                return
        row = fighter.store.item(uniq)
        if (row is None or row['char_id'] != fighter.sess.char_id
                or row['root'] != items.HEAL or row['slot'] not in (inventory.BAG, *inventory.HAND_SLOTS)
                or row['use_count'] <= 0 or row.get('count', 1) <= 0
                or uniq in fighter.sess.inv.locked):
            fighter.sess.send('actionCancel', release=1)
            return
        clock = receiver.clock()
        if source == new_year.BARMALEY_VACCINE and (
                not receiver.persistent or row['type_id'] != source or ap_cost != 0):
            fighter.sess.send('actionCancel', release=1)
            return
        if source in new_year.DOSES and (not receiver.persistent or not new_year.OPEN <= clock < new_year.EXPIRY
                                        or row['type_id'] != source):
            fighter.sess.send('actionCancel', release=1)
            fighter.sess.answer(new_year.EXPIRED if clock >= new_year.EXPIRY else 'Недоступно.')
            return
        old = receiver.active.get(effect['family'])
        started = old.started if old and old.source == source and effect['interval'] else clock
        deadline = new_year.effect_end(source, clock + effect['duration'])
        fighter.store.put_effect(target.sess.char_id, effect['family'], source, started,
                                 deadline, checkpoint_at=clock)
        if source == new_year.BARMALEY_VACCINE:
            # Preview the maxima through the normal character formulas. A failed
            # write must roll back the effect and dose without touching live state.
            from copy import copy
            projected = copy(fighter.character())
            bonus = effect['bonuses']
            projected.bonus_attribs = [x + y for x, y in zip(projected.bonus_attribs, bonus['attribs'])]
            projected.bonus_hp += bonus['hp']
            projected.bonus_st += bonus['sp']
            fighter.store.save_character_state(fighter.sess.char_id, hp=projected.hp_max, sp=projected.sp_max)
        left = row['use_count'] - 1
        if left > 0:
            fighter.store.update_item(uniq, use_count=left)
        else:
            fighter.store.delete_item(uniq)
    fighter.ap -= ap_cost
    # Publish the exact committed interval; do not revalidate after spending a dose.
    receiver.active[effect['family']] = Active(source, started, deadline)
    if source == new_year.BARMALEY_VACCINE:
        fighter.immobile_until = fighter.cryo_until = 0.0
        receiver.refresh(notify=False)
        ch = fighter.character()
        ch.hp, ch.sp = ch.hp_max, ch.sp_max
        cap = min(ch.ap_ceiling, fighter.ap_max)
        fighter.ap = min(cap, fighter.ap + cap // 2)
        fighter.sess.push_stats()
        fighter.sess.push_vitals()
        receiver.send_list()
    else:
        receiver.refresh()
    if left > 0:
        fighter.sess.inv.push_di(fighter.store.item(uniq))
    else:
        fighter.sess.inv.push_status(row, 0)
    fighter.rc.room.broadcast(('heal', dict(id=fighter.eid, target=target.eid,
                                           hp=target.character().vitals()['hcur'],
                                           sp=target.character().vitals()['scur'])))
    fighter.c_ap()


def combat_blocked(fighter, peace):
    import combat
    return combat.Fighter.medicine_blocked(fighter, peace)
