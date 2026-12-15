"""Original player damage and independent, deterministic bonus integration checks.

Historical catalogue fixtures are from the local pre-22-Nov-2026 wiki snapshot.
They do not assert inaccessible historical production-server values. Accuracy,
range and AP remain separate balance inputs; no universal DPS ordering is assumed.
"""
import copy
from functools import lru_cache
import json
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import battle_balance
import combat
import craft
import equipment_release
import inventory
import items
import progression
import shop_bands
import weapon_accuracy
from training.balance import before_release
from testkit import run_cases


DAMAGE_FIELDS = ('h_damage_min', 'h_damage_max', 'st_damage_min', 'st_damage_max')
# A confirmed pre-release M24 correction repairs its malformed A table; keeping
# this prevents restoring the old A/G mismatch as part of a balance rollback.
M24_DAMAGE = dict(h_damage_min=[95, 0, 102], h_damage_max=[255, 0, 348])
# Owner-approved PKM17 midpoint between M249(G) and its damage blueprint.
PKM17_DAMAGE = dict(h_damage_min=[28, 31, 36], h_damage_max=[78, 81, 99])
# Existing release-table corrections predate opening level 18. Literal fixtures
# keep those reviewed values when the retail catalogue starts exposing them.
LEVEL18_DAMAGE = {
    25055: dict(h_damage_min=[27, 22, 22], h_damage_max=[99, 94, 104]),
    25056: dict(h_damage_min=[32, 27, 27], h_damage_max=[119, 113, 124]),
}
SMUGGLED_RIFLE_REFERENCES = {7065: 25756, 7066: 25785, 7067: 25804}


@lru_cache(maxsize=1)
def ordinary_bases():
    locations = set(shop_bands.CITY_OF) | set(shop_bands.OASIS_MARKETS)
    locations.update(location for row in equipment_release.catalogue().values()
                     for _seller, location in row['sellers'])
    sold = set()
    for location in locations:
        for seller in equipment_release.sellers_at(location):
            sold.update(items.stock_for(seller, location))
    kinds = (*shop_bands.FIREARM_KINDS, 'knives')
    regular = {source for source, row in shop_bands.wares().items() if row[0] in kinds}
    smuggled = {source for source in sold
                if items.root_of(source) == items.FIRE_ARM
                and items.catalogue()[source][1].startswith('lamantin_')}
    return frozenset(source for source in (regular | smuggled) & sold
                     if not items.out_of_game(source) and not items.acquisition_blocked(source))


@lru_cache(maxsize=1)
def firearm_modifications():
    bases = ordinary_bases()
    return tuple((source, *mod) for source, (root, _name) in items.catalogue().items()
                 if root == items.FIRE_ARM and (mod := craft.mod_of(source))
                 and mod[0] in bases and not items.out_of_game(source)
                 and not items.acquisition_blocked(source))


def character(spec=3, intellect=5):
    ch = progression.Character()
    ch.set_skill(progression.SHOOTING, 20)
    for index in combat.SPEC_OF_WEAPON.values():
        ch.set_spec(index, spec)
    # Isolate the specialisation accuracy bonus from attributes acquired by
    # learning it. Attribute-bearing equipment is covered independently below.
    ch.attrib = [5] * progression.ATTRIBS
    ch.attrib[progression.INTELLECT] = intellect
    return ch


def native_weapon(source, mode, ch, ammo):
    params = items.params_of(source)
    spec = combat.SPEC_OF_WEAPON[params['weapon_type']]
    cone = combat.cone_of(combat.spread_factor(ch.skill_level(progression.SHOOTING),
                                              combat.spec_or_zero(ch, spec)),
                          params['target_size'][mode], ammo.get('acc_mod', 1),
                          params['max_range'][mode])
    crit, _evade = progression.crit_chance(ch, params['weapon_type'])
    return combat.Weapon(params['fire_mods'][mode], params['h_damage_min'][mode],
        params['h_damage_max'][mode], params['opt_range'][mode],
        params['end_opt_range'][mode], params['max_range'][mode],
        ammo.get('piercing', 1), cone, crit, progression.SHOOTING, spec,
        sdmin=params['st_damage_min'][mode], sdmax=params['st_damage_max'][mode])


