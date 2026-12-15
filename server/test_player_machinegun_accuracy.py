"""Player accuracy in PvP/PvE, one native ray and unchanged NPC attacks."""
import copy
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import battle_balance as bb
import combat as c
import craft
import items
from test_weapon_accuracy import prepared
from test_original_weapon_balance import prepared_weapon
from testkit import run_cases


EXPECTED={7051:(.95,.90,.79),**dict.fromkeys((24989,24990,24991),(.96,.90,.79)),
          **dict.fromkeys((25022,25023,25024),(.92,.84,.73)),7052:(.92,.83,.73)}


class Actor(NS):
    __hash__=object.__hash__
    __eq__=object.__eq__


class PlayerMachinegunAccuracy(unittest.TestCase):
    def test_exact_coefficients_and_full_mode_capacity_not_remaining_ammo(self):
        for source,coefficients in EXPECTED.items():
            for mode in range(3):
                gun,*_=prepared(source,mode,4)
                self.assertEqual(gun.player_hit_multiplier,coefficients[mode])
                self.assertEqual(gun._replace(num_shots=1).player_hit_multiplier,coefficients[mode])
                c.checked_weapon(gun,gun)
        for source, mode in ((25145, 0), (25007, 1)):
            self.assertEqual(prepared(source, mode, 4)[0].player_hit_multiplier, .98)
        for source,mode in ((25320,2),(26177,1)):
            self.assertEqual(prepared(source,mode,4)[0].player_hit_multiplier,1.)

    def test_no_active_mode_exceeds_pre_rebalance_accuracy(self):
        # Reference from e9e6342, before the temporary RPD/PKM 16 boost.
        limits = {7051: (.98, .93, .85), 7052: (1., .95, .90),
                  **dict.fromkeys((24989, 24990, 24991), (.99, .93, .85)),
                  **dict.fromkeys((25022, 25023, 25024), (1., .96, .90)),
                  **dict.fromkeys((25006, 25007, 25008, 25145), (1., 1., 1.))}
        for source, previous in limits.items():
            for mode, count in enumerate(items.params_of(source)['fire_mods']):
                if not count:
                    continue
                gun = prepared(source, mode, 3)[0]
                for d in range(1, gun.max_range + 1):
                    old = c.weapon_hit_probability(gun, d) * previous[mode]
                    if old:
                        self.assertLess(c.player_hit_probability(gun, d), old, (source, mode, d))

    def test_every_blueprint_inherits_family_coefficient_without_catalogue_mutation(self):
        families=set()
        for source,(root,_name) in items.catalogue().items():
            if root!=items.FIRE_ARM:continue
            modification=craft.mod_of(source)
            if not modification or modification[0] not in EXPECTED:continue
            if items.out_of_game(source) or items.acquisition_blocked(source):continue
            before=copy.deepcopy(items.params_of(source))
            for mode in range(3):
                gun,*_=prepared(source,mode,4)
                self.assertEqual(gun.player_hit_multiplier,EXPECTED[modification[0]][mode])
                self.assertIsNotNone(gun.accuracy_curve)
            self.assertEqual(items.params_of(source),before)
            families.add(modification[0])
        # PKM has no blueprint family; check every currency variant.
        self.assertEqual(families,set(EXPECTED)-{7051,7052})

    def test_preparation_preserves_damage_ranges_timing_and_critical_inputs(self):
        for source in (*EXPECTED,25145,25007):
            for mode,count in enumerate(items.params_of(source)['fire_mods']):
                if not count:continue
                _gun,ch,*_=prepared(source,mode,4)
                for ammo_id in items.params_of(source)['comp_array']:
                    ammo=items.params_of(ammo_id)
                    adjusted=prepared_weapon(source,mode,ch,ammo)
                    with patch.object(bb,'player_machinegun_accuracy',return_value={}):
                        original=prepared_weapon(source,mode,ch,ammo)
                    self.assertEqual(adjusted._replace(player_hit_multiplier=1.,player_hit_falloff=0.),original)

    def resolve(self,source=24990,shooter_player=True,target_player=True,free=False,collateral=False):
        gun,*_=prepared(source,2,4)
        gun=gun._replace(through=collateral)
        old=c.weapon_hit_probability(gun,15)
        upper = old * gun.player_hit_multiplier if gun.player_hit_falloff else old
        quantile = (upper + c.player_hit_probability(gun, 15)) / 2
        vital=lambda:dict(hcur=500,hmax=1000,scur=10000,smax=10000)
        shooter=Actor(is_player=shooter_player,cell=0,eid=1,level=17,stats=NS(weapon_type_id=source))
        target=Actor(is_player=target_player,cell=15,eid=2,level=17,vitals=vital,sp_now=lambda:10000)
        other=Actor(is_player=False,cell=16,eid=3,level=17,vitals=vital,sp_now=lambda:10000)
        room=c.RoomCombat.__new__(c.RoomCombat)
        room.room=NS(loc=NS(id=0,width=128,height=2,obstacles=set()))
        room.bodies=lambda *_:{}
        room.bullet_damage=lambda *_:(1,0)
        crits=[]
        room.ranged_critical=lambda *args:crits.append(args) or False
        followers=[target] if free else [other] if collateral else []
        with patch.object(c,'shot_wall',return_value=None),patch.object(c,'bodies_between',return_value=[]), \
             patch.object(c,'flight',return_value=(followers,None)), \
             patch.object(c,'bullet_offset',return_value=quantile/2) as scatter, \
             patch.object(c.RNG,'randint',side_effect=lambda lo,hi:lo), \
             patch.object(c.holdings,'defender_friendly',return_value=False):
            _pairs,struck=room.resolve(shooter,None if free else target,target.cell,gun,gun.num_shots)
        self.assertEqual(scatter.call_count,gun.num_shots)
        return gun,target,other,struck,crits

    def test_probability_uses_existing_quantile_without_second_random_draw(self):
        gun,target,_other,struck,crits=self.resolve()
        self.assertNotIn(target,struck)
        self.assertEqual(crits,[])

    def test_player_to_npc_uses_the_same_adjustment_as_pvp(self):
        for target in (False,True):
            _gun,body,_other,struck,crits=self.resolve(target_player=target)
            self.assertNotIn(body,struck)
            self.assertEqual(crits,[])

    def test_npc_to_players_and_npcs_keeps_original_hits_and_damage(self):
        for target in (False,True):
            gun,body,_other,struck,crits=self.resolve(shooter_player=False,target_player=target)
            self.assertEqual(struck[body][:3],[gun.num_shots,0,gun.num_shots])
            self.assertEqual(len(crits),gun.num_shots)

    def test_free_aim_cannot_bypass_player_probability_for_either_target_kind(self):
        for player in (False,True):
            _gun,target,_other,struck,_crits=self.resolve(target_player=player,free=True)
            self.assertNotIn(target,struck)

    def test_collateral_npc_cannot_bypass_player_accuracy_after_player_miss(self):
        _gun,target,npc,struck,_crits=self.resolve(collateral=True)
        self.assertNotIn(target,struck)
        self.assertNotIn(npc,struck)

    def test_specialisation_and_blueprint_graphs_keep_their_order(self):
        for source in EXPECTED:
            for mode in range(3):
                previous=[0.]*5
                for spec in range(7):
                    gun,*_=prepared(source,mode,spec)
                    probabilities=[c.player_hit_probability(gun,d)
                                   for d in (5,10,15,20,25)]
                    self.assertTrue(all(a<=b+1e-10 for a,b in zip(previous,probabilities)))
                    previous=probabilities

    def test_shorter_bren_and_m60_bursts_use_selected_mode_even_when_partial(self):
        for base, double, expected in ((25040, 25052, (.92, .90, .84)),
                                       (25056, 25071, (.95, .93, .88))):
            for source in (base, double):
                for mode, multiplier in enumerate(expected):
                    gun = prepared(source, mode, 3)[0]
                    self.assertEqual(gun.player_hit_multiplier, multiplier)
                    self.assertEqual(gun._replace(num_shots=1).player_hit_multiplier, multiplier)

    def test_bren_active_bands_preserve_the_private_profile(self):
        from training.balance import before_release
        for variants in ((25039,25042,25048,25051,26149,40150), (25040,25043,25049,25052,26150,40152),
                         (25041,25044,25050,25053,26151,40151)):
            for source in variants:
                raw = items.params_of(source)
                self.assertGreater(raw['target_size'][2], 0)
                bonus = raw['max_range'][2] - 30
                self.assertEqual(raw['opt_range'], [21,15,12])
                self.assertEqual(raw['end_opt_range'], [27+bonus,25,22+bonus])
        old = before_release(25040, items.params_of(25040))
        self.assertEqual((old['opt_range'][2],old['end_opt_range'][2]), (22,22))

    def test_double_blueprint_keeps_each_available_single_and_extends_reach(self):
        for base, single, reach, double in (
                (24990,24996,39990,25002), (25007,25010,40017,25019),
                (25023,40088,40091,25035), (25040,25043,None,25052),
                (25056,None,25059,25071), (25145,40076,40078,25148)):
            for mode, shots in enumerate(items.params_of(base)['fire_mods']):
                if not shots:
                    continue
                for spec in (0,3,6):
                    upgraded = prepared(double, mode, spec)[0]
                    plain = prepared(base, mode, spec)[0]
                    self.assertGreater(upgraded.max_range, plain.max_range)
                    for other in (base,single,reach):
                        if other is None:
                            continue
                        ref = prepared(other, mode, spec)[0]
                        for step in range(1,2*ref.max_range+1):
                            d = step/2
                            self.assertGreaterEqual(c.weapon_hit_probability(upgraded,d)+1e-10,
                                c.weapon_hit_probability(ref,d), (other,double,mode,spec,d))

    def test_level_18_role_curves_preserve_m60_bands(self):
        from training.balance import before_release
        for source in (25039, 25040, 25041, 25052, 40152, 25055, 25056, 25057, 25071, 40179):
            bren = source in (25039, 25040, 25041, 25052, 40152)
            for mode in range(3):
                gun, _, params, _ = prepared(source, mode, 3)
                self.assertEqual(gun.mg_profile, 'bren' if bren else 'm60')
                if not bren and mode == 2:
                    self.assertEqual((gun.opt_lo, gun.opt_hi), (10, 19))
                    prior = before_release(source, copy.deepcopy(params))
                    self.assertEqual((prior['opt_range'][2], prior['end_opt_range'][2]), (10, 19))
                for d, near, far in ((1, .76, 1), (9.5, .88, 1), (12, 1, 1), (25, 1, .84), (34, 1, .68)):
                    base = c.weapon_hit_probability(gun, d) * gun.player_hit_multiplier
                    self.assertAlmostEqual(c.player_hit_probability(gun, d),
                                           base * far * (near if bren else (.88 if d >= 25 else 1)))

    def test_long_burst_tail_retains_optimal_hit_rate_and_declines_to_limit(self):
        import weapon_accuracy as wa
        for source in (25022,25023,7052):
            gun,ch,params,level = prepared(source,2,3)
            original = wa.build(gun,ch,params,level,2)
            self.assertAlmostEqual(c.weapon_hit_probability(gun,gun.opt_hi),
                                   wa.probability(original,gun.opt_hi,gun.max_range))
            self.assertLess(c.weapon_hit_probability(gun,gun.max_range),
                            wa.probability(original,gun.max_range,gun.max_range))
            self.assertEqual(c.weapon_hit_probability(gun,gun.max_range+1),0)

    def test_burst_falloff_applies_once_to_players_on_actual_body_distance(self):
        for free in (False, True):
            for player in (False, True):
                gun, target, _, struck, crits = self.resolve(25026, target_player=player, free=free)
                self.assertGreater(gun.player_hit_falloff, 0)
                self.assertNotIn(target, struck)
                self.assertFalse(crits)

    def test_live_critical_range_includes_both_edges_after_upgrades(self):
        room = c.RoomCombat.__new__(c.RoomCombat)
        room.room = NS(loc=NS(id=0, width=128, height=8, obstacles=set()))
        room.bodies = lambda *_: {}
        shooter = Actor(is_player=True, cell=0, eid=1, level=18)
        target = Actor(is_player=True, eid=2, level=18, armor=lambda: 638,
                       crit_evade_ranged=lambda: 40, sp_now=lambda: 500,
                       vitals=lambda: dict(hcur=1000, hmax=1000, scur=500, smax=500))
        # Force a centre hit and a winning roll, leaving real crit and HP rules in place.
        with patch.object(c, 'bullet_offset', return_value=0), patch.object(c.RNG, 'random', return_value=0), \
             patch.object(c.holdings, 'defender_friendly', return_value=False), \
             patch.object(c.boss_switch, 'damage_denied', return_value=False):
            for source in (*EXPECTED, 25007, 25145, 25026, 25035, 40179, 25071, 40152, 25052):
                raw = items.params_of(source)
                ammo = items.params_of(next(k for k in raw['comp_array']
                                            if items.catalogue()[k][1].endswith('_EK_G')))
                for mode, shots in enumerate(raw['fire_mods']):
                    if not shots:
                        continue
                    ch = prepared(source, mode, 3)[1]
                    shooter.character = target.character = lambda ch=ch: ch
                    gun = prepared_weapon(source, mode, ch, ammo)
                    lo, hi = raw['opt_range'][mode], raw['end_opt_range'][mode]
                    for d in (lo - 1, lo, hi, hi + 1):
                        if not 1 <= d <= gun.max_range:
                            continue
                        with self.subTest(source=source, mode=mode, distance=d):
                            target.cell = d
                            pairs, struck = room.resolve(shooter, target, d, gun, 1)
                            self.assertEqual([crit for _, hits in pairs for _, _, _, crit in hits],
                                             [lo <= d <= hi])
                            if lo <= d <= hi:
                                self.assertGreater(struck[target][0], 0)
                                self.assertEqual(struck[target][1], 0)

    def test_short_bursts_fall_off_less_and_partial_magazines_keep_their_mode(self):
        for source in (25022, 25023, 25024, 25026, 25035, 7052):
            for mode, drop in enumerate((.04, .08, .10)):
                w = prepared(source, mode, 3)[0]
                self.assertEqual(w._replace(num_shots=1).player_hit_falloff, drop)
                for d, loss in ((4, 0), ((4 + w.opt_hi) / 2, drop / 2), (w.opt_hi, drop)):
                    expected = c.weapon_hit_probability(w, d) * w.player_hit_multiplier * (1 - loss)
                    if d > 14:
                        x = (d - 14) / 20
                        expected *= 1 - .4 * (3*x*x - 2*x*x*x)
                    self.assertAlmostEqual(c.player_hit_probability(w, d), expected)
                hits = [c.player_hit_probability(w, d) for d in range(1, w.max_range + 1)]
                self.assertEqual(hits, sorted(hits, reverse=True))
                # The single shot reaches farther into the shared long-range
                # penalty. Bound each mode separately, especially full bursts.
                max_step = (.061, .045, .033)[mode]
                self.assertLess(max(a - b for a, b in zip(hits, hits[1:w.opt_hi])), max_step)
                self.assertEqual(c.player_hit_probability(w, w.max_range + 1), 0)

    def test_long_range_reduction_only_for_tuned_families(self):
        for source in (24990, 7051, 25007, 25145, 25023, 7052,
                       25288, 25320, 25804, 25820):
            raw = items.params_of(source)
            for mode, shots in enumerate(raw['fire_mods']):
                if not shots:
                    continue
                gun = prepared(source, mode, 3)[0]._replace(player_hit_falloff=0.)
                for d, loss in ((14, 0), (19, .0625), (24, .20), (29, .3375), (34, .40)):
                    chance = c.weapon_hit_probability(gun, d) * gun.player_hit_multiplier
                    if source in (24990, 7051, 25007, 25145, 25023, 7052):
                        chance *= 1 - loss
                    self.assertAlmostEqual(c.player_hit_probability(gun, d), chance)
                legacy = gun._replace(accuracy_curve=None, accuracy_floor=None, player_hit_multiplier=1.)
                self.assertEqual(c.player_hit_probability(legacy, 24), c.weapon_hit_probability(legacy, 24))

    def test_progression_never_reverses_for_playable_mg_ammo_or_distance(self):
        from test_original_weapon_balance import prepared_weapon
        for source in (24990, 24993, 7051, 25007, 25145, 25148, 25023, 25026,
                       25035, 7052, 25056, 40179, 25071, 25040, 40152, 25052):
            params = items.params_of(source)
            for mode, count in enumerate(params['fire_mods']):
                if not count:
                    continue
                for ammo_id in params['comp_array']:
                    previous = None
                    for spec in range(7):
                        _, ch, _, _ = prepared(source, mode, spec)
                        gun = prepared_weapon(source, mode, ch, items.params_of(ammo_id))
                        hits = [c.player_hit_probability(gun, d) for d in range(1, gun.max_range + 1)]
                        key = source, mode, ammo_id, spec
                        # Bren recovers its close-range penalty through hex 12.
                        for d, (near, far) in enumerate(zip(hits, hits[1:]), 1):
                            # Only the 7-12 ramp may increase hit probability.
                            limit = .065 if gun.mg_profile == 'bren' and 7 <= d < 12 else 0
                            self.assertLessEqual(far - near, limit + 1e-10, (key, d))
                        if previous is not None:
                            self.assertTrue(all(a <= b + 1e-10 for a,b in zip(previous, hits)), key)
                            self.assertGreaterEqual(gun.crit, last_crit, key)
                        previous, last_crit = hits, gun.crit

    def test_invalid_prepared_coefficient_is_refused(self):
        gun,*_=prepared(24990,2,4)
        for value in (-1, 1, True, math.nan, math.inf):
            with self.assertRaises(ValueError):
                c.checked_weapon(gun, gun._replace(player_hit_falloff=value))
        for value in (0,-1,1.01,True,math.nan,math.inf):
            with self.assertRaises(ValueError):
                c.checked_weapon(gun,gun._replace(player_hit_multiplier=value))
        with self.assertRaises(ValueError):
            c.checked_weapon(gun,gun._replace(accuracy_curve=None))


if __name__=='__main__':
    run_cases(PlayerMachinegunAccuracy)
