"""Native impact, wire and follow-up boundaries of the narrow MG pull guard."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import combat
import battle_balance
import items
import mobs
import progression
from testkit import run_cases


class Player:
    is_player = True

    def __init__(self, level, cell=1):
        self.ch = progression.Character()
        self.ch.set_skill(progression.SHOOTING, level)
        self.ch.hp, self.ch.sp = self.ch.hp_max, self.ch.sp_max
        self.level = level
        self.cell = cell
        self.eid = cell + 100
        self.store = NS()
        self.sess = NS(inv=NS(wear_worn=Mock()))

    def character(self):
        return self.ch

    def vitals(self):
        return self.ch.vitals()

    def sp_now(self):
        return self.vitals()['scur']

    def armor(self):
        return 0

    def present(self, rc):
        return True

    def apply_damage(self, hp, sp):
        return combat.Fighter.apply_damage(self, hp, sp)


class MachinegunBurstSurvival(unittest.TestCase):
    def scene(self, shooter, target, kind=items.MACHINEGUN, shots=10, critical=False):
        rc = combat.RoomCombat.__new__(combat.RoomCombat)
        frames = []
        rc.room = NS(loc=NS(id=0, width=20, height=20, obstacles=set()),
                     broadcast=frames.append)
        rc.bodies = lambda *args: {}
        rc.ranged_critical = Mock(return_value=critical)
        rc.hit_landed = rc.push_vitals = Mock()
        weapon = combat.Weapon(shots, 100, 100, 1, 20, 20, 0, 0, 100,
                               progression.SHOOTING, combat.SPEC_OF_WEAPON[kind])
        return rc, weapon, frames

    def burst(self, rc, shooter, target, weapon):
        with patch.object(combat, 'shot_wall', return_value=None), \
                patch.object(combat, 'bodies_between', return_value=[]), \
                patch.object(combat, 'bullet_offset', return_value=0), \
                patch.object(combat.eden_harvest, 'before_native_damage'):
            return rc.burst(shooter, target, target.cell, weapon, weapon.num_shots)

    def test_stamina_only_bonus_never_leaks_into_pvp_health(self):
        for armour, expected in ((0, (88, 0)), (187, (62, 29)), (234, (58, 30)), (852, (58, 30))):
            shooter, target = Player(18, 0), Player(18)
            target.ch.sp = 30
            target.armor = lambda: armour
            rc, weapon, _ = self.scene(shooter, target, shots=1, critical=False)
            weapon = weapon._replace(dmin=80, dmax=80, piercing=1,
                                     hp_multiplier=1.1, sp_multiplier=1.3)
            self.assertEqual(tuple(self.burst(rc, shooter, target, weapon)[:2]), expected)

    def test_healthy_player_keeps_thirty_percent_of_impact_hp_then_can_be_finished(self):
        for gap in (-1, 0, 1, 2):
            for critical in (False, True):
                for hurt in (0, 1):
                    with self.subTest(gap=gap, critical=critical, hurt=hurt):
                        shooter, target = Player(16, 0), Player(16-gap)
                        target.ch.hp -= hurt
                        if not critical:
                            target.ch.sp = 0
                        rc, weapon, frames = self.scene(shooter, target, critical=critical)
                        hp = target.ch.hp
                        damage = hp * 7 // 10
                        h, s, hits, killed = self.burst(rc, shooter, target, weapon)
                        self.assertEqual((h, hits, killed, target.ch.hp), (damage, 10, False, hp-damage))
                        self.assertEqual(sum(p['dmg'] for cmd, p in frames if cmd == 'faHit'), h)
                        self.assertEqual(sum(p['sdmg'] for cmd, p in frames if cmd == 'faHit'), s)
                        self.assertTrue(self.burst(rc, shooter, target, weapon)[3])
                        self.assertEqual(target.ch.hp, 0)

    def test_exact_health_threshold_and_stamina_do_not_change_the_rule(self):
        shooter, target = Player(16, 0), Player(16)
        _, weapon, _ = self.scene(shooter, target)
        for hp, expected in ((80, None), (81, None), (85, None), (89, None), (90, None), (91, 63), (99, 69), (100, 70)):
            for stamina in (0, 1, 100):
                target.vitals = lambda: dict(hcur=hp, hmax=100, scur=stamina, smax=100)
                self.assertEqual(combat.machinegun_burst_limit(shooter, target, weapon), expected)

    def test_partly_hurt_above_ninety_percent_keeps_one_pull_guard(self):
        for percent in (91, 95, 99):
            with self.subTest(percent=percent):
                shooter, target = Player(16, 0), Player(16)
                target.ch.hp = target.ch.hp_max * percent // 100
                before = target.ch.hp
                target.ch.sp = 0
                rc, weapon, _ = self.scene(shooter, target)
                hp, _, _, killed = self.burst(rc, shooter, target, weapon)
                self.assertEqual((hp, killed, target.ch.hp),
                                 (before * 7 // 10, False, before - before * 7 // 10))

    def test_wounded_lower_level_and_other_classes_stay_lethal(self):
        for shooter_level, target_level, kind, wounded in (
                (16, 16, items.MACHINEGUN, True), (16, 13, items.MACHINEGUN, False),
                (16, 12, items.MACHINEGUN, False), (16, 16, items.ASSAULT, False),
                (16, 16, items.RIFLE, False), (16, 16, items.SHOTGUN, False)):
            with self.subTest(levels=(shooter_level, target_level), kind=kind, wounded=wounded):
                shooter, target = Player(shooter_level, 0), Player(target_level)
                if wounded:
                    target.ch.hp = target.ch.hp_max * 9 // 10
                target.ch.sp = 0
                rc, weapon, _ = self.scene(shooter, target, kind=kind)
                self.assertTrue(self.burst(rc, shooter, target, weapon)[3])

    def test_final_ammo_bonus_cannot_bypass_the_burst_health_limit(self):
        shooter, target = Player(16, 0), Player(16)
        rc, weapon, _ = self.scene(shooter, target, critical=True)
        weapon = weapon._replace(hp_multiplier=1.3, sp_multiplier=1.3)
        hp = target.ch.hp
        h, _, _, killed = self.burst(rc, shooter, target, weapon)
        self.assertEqual((h, killed, target.ch.hp), (hp*7//10, False, hp-hp*7//10))

    def test_single_shot_and_player_to_mob_have_no_health_guard(self):
        shooter,target=Player(16,0),Player(16)
        rc,weapon,_=self.scene(shooter,target,shots=1)
        self.assertIsNone(combat.machinegun_burst_limit(shooter,target,weapon))
        mob=mobs.Mob(2,20,1)
        self.assertIsNone(combat.machinegun_burst_limit(shooter,mob,weapon._replace(num_shots=10)))

    def test_pvp_critical_stamina_is_zero_after_ammo_and_guard(self):
        for kind in (items.PISTOL, items.SMG, items.ASSAULT, items.RIFLE,
                     items.SHOTGUN, items.MACHINEGUN):
            with self.subTest(kind=kind):
                shooter, target = Player(16, 0), Player(16)
                shots = 10 if kind == items.MACHINEGUN else 2
                rc, weapon, frames = self.scene(shooter, target, kind=kind,
                                                shots=shots, critical=True)
                weapon = weapon._replace(hp_multiplier=1.1, sp_multiplier=1.5)
                hp, sp, _, _ = self.burst(rc, shooter, target, weapon)
                hits = [p for cmd, p in frames if cmd == 'faHit']
                self.assertEqual(len(hits), shots)
                self.assertTrue(all(p['sdmg'] == 0 for p in hits))
                self.assertEqual(sp, 0)
                self.assertEqual(sum(p['sdmg'] for p in hits), sp)
                self.assertEqual(target.ch.sp, target.ch.sp_max - sp)
                if kind == items.MACHINEGUN:
                    self.assertEqual(hp, target.ch.hp_max * 7 // 10)
                    self.assertTrue(any(p['dmg'] == p['sdmg'] == 0 for p in hits))
                else:
                    self.assertEqual((hp, sp), (220, 0))

    def test_noncritical_armour_absorption_retains_its_stamina_damage(self):
        shooter, target = Player(16, 0), Player(16)
        rc, weapon, _ = self.scene(shooter, target)
        rc.bullet_damage = lambda *args: (100, 100)
        hp, sp, _, _ = self.burst(rc, shooter, target, weapon)
        self.assertEqual((hp, sp), (target.ch.hp_max * 7 // 10, target.ch.sp_max))
        self.assertGreater(sp, hp)

    def test_pvp_critical_keeps_health_at_every_stamina_and_armour_boundary(self):
        for stamina in (0, 1, 20, 1000):
            for armour in (0, 10**9):
                for multiplier in (1, 1.3):
                    with self.subTest(stamina=stamina, armour=armour, multiplier=multiplier):
                        shooter, target = Player(16, 0), Player(16)
                        target.ch.sp = stamina
                        before = target.sp_now()
                        target.armor = lambda: armour
                        rc, weapon, frames = self.scene(shooter, target, shots=1, critical=True)
                        weapon = weapon._replace(hp_multiplier=multiplier, sp_multiplier=multiplier)
                        hp, sp, hits, killed = self.burst(rc, shooter, target, weapon)
                        self.assertEqual((hp, sp, hits, killed), (int(100*multiplier), 0, 1, False))
                        self.assertEqual(target.sp_now(), before)
                        packet = next(p for cmd, p in frames if cmd == 'faHit')
                        self.assertEqual((packet['dmg'], packet['sdmg']), (hp, 0))

    def test_ordinary_forty_sixty_split_is_unchanged(self):
        for stamina, expected in ((100, (40, 60)), (20, (80, 20)), (0, (100, 0))):
            shooter, target = Player(16, 0), Player(16)
            target.ch.sp = stamina
            target.armor = lambda: .6*battle_balance.reference_armour(
                battle_balance.level(shooter)-battle_balance.ARMOUR_LEVEL_GAP)
            rc, weapon, _ = self.scene(shooter, target, shots=1)
            self.assertEqual(self.burst(rc, shooter, target, weapon._replace(piercing=1))[:2], expected)

    def test_health_only_policy_requires_both_players_and_ranged_resolution(self):
        for attacker_player, victim_player in ((True, True), (True, False),
                                               (False, True), (False, False)):
            with self.subTest(attacker_player=attacker_player, victim_player=victim_player):
                shooter, target = Player(16, 0), Player(16)
                shooter.is_player, target.is_player = attacker_player, victim_player
                rc, weapon, _ = self.scene(shooter, target, shots=1, critical=True)
                # Isolate the shared resolution boundary from NPC damage policies.
                rc.bullet_damage = lambda *args: (100, 100)
                with patch.object(combat, 'shot_wall', return_value=None), \
                        patch.object(combat, 'bodies_between', return_value=[]), \
                        patch.object(combat, 'bullet_offset', return_value=0):
                    _pairs, struck = rc.resolve(shooter, target, target.cell, weapon, 1)
                self.assertEqual(struck[target][:3],
                                 [100, 0 if attacker_player and victim_player else 100, 1])
        # Melee and other callers do not opt into the ranged PvP policy.
        self.assertEqual(combat.final_damage(100, 150, critical=True), (100, 100))

    def test_mixed_critical_and_armour_hits_keep_each_bullet_policy(self):
        for kind in (items.PISTOL, items.SMG, items.ASSAULT, items.RIFLE,
                     items.SHOTGUN, items.MACHINEGUN):
            for mask in ((True, False, True, False), (False, True, False, True)):
                with self.subTest(kind=kind, mask=mask):
                    shooter, target = Player(16, 0), Player(16)
                    target.armor = lambda: 10**9
                    rc, weapon, frames = self.scene(shooter, target, kind=kind, shots=4)
                    rc.ranged_critical.side_effect = mask
                    weapon = weapon._replace(dmin=20, dmax=20,
                                             hp_multiplier=1.1, sp_multiplier=1.5)
                    hp, sp, hits, killed = self.burst(rc, shooter, target, weapon)
                    packets = [p for cmd, p in frames if cmd == 'faHit']
                    self.assertEqual([p['crit'] for p in packets], list(mask))
                    # The rifle retains its penetrating HP component.
                    ordinary = (2, 27) if kind == items.RIFLE else (0, 30)
                    expected = [(22, 0) if crit else ordinary for crit in mask]
                    self.assertEqual([(p['dmg'], p['sdmg']) for p in packets], expected)
                    self.assertEqual((hp, sp), tuple(map(sum, zip(*expected))))
                    self.assertEqual((hits, killed), (4, False))
                    self.assertEqual(target.ch.sp, target.ch.sp_max - sp)
                    # Greater aggregate SP is valid: ordinary armour hits caused it.
                    self.assertGreater(sp, hp)

    def test_mixed_hits_with_little_or_no_stamina_never_spend_it_twice(self):
        for kind in (items.PISTOL, items.SMG, items.ASSAULT, items.RIFLE,
                     items.SHOTGUN, items.MACHINEGUN):
            for stamina in (0, 1, 30, 50):
                with self.subTest(kind=kind, stamina=stamina):
                    shooter, target = Player(16, 0), Player(16)
                    target.ch.sp = stamina
                    target.armor = lambda: 10**9
                    rc, weapon, frames = self.scene(shooter, target, kind=kind, shots=4)
                    rc.ranged_critical.side_effect = (False, True, False, True)
                    weapon = weapon._replace(dmin=20, dmax=20,
                                             hp_multiplier=1.1, sp_multiplier=1.5)
                    hp, sp, _, _ = self.burst(rc, shooter, target, weapon)
                    packets = [p for cmd, p in frames if cmd == 'faHit']
                    self.assertEqual(sum(p['dmg'] for p in packets), hp)
                    self.assertEqual(sum(p['sdmg'] for p in packets), sp)
                    self.assertEqual((sp, target.ch.sp), (stamina, 0))
                    self.assertTrue(all(0 <= p['sdmg'] <= p['dmg']
                                        for p in packets if p['crit']))
                    self.assertTrue(all(p['dmg'] >= 0 and p['sdmg'] >= 0 for p in packets))

    def test_exhausted_machinegun_guard_still_allows_ordinary_armour_absorption(self):
        shooter, target = Player(16, 0), Player(16)
        target.armor = lambda: 10**9
        rc, weapon, frames = self.scene(shooter, target, shots=3)
        rc.ranged_critical.side_effect = (True, False, True)
        weapon = weapon._replace(dmin=1000, dmax=1000,
                                 hp_multiplier=1.1, sp_multiplier=1.5)
        hp, sp, _, killed = self.burst(rc, shooter, target, weapon)
        packets = [p for cmd, p in frames if cmd == 'faHit']
        limit = target.ch.hp_max * 7 // 10
        self.assertEqual((hp, sp, killed), (limit, target.ch.sp_max, False))
        self.assertEqual((packets[0]['dmg'], packets[0]['sdmg']), (limit, 0))
        self.assertEqual((packets[1]['dmg'], packets[1]['sdmg']),
                         (0, target.ch.sp_max))
        self.assertEqual((packets[2]['dmg'], packets[2]['sdmg']), (0, 0))

    def test_free_aim_and_penetration_keep_critical_flags_and_limits_per_body(self):
        for free_aim in (False, True):
            with self.subTest(free_aim=free_aim):
                shooter, front, back = Player(16, 0), Player(16), Player(16, 2)
                front.armor = back.armor = lambda: 10**9
                rc, weapon, _ = self.scene(shooter, front, shots=4)
                weapon = weapon._replace(dmin=20, dmax=20, through=True,
                                         hp_multiplier=1.1, sp_multiplier=1.5)
                mask = (True, False, False, True) * 2
                rc.ranged_critical.side_effect = mask
                flight = ([front, back] if free_aim else [back], None)
                with patch.object(combat, 'shot_wall', return_value=None), \
                        patch.object(combat, 'bodies_between', return_value=[]), \
                        patch.object(combat, 'bullet_offset', return_value=0), \
                        patch.object(combat, 'flight', return_value=flight):
                    pairs, struck = rc.resolve(shooter, None if free_aim else front,
                                               front.cell, weapon, 4)
                fates = [f for _, bullet in pairs for f in bullet]
                self.assertEqual([crit for _, _, _, crit in fates], list(mask))
                for body in (front, back):
                    own = [(h, s, crit) for b, h, s, crit in fates if b is body]
                    self.assertEqual(len(own), 4)
                    self.assertTrue(all(s == 0 for h, s, crit in own if crit))
                    self.assertTrue(all(s > h for h, s, crit in own if not crit))
                    self.assertEqual(struck[body][:3],
                                     [sum(h for h, _, _ in own), sum(s for _, s, _ in own), 4])
                    self.assertEqual(struck[body][3], body.sp_now() - struck[body][1])

    def test_ordinary_projectiles_preserve_armour_split_then_overflow_into_health(self):
        for kind in (items.PISTOL, items.SMG, items.ASSAULT, items.RIFLE,
                     items.SHOTGUN, items.MACHINEGUN):
            for armour in (0, 10**9):
                for stamina in (None, 100, 25, 0):
                    with self.subTest(kind=kind, armour=armour, stamina=stamina):
                        shooter, target = Player(16, 0), Player(16)
                        target.ch.sp = target.ch.sp_max if stamina is None else stamina
                        before = target.sp_now()
                        target.armor = lambda: armour
                        absorbed = (90 if kind == items.RIFLE else 100) if armour else 0
                        spent = min(absorbed, before)
                        expected = (100 - spent, spent)
                        rc, weapon, frames = self.scene(shooter, target, kind=kind, shots=1)
                        hp, sp, hits, _ = self.burst(rc, shooter, target, weapon)
                        self.assertEqual((hp, sp, hits), (*expected, 1))
                        packet = next(p for cmd, p in frames if cmd == 'faHit')
                        self.assertEqual((packet['dmg'], packet['sdmg']), expected)
                        self.assertEqual(target.ch.sp, before - sp)

    def test_ordinary_ammo_bonus_overflow_is_not_discarded_or_applied_twice(self):
        _, weapon, _ = self.scene(Player(16, 0), Player(16))
        weapon = weapon._replace(hp_multiplier=1.1, sp_multiplier=1.5)
        for stamina, expected in ((1000, (22, 30)), (52, (22, 30)),
                                  (12, (40, 12)), (0, (52, 0))):
            self.assertEqual(combat.ammunition_damage(weapon, 20, 20, stamina,
                                                      overflow_to_health=True), expected)
        # A critical cannot turn its missing SP component into extra HP.
        hp, sp = combat.ammunition_damage(weapon, 20, 20, 12)
        self.assertEqual(combat.final_damage(hp, sp, critical=True), (22, 12))

    def test_native_machinegun_mob_obeys_the_same_impact_boundary(self):
        for critical in (False,True):
            with self.subTest(critical=critical):
                shooter=mobs.Mob(9,931,0)
                self.assertEqual(items.params_of(shooter.stats.weapon_type_id)['weapon_type'],items.MACHINEGUN)
                target=Player(shooter.level)
                if not critical:
                    target.ch.sp = 0
                rc,weapon,frames=self.scene(shooter,target,critical=critical)
                weapon=weapon._replace(skill=None,spec=None)
                h,s,hits,killed=self.burst(rc,shooter,target,weapon)
                self.assertEqual((h,killed,target.ch.hp),(target.ch.hp_max*7//10,False,target.ch.hp_max-target.ch.hp_max*7//10))
                self.assertEqual(sum(p['dmg'] for cmd,p in frames if cmd=='faHit'),h)
                self.assertGreater(hits,1)


if __name__=='__main__':
    run_cases(MachinegunBurstSurvival)