def prepared_weapon(source, mode, ch, ammo):
    return battle_balance.weapon(native_weapon(source, mode, ch, ammo), ch,
                                  dict(type_id=source, cur_mode=mode), ammo)


class OriginalWeaponBalance(unittest.TestCase):
    def test_representative_original_damage_is_restored_without_ammunition_or_attributes(self):
        # Independent literal fixtures cover the previously doubled Desert
        # Eagle, inflated Uzi/RPD bursts, A/G SVD and pellet stamina damage.
        expected = {
            25656: ([25, 0, 0], [65, 0, 0]),
            25657: ([30, 0, 0], [78, 0, 0]),
            25421: ([21, 14, 0], [69, 34, 0]),
            25422: ([25, 17, 0], [83, 42, 0]),
            24989: ([20, 20, 15], [60, 50, 75]),
            25006: ([33, 14, 0], [57, 54, 0]),
            25784: ([90, 0, 107], [210, 0, 293]),
            25785: ([108, 0, 128], [252, 0, 352]),
            25938: ([9, 0, 0], [19, 0, 0]),
            25803: (M24_DAMAGE['h_damage_min'], M24_DAMAGE['h_damage_max']),
        }
        for source, bounds in expected.items():
            with self.subTest(source=source):
                params = items.params_of(source)
                self.assertEqual((params['h_damage_min'], params['h_damage_max']), bounds)
        self.assertEqual(items.params_of(25938)['st_damage_min'], [9, 0, 0])
        self.assertEqual(items.params_of(25938)['st_damage_max'], [19, 0, 0])
        self.assertEqual((items.params_of(6228)['h_damage_min'],
                          items.params_of(6228)['h_damage_max']), (27, 38))

    def test_every_obtainable_base_keeps_original_table_damage_and_verified_repairs(self):
        bases = ordinary_bases()
        self.assertGreaterEqual(len(bases), 166)
        for source in sorted(bases):
            archived = items.wiki()[source]
            current = items.params_of(source)
            for field in DAMAGE_FIELDS:
                expected = M24_DAMAGE.get(field) if source == 25803 else None
                if source == 7052:
                    expected = PKM17_DAMAGE.get(field)
                if source in LEVEL18_DAMAGE:
                    expected = LEVEL18_DAMAGE[source].get(field)
                if expected is None:
                    expected = archived[field]
                if source in SMUGGLED_RIFLE_REFERENCES:
                    # Collectible rifles have exactly +5% raw damage over
                    # the same-level unmodified G rifle, rounded half up.
                    gold = items.params_of(SMUGGLED_RIFLE_REFERENCES[source])[field]
                    expected = [(reference * 105 + 50) // 100 for reference in gold]
                with self.subTest(source=source, field=field):
                    self.assertEqual(current[field], expected)

    def test_collectible_svd_damage_is_five_percent_with_unchanged_private_profiles(self):
        expected = {
            7065: ([74, 0, 108], [225, 0, 285]),
            7066: ([113, 0, 134], [265, 0, 370]),
            7067: ([120, 0, 128], [321, 0, 439]),
        }
        previous = {
            7065: ([77, 0, 114], [235, 0, 298]),
            7066: ([108, 0, 128], [252, 0, 352]),
            7067: ([125, 0, 135], [337, 0, 459]),
        }
        for source, bounds in expected.items():
            params = items.params_of(source)
            self.assertEqual((params['h_damage_min'], params['h_damage_max']), bounds)
            # SVD 16 keeps its card except the reviewed mode III AP cost.
            native = items.wiki()[source]
            for field in ('fire_times', 'fire_costs', 'target_size'):
                for mode, shots in enumerate(native['fire_mods']):
                    if shots:
                        expected_value = 38 if (source, field, mode) == (7067, 'fire_costs', 2) else native[field][mode]
                        self.assertEqual(params[field][mode], expected_value, (source, field, mode))
            self.assertEqual(params.get('clip_size'), native.get('clip_size'))
            frozen = before_release(source, copy.deepcopy(params))
            self.assertEqual((frozen['h_damage_min'], frozen['h_damage_max']), previous[source])
            self.assertEqual(frozen['fire_costs'], native['fire_costs'])

    def test_all_supported_firearm_blueprints_use_the_restored_base_damage_once(self):
        checked = 0
        for source, base, effect in firearm_modifications():
            original = items.params_of(base)
            actual = items.params_of(source)
            factor = 1.1 if effect in ('damage', 'damage_clipsize') else 1
            for field in DAMAGE_FIELDS:
                # Explicit arithmetic avoids testing craft._apply against itself.
                expected = [int(value * factor + .5) if value else 0
                            for value in original[field]]
                with self.subTest(source=source, base=base, effect=effect, field=field):
                    self.assertEqual(actual[field], expected)
                    self.assertIsNot(actual[field], original[field])
            self.assertEqual(actual['fire_mods'], original['fire_mods'])
            self.assertCountEqual(actual['comp_array'], original['comp_array'])
            checked += 1
        self.assertGreaterEqual(checked, 1500)

    def test_independent_npc_profiles_never_exceed_original_plain_weapon_damage(self):
        profiles = battle_balance.mob_weapon_damage_overrides()
        self.assertGreaterEqual(len(profiles), 39)
        for source, profile in profiles.items():
            archived = items.wiki()[source]
            for field in ('h_damage_min', 'h_damage_max'):
                expected = M24_DAMAGE[field] if source == 25803 else archived[field]
                for mode, value in enumerate(profile[field]):
                    with self.subTest(source=source, field=field, mode=mode):
                        self.assertLessEqual(value, expected[mode])

    def test_explicit_cap_validation_accepts_one_but_rejects_malformed_numbers_and_modes(self):
        source = battle_balance.data()['source_commit']
        battle_balance.weapon_hit_caps.cache_clear()
        self.addCleanup(battle_balance.weapon_hit_caps.cache_clear)
        for value in (1.0001, True, False, math.nan, math.inf, -.1, 0,
                      '1', [1, .95], [1, True, .9], [1, math.nan, .9]):
            payload = dict(source_commit=source, weapon_hit_caps={'24989': value})
            battle_balance.weapon_hit_caps.cache_clear()
            with self.subTest(value=value), patch.object(battle_balance.Path, 'read_text',
                    return_value=json.dumps(payload)):
                with self.assertRaises(ValueError):
                    battle_balance.weapon_hit_caps()
        payload = dict(source_commit=source, weapon_hit_caps={'24989': 1, '24990': [.95, 1, .9]})
        battle_balance.weapon_hit_caps.cache_clear()
        with patch.object(battle_balance.Path, 'read_text', return_value=json.dumps(payload)):
            self.assertEqual(battle_balance.weapon_hit_cap(24989), 1)
            self.assertEqual(battle_balance.weapon_hit_caps()[24990], (.95, 1, .9))
            for mode in (-1, 3, True, 1.0):
                with self.subTest(mode=mode), self.assertRaises(ValueError):
                    battle_balance.weapon_hit_cap(24990, mode)
        battle_balance.weapon_hit_caps.cache_clear()

    def test_partial_magazines_and_shotspeed_pay_for_only_live_rounds_with_real_damage(self):
        plain = 25421
        faster = craft._by_name()[items.catalogue()[plain][1] + '_mod_shotspeed']
        original_cost = items.params_of(plain)['fire_costs'][1]
        self.assertEqual(items.params_of(faster)['fire_costs'][1], int(original_cost * .8 + .5))
        for source in (plain, faster):
            params = items.params_of(source)
            for suffix in ('_KS', '_EK_G'):
                ammo_id = next(t for t in params['comp_array']
                               if items.catalogue()[t][1].endswith(suffix))
                ammo = items.params_of(ammo_id)
                for left in (1, 2, 3):
                    for drained_during_aim in (False, True):
                        ch = character()
                        row = dict(inventory.new_fields(source), type_id=source, uniq=2,
                                   root=items.FIRE_ARM, slot=inventory.PRIMARY, char_id=1,
                                   ammo_type=ammo_id, ammo_count=left, brk=1000, cur_mode=1)
                        actor = NS(is_player=True, level=20, cell=0, eid=1, dead=False,
                                   aim=None, aim_started_at=None, ap=100, character=lambda: ch)
                        actor.store = NS(item=lambda _uniq: row,
                                         update_item=lambda _uniq, **fields: row.update(fields))
                        actor.sess = NS(char_id=1, inv=NS(look=0, push_di=lambda _row: None), active={'sex': 0})
                        actor.c_ap = lambda: None
                        actor.hold_stats = actor.release_stats = lambda: None
                        actor.award_xp = lambda *_args: None
                        actor.present = lambda _room: True
                        target = Mock(cell=2, is_player=False, hp=100000,
                                      stats=NS(level=20, role='object'), sp_now=lambda: 0,
                                      armor=lambda: 0)
                        room = combat.RoomCombat.__new__(combat.RoomCombat)
                        room.room = NS(ws=True, loc=NS(width=128, height=2, obstacles=set()))
                        room.bodies = lambda *_args: {}
                        room.ranged_critical = lambda *_args: False
                        room.within_fire = lambda *_args: True
                        room.after_hostile = lambda *_args: None
                        actor.rc = room
                        actor.sess.room = room.room
                        outcomes = []
                        def resolve(shooter, victim, _hex, weapon, live, _others, **_kwargs):
                            pairs, struck = combat.RoomCombat.resolve(room, shooter, victim,
                                                                      victim.cell, weapon, live)
                            outcomes.append((pairs, struck))
                            hp, sp, hits, _left = struck[victim]
                            return hp, sp, hits, False
                        room.burst = resolve
                        planned, rounds = ((params['fire_mods'][1], params['fire_mods'][1])
                                           if drained_during_aim else combat.pull(params, 1, left))
                        weapon = prepared_weapon(source, 1, ch, ammo)._replace(num_shots=planned)
                        with patch.object(combat, 'now', return_value=0), \
                                patch.object(combat, 'bullet_offset', return_value=0), \
                                patch.object(combat, 'shot_wall', return_value=None), \
                                patch.object(combat, 'bodies_between', return_value=[]), \
                                patch.object(combat, 'flight', return_value=([], ('faMiss', {}))), \
                                patch.object(combat.holdings, 'defender_friendly', return_value=False), \
                                patch.object(combat.RNG, 'randint', side_effect=lambda lo, hi: hi), \
                                patch.object(combat.WEAR_RNG, 'random', return_value=.5):
                            combat.Fighter.fire_now(actor, 2, target, None, weapon,
                                                   params['fire_costs'][1], rounds, mode=1)
                        with self.subTest(source=source, ammo=ammo_id, left=left,
                                          drained_during_aim=drained_during_aim):
                            self.assertEqual(len(outcomes), 1)
                            pairs, struck = outcomes[0]
                            expected = math.floor(weapon.dmax * weapon.hp_multiplier + 1e-9)
                            self.assertEqual(struck[target][:3], [expected * left, 0, left])
                            self.assertEqual(len(pairs), planned)
                            self.assertEqual(sum(bool(fates) for _end, fates in pairs), left)
                            self.assertEqual(row['ammo_count'], 0)
                            self.assertEqual(actor.ap, 100 - params['fire_costs'][1])
                            self.assertEqual(row['brk'], 1000 - math.floor(left * combat.WEAR_PER_ROUND))

    def test_selected_caps_are_full_without_changing_npc_or_special_defaults(self):
        self.assertEqual(battle_balance.weapon_hit_cap(25803, 2), 1)
        self.assertEqual(battle_balance.weapon_hit_cap(25022, 1), 1)
        self.assertEqual(battle_balance.weapon_hit_cap(25421, 1), .80)
        self.assertEqual(battle_balance.weapon_hit_cap(25437, 1), .84)
        self.assertEqual(battle_balance.weapon_hit_cap(24989, 2), .90)
        self.assertEqual(battle_balance.weapon_hit_cap(1), .95)
        self.assertEqual(battle_balance.MOB_HIT_CAP, .95)

    def test_pure_range_blueprints_preserve_normalized_accuracy_in_every_active_mode(self):
        # Range stretches target_size to keep the same cone. Rounding that
        # product upward must not make an otherwise unchanged mode less accurate.
        checked = 0
        for source, base, effect in firearm_modifications():
            if effect != 'shotrange':
                continue
            original, modified = items.params_of(base), items.params_of(source)
            for mode, count in enumerate(original['fire_mods']):
                if not count:
                    continue
                plain = combat.cone_of(1, original['target_size'][mode], 1,
                                       original['max_range'][mode])
                upgraded = combat.cone_of(1, modified['target_size'][mode], 1,
                                          modified['max_range'][mode])
                with self.subTest(source=source, base=base, mode=mode):
                    self.assertLessEqual(upgraded, plain + 1e-12)
                    plain_weapon = prepared_weapon(base, mode, character(), {})
                    upgraded_weapon = prepared_weapon(source, mode, character(), {})
                    for distance in (1, 3, original['max_range'][mode]):
                        self.assertGreaterEqual(
                            combat.weapon_hit_probability(upgraded_weapon, distance) + 1e-12,
                            combat.weapon_hit_probability(plain_weapon, distance))
                checked += 1
        self.assertGreater(checked, 200)

    def test_every_precision_blueprint_keeps_at_least_its_own_bases_accuracy(self):
        checked = 0
        for source, base, effect in firearm_modifications():
            if effect not in ('precision', 'precision_shotrange'):
                continue
            params = items.params_of(base)
            for suffix in ('_KS', '_EK_G'):
                ammo_id = next((t for t in params['comp_array']
                                if items.catalogue()[t][1].endswith(suffix)), None)
                if ammo_id is None:
                    continue
                ammo = items.params_of(ammo_id)
                for mode, count in enumerate(params['fire_mods']):
                    if not count:
                        continue
                    plain = prepared_weapon(base, mode, character(), ammo)
                    upgraded = prepared_weapon(source, mode, character(), ammo)
                    for distance in (1, 3, 5, min(plain.max_range, upgraded.max_range)):
                        old = combat.weapon_hit_probability(plain, distance)
                        new = combat.weapon_hit_probability(upgraded, distance)
                        with self.subTest(source=source, mode=mode, ammo=ammo_id, distance=distance):
                            self.assertGreaterEqual(new + 1e-10, old)
                    checked += 1
        self.assertGreater(checked, 800)

    def test_supported_blueprints_never_add_undeclared_fire_action_cost(self):
        for source, base, effect in firearm_modifications():
            original = items.params_of(base)
            actual = items.params_of(source)
            factor = .8 if effect == 'shotspeed' else 1
            for mode, count in enumerate(original['fire_mods']):
                if count:
                    expected = max(1, int(original['fire_costs'][mode] * factor + .5))
                    with self.subTest(source=source, base=base, effect=effect, mode=mode):
                        self.assertLessEqual(actual['fire_costs'][mode], expected)

    def test_g3_and_fnfal_blueprints_do_not_restore_obsolete_thirty_ap_bursts(self):
        # These copies previously retained 30 AP while the live base used 24.
        # Faster preparation has its declared 20% AP discount, rounded once.
        for base, plain, faster in ((25217, (25220, 25223), 40966),
                                     (25218, (25221, 25224), 40968),
                                     (25233, (40981, 40984), 40996),
                                     (25234, (40983, 40986), 40998)):
            with self.subTest(base=base):
                self.assertEqual(items.params_of(base)['fire_costs'][2], 24)
                for source in plain:
                    self.assertEqual(items.params_of(source)['fire_costs'][2], 24)
                self.assertEqual(items.params_of(faster)['fire_costs'][2], 19)

    def test_attribute_blueprints_add_two_to_the_declared_attribute(self):
        checked = 0
        for source, base, effect in firearm_modifications():
            if effect not in ('agility', 'perception'):
                continue
            attribute = progression.AGILITY if effect == 'agility' else progression.PERCEPTION
            original = inventory.item_bonus(items.params_of(base))
            enhanced = inventory.item_bonus(items.params_of(source))
            plain, upgraded = character(), character()
            plain.set_gear(original)
            upgraded.set_gear(enhanced)
            for index in range(progression.ATTRIBS):
                expected = 2 if index == attribute else 0
                with self.subTest(source=source, attribute=index):
                    self.assertEqual(enhanced['attribs'][index] - original['attribs'][index], expected)
                    self.assertEqual(upgraded.attr(index) - plain.attr(index), expected)
            checked += 1
        self.assertGreater(checked, 100)

    def test_specialisation_and_precision_reduce_scatter_without_hidden_damage_scaling(self):
        for source in (25656, 25938, 25201, 25784, 24989, 25421, 25803, 25815, 25816,
                       7071, 25040, 25056, 25820):
            params = items.params_of(source)
            for mode, count in enumerate(params['fire_mods']):
                if not count:
                    continue
                plain = prepared_weapon(source, mode, character(spec=0), {})
                trained = prepared_weapon(source, mode, character(spec=5), {})
                with self.subTest(source=source, mode=mode):
                    self.assertLess(trained.cone, plain.cone)
                    self.assertEqual((trained.dmin, trained.dmax, trained.sdmin, trained.sdmax),
                                     (plain.dmin, plain.dmax, plain.sdmin, plain.sdmax))
                    self.assertEqual(trained.max_range, plain.max_range)
                    self.assertEqual(trained.hit_cap, plain.hit_cap)
            name = items.catalogue()[source][1]
            precision = craft._by_name().get(name + '_mod_precision')
            if precision is None:
                continue
            for mode, count in enumerate(params['fire_mods']):
                if count:
                    original = prepared_weapon(source, mode, character(), {})
                    enhanced = prepared_weapon(precision, mode, character(), {})
                    with self.subTest(source=precision, mode=mode):
                        self.assertLess(enhanced.cone, original.cone)
                        self.assertEqual((enhanced.dmin, enhanced.dmax), (original.dmin, original.dmax))

    def test_intellect_and_real_ammunition_apply_exactly_once_per_projectile(self):
        for source in (25656, 25938, 25201, 25784, 24989, 25421, 25803, 25815, 25816):
            params = items.params_of(source)
            base, effect = craft.mod_of(source) or (source, None)
            bonus = .1 if effect in ('damage', 'damage_clipsize') else 0
            if bonus:
                params = items.params_of(base)
            for intellect in (5, 6, 12, 20):
                ch = character(intellect=intellect)
                power = 1 + .03 * (intellect - 5)
                for ammo_id in params['comp_array']:
                    ammo = items.params_of(ammo_id)
                    gold = items.gold_round(ammo)
                    damage = 1 if gold else ammo.get('dam_mod', 1)
                    stamina = 1 if gold else ammo.get('st_mod', 1)
                    for mode, count in enumerate(params['fire_mods']):
                        if not count:
                            continue
                        result = prepared_weapon(source, mode, ch, ammo)
                        with self.subTest(source=source, mode=mode, intellect=intellect, ammo=ammo_id):
                            self.assertEqual(result.dmin, max(1, round(params['h_damage_min'][mode] * power * damage)))
                            self.assertEqual(result.dmax, max(1, round(params['h_damage_max'][mode] * power * damage)))
                            self.assertEqual(result.sdmin, round(params['st_damage_min'][mode] * power * stamina))
                            self.assertEqual(result.sdmax, round(params['st_damage_max'][mode] * power * stamina))
                            self.assertAlmostEqual(result.hp_multiplier, bonus + (ammo.get('dam_mod', 1) if gold else 1))
                            self.assertAlmostEqual(result.sp_multiplier, bonus + (ammo.get('st_mod', 1) if gold else 1))
                            self.assertEqual(result.crit, native_weapon(source, mode, ch, {}).crit)
                            self.assertEqual(combat.ammunition_damage(result, 17, 13, 1000),
                                             (int(17 * result.hp_multiplier + 1e-9),
                                              int(13 * result.sp_multiplier + 1e-9)))

    def test_real_resolver_finishes_each_projectile_once_at_optimal_and_other_distances(self):
        ch = character()
        shooter = NS(cell=0, level=20, is_player=True, character=lambda: ch)
        target = Mock(cell=1, level=20, is_player=True, character=lambda: ch,
                      armor=lambda: 0, sp_now=lambda: 0,
                      vitals=lambda: {'hcur': 50, 'hmax': 100})
        room = combat.RoomCombat.__new__(combat.RoomCombat)
        room.room = NS(loc=NS(width=128, height=2, obstacles=set()))
        room.bodies = lambda *_args: {}
        with patch.object(combat, 'bullet_offset', return_value=0), \
                patch.object(combat, 'shot_wall', return_value=None), \
                patch.object(combat, 'bodies_between', return_value=[]), \
                patch.object(combat, 'flight', return_value=([], ('faMiss', {}))), \
                patch.object(combat.holdings, 'defender_friendly', return_value=False):
            for source in (25656, 25938, 25201, 25784, 24989, 25421, 25803, 25815, 25816):
                params = items.params_of(source)
                for mode, count in enumerate(params['fire_mods']):
                    if not count:
                        continue
                    weapon = prepared_weapon(source, mode, ch, {})._replace(
                        opt_lo=1, opt_hi=3, max_range=20, cone=0, sdmin=0, sdmax=0)
                    # No armour/SP: critical routing must not multiply HP again.
                    for critical in (False, True):
                        room.ranged_critical = lambda *_args, critical=critical: critical
                        for distance in (2, 5):
                            target.cell = distance
                            floor = weapon.dmin
                            if distance == 2:
                                floor += (weapon.dmax - floor) // 2
                            for choose_max, expected in ((False, floor), (True, weapon.dmax)):
                                choose = (lambda lo, hi: hi) if choose_max else (lambda lo, hi: lo)
                                with patch.object(combat.RNG, 'randint', side_effect=choose):
                                    pairs, struck = room.resolve(shooter, target, target.cell, weapon, count)
                                with self.subTest(source=source, mode=mode, critical=critical,
                                                  distance=distance, choose_max=choose_max):
                                    factor = weapon_accuracy.damage_scale(weapon.opt_hi, weapon.max_range, distance)
                                    expected = max(1, math.floor(expected * factor)) if weapon.accuracy_curve is not None else expected
                                    expected = math.floor(expected * weapon.hp_multiplier + 1e-9)
                                    self.assertEqual(struck[target][:3], [expected * count, 0, count])
                                    self.assertEqual(len(pairs), count)
                                    self.assertEqual([fate[1] for _, fates in pairs for fate in fates],
                                                     [expected] * count)

    def test_independent_stamina_component_has_only_its_documented_overflow(self):
        ch = character()
        shooter = NS(is_player=True, character=lambda: ch)
        target = NS(is_player=True, character=lambda: ch, armor=lambda: 0)
        # Shotgun pellets carry separate health and stamina components. With
        # no SP, the latter legitimately overflows into HP; it is not an
        # accidental second application of the health damage multiplier.
        for stamina, normal, critical in ((0, (32, 0), (20, 0)),
                                           (6, (26, 6), (20, 6)),
                                           (12, (20, 12), (20, 12)),
                                           (100, (20, 12), (20, 20))):
            with self.subTest(stamina=stamina):
                self.assertEqual(battle_balance.split(shooter, target, 20, 1, False,
                    stamina, stamina_damage=12, ordinary=True), normal)
                self.assertEqual(battle_balance.split(shooter, target, 20, 1, True,
                    stamina, stamina_damage=12, ordinary=True), critical)

    def test_all_m24_modifications_cannot_multiply_a_single_bullet_in_damage_routing(self):
        sources = [25803, 25804] + [source for source, base, _effect in firearm_modifications()
                                  if base in (25803, 25804)]
        ch = character(intellect=20)
        shooter = NS(is_player=True, character=lambda: ch)
        target = NS(is_player=True, character=lambda: ch, armor=lambda: 800)
        for source in sources:
            params = items.params_of(source)
            for mode, count in enumerate(params['fire_mods']):
                if not count:
                    continue
                self.assertEqual(count, 1)
                for ammo_id in params['comp_array']:
                    weapon = prepared_weapon(source, mode, ch, items.params_of(ammo_id))
                    self.assertEqual((weapon.sdmin, weapon.sdmax), (0, 0))
                    for critical in (False, True):
                        for stamina in (0, 1, 1000):
                            h, s = battle_balance.split(shooter, target, weapon.dmax,
                                weapon.piercing, critical, stamina, rifle=True, ordinary=True)
                            h, s = combat.ammunition_damage(weapon, h, s, stamina,
                                                             overflow_to_health=not critical)
                            h, s = combat.final_damage(h, s, critical=critical, pvp_ranged=True)
                            with self.subTest(source=source, mode=mode, ammo=ammo_id,
                                              critical=critical, stamina=stamina):
                                self.assertLessEqual(h, math.ceil(weapon.dmax * max(
                                    weapon.hp_multiplier, weapon.sp_multiplier)))
                                self.assertLessEqual(s, stamina)
                                if critical:
                                    self.assertEqual(s, 0)
        # A regular round, blueprint and INT=20: no armour/SP routing can
        # turn this one projectile into the reported 2367 health damage.
        weapon = prepared_weapon(25815, 0, ch, items.params_of(6107))
        self.assertEqual((weapon.dmin, weapon.dmax, weapon.num_shots), (138, 370, 1))
        self.assertEqual(combat.ammunition_damage(weapon, 370, 0, 0), (407, 0))

    def test_optimal_distance_changes_critical_chance_not_the_base_damage_budget(self):
        ch = character()
        shooter = NS(is_player=True, character=lambda: ch)
        target = NS(is_player=True, character=lambda: ch, crit_evade_ranged=lambda: 20)
        original = prepared_weapon(25421, 1, ch, {})._replace(crit=40, base_crit=40)
        before = copy.deepcopy(items.params_of(25421))
        optimal = battle_balance.ranged_critical_chance(shooter, target, original, True, ordinary=True)
        distant = battle_balance.ranged_critical_chance(shooter, target, original, False, ordinary=True)
        self.assertGreater(optimal, 0)
        self.assertEqual(distant, 0)
        self.assertEqual((original.dmin, original.dmax), (14, 34))
        self.assertEqual(items.params_of(25421), before)


if __name__ == '__main__':
    run_cases(OriginalWeaponBalance)
