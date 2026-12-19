"""Execute firearm-report AVM1 against the native Location method contract.

No Flash, game server or live accounts. Native callbacks below reproduce the
victim buffer, shot counter and end-of-burst consumption from Location.as.
"""
import sys
import math
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from testkit import run_cases
import widescreen as w
from combat_report_client import patches


class CombatReports(unittest.TestCase):
    def setUp(self):
        self.reports = []
        self.events = []
        self.walkers = {i: dict(damage=0, sdamage=0, id=i) for i in range(1, 5)}
        self.env = dict(_global={}, lol=dict(core=dict(player=dict(Gamer=dict(ID=1)))))
        self.functions = {}
        for name, params, body in patches(w.Asm, w.UNDEF)['globals']:
            self.functions[name] = self.env['_global'][name] = Function(params, body.assemble(), self.env)
        self.location = dict(getWalker=self.walkers.get, curFireEvent=None,
                             __reportAimOrig=self.native_aim, __reportHitOrig=self.native_hit,
                             __reportShotOrig=self.native_shot, __reportEndOrig=self.native_end)

    def call(self, name, *args):
        return self.functions[name].invoke(self.location, args)

    def native_aim(self, obj):
        walker = self.walkers[obj['param']['id'] or 1]
        walker['numOfShot'] = walker['currNumOfShot'] = obj['param'].get('num_shots', 1)

    def native_hit(self, obj):
        p = obj['param']
        event = self.location['curFireEvent']
        event['hits'].append(dict(critical=p.get('crit', False)))
        gunner = self.walkers[event['gunnerID']]
        gunner['targetID'] = p['target'] or 1
        victim = self.walkers[gunner['targetID']]
        victim['damage'] += p.get('dmg', 0)
        victim['sdamage'] += p.get('sdmg', 0)

    def native_shot(self, obj):
        p = obj['param']
        gunner = self.walkers[p['id'] or 1]
        if p['status']:
            self.location['curFireEvent'] = dict(gunnerID=gunner['id'], hits=Arr())
        else:
            self.events.append(self.location['curFireEvent'])
            # AVM1 arithmetic on an undefined counter yields NaN.
            gunner['currNumOfShot'] = gunner.get('currNumOfShot', math.nan) - 1
            if gunner['currNumOfShot'] == 0:
                self.call('__reportEnd', gunner['id'])
            self.location['curFireEvent'] = None

    def native_end(self, id):
        gunner = self.walkers[id]
        victim = self.walkers[gunner['targetID']]
        # Native endOfShot also reads hits[0], even if the last bullet missed.
        critical = self.location['curFireEvent']['hits'][0]['critical']
        self.reports.append((id, gunner['targetID'], victim['damage'], victim['sdamage'],
                             gunner['numOfShot'], critical))
        victim['damage'] = victim['sdamage'] = 0

    def aim(self, id, shots=1):
        self.call('__reportAim', dict(param=dict(id=id, num_shots=shots)))

    def bullet(self, id, hits=(), count=None):
        start = dict(id=id, status=1)
        if count is not None:
            start['num_shots'] = count
        self.call('__reportShot', dict(param=start))
        for target, hp, sp, critical in hits:
            self.call('__reportHit', dict(param=dict(target=target, dmg=hp, sdmg=sp, crit=critical)))
        self.call('__reportShot', dict(param=dict(id=id, status=0)))

    def test_single_m24_cannot_report_earlier_damage_as_2367(self):
        # Reproduce the native reporting defect independently of the wrapper:
        # an uncleared victim buffer is reported as this shooter's one shot.
        # A late observer receives seven MG projectiles without its faAim.
        # The undefined native counter never reaches zero, leaving 2052 HP
        # in the victim. These values are a witness, not the player's replay.
        for damage in (315, 315, 315, 315, 315, 315, 162):
            self.native_shot(dict(param=dict(id=2, status=1)))
            self.native_hit(dict(param=dict(target=3, dmg=damage, sdmg=0, crit=True)))
            self.native_shot(dict(param=dict(id=2, status=0)))
        self.assertEqual(self.reports, [])
        self.native_aim(dict(param=dict(id=1)))
        self.native_shot(dict(param=dict(id=1, status=1)))
        self.native_hit(dict(param=dict(target=3, dmg=315, sdmg=0, crit=True)))
        self.native_end(1)
        self.assertEqual(self.reports[0][2], 2367)
        self.reports.clear()
        self.walkers[3].update(damage=2052, sdamage=100)
        self.aim(1)
        self.bullet(1, [(3, 315, 0, True)])
        self.assertEqual(self.reports, [(1, 3, 315, 0, 1, True)])

    def test_two_gunners_interleave_bursts_without_combining_damage(self):
        self.aim(1, 3)
        self.aim(2)
        self.bullet(1, [(3, 100, 50, False)])
        self.bullet(2, [(3, 300, 200, True)])
        self.bullet(1, [(3, 80, 40, False)])
        self.bullet(1, [(3, 90, 45, False)])
        self.assertEqual([r[:5] for r in self.reports], [(2, 3, 300, 200, 1), (1, 3, 270, 135, 3)])

    def test_final_miss_keeps_earlier_hits_without_inventing_a_hit_event(self):
        self.aim(1, 3)
        self.bullet(1, [(3, 100, 80, True)])
        self.bullet(1, [(3, 90, 70, False)])
        self.bullet(1)
        self.assertEqual(self.reports[0], (1, 3, 190, 150, 3, True))
        self.assertEqual(len(self.events[-1]['hits']), 0)

    def test_critical_is_per_victim_and_independent_of_bullet_order(self):
        for first, last in ((True, False), (False, True), (False, False)):
            self.aim(1, 2)
            self.bullet(1, [(4, 0, 0, True), (3, 100, 50, first)])
            self.bullet(1, [(3, 70, 30, last)])
            self.assertEqual(self.reports[-1], (1, 3, 170, 80, 2, first or last))

    def test_penetration_uses_displayed_targets_crit_without_mutating_traces(self):
        for first, last in ((True, False), (False, True)):
            self.aim(1)
            self.bullet(1, [(4, 0, 0, first), (3, 250, 150, last)])
            self.assertEqual(self.reports[-1], (1, 3, 250, 150, 1, last))
            self.assertEqual([h['critical'] for h in self.events[-1]['hits']], [first, last])

    def test_collateral_buffer_does_not_leak_into_later_weapon(self):
        self.aim(1)
        self.bullet(1, [(4, 0, 0, True), (3, 250, 150, True)])
        self.aim(2)
        self.bullet(2, [(4, 40, 20, False)])
        self.assertEqual([r[:4] for r in self.reports], [(1, 3, 250, 150), (2, 4, 40, 20)])

    def test_first_pair_recovers_missing_aim_and_ignores_stale_damage(self):
        for shots in (1, 4, 7, 9):
            for state in ('late', 'normal', 'interrupted'):
                with self.subTest(shots=shots, state=state):
                    self.reports.clear()
                    if state == 'normal':
                        self.aim(2, shots)
                    if state == 'interrupted':
                        self.aim(2, 9)
                        self.bullet(2, [(0, 500, 300, True)])
                    hits = min(7, shots)
                    for i in range(shots):
                        self.assertFalse(self.reports)
                        self.bullet(2, [(0, 10, 5, False)] if i < hits else (),
                                    count=shots if i == 0 else None)
                    self.assertEqual(self.reports, [(2, 1, hits*10, hits*5, shots, False)])

    def test_interleaved_first_pairs_and_complete_miss(self):
        self.bullet(0, [(3, 10, 5, False)], count=2)
        self.bullet(2, [(3, 30, 0, False)], count=2)
        self.bullet(0)
        self.bullet(2, [(3, 40, 0, False)])
        self.bullet(2, count=2)
        self.bullet(2)
        self.assertEqual(self.reports, [(1, 3, 10, 5, 2, False), (2, 3, 70, 0, 2, False)])

    def test_legacy_server_without_aim_or_count_starts_fresh_report(self):
        self.bullet(2, [(3, 200, 100, True)])
        self.bullet(2, [(3, 150, 50, False)])
        self.assertEqual([r[:5] for r in self.reports], [(2, 3, 200, 100, 1), (2, 3, 150, 50, 1)])

    def test_all_misses_and_missing_victim_do_not_report_stale_target(self):
        self.walkers[1]['targetID'] = 3
        self.aim(1)
        self.bullet(1)
        self.assertEqual(self.reports, [])
        self.aim(1)
        self.call('__reportShot', dict(param=dict(id=1, status=1)))
        self.call('__reportHit', dict(param=dict(target=3, dmg=120, sdmg=80)))
        del self.walkers[3]
        self.call('__reportShot', dict(param=dict(id=1, status=0)))
        self.assertEqual(self.reports, [])

    def test_cancelled_burst_and_new_aim_do_not_combine_pulls(self):
        self.aim(1, 3)
        self.bullet(1, [(3, 200, 100, False)])
        self.aim(1)
        self.bullet(1, [(3, 50, 30, False)])
        self.assertEqual(self.reports[0][:5], (1, 3, 50, 30, 1))

    def test_shotgun_pellets_and_zero_self_id_are_preserved(self):
        self.aim(2, 6)
        for _ in range(6):
            self.bullet(2, [(0, 12, 24, False)])
        self.assertEqual(self.reports[0][:5], (2, 1, 72, 144, 6))


if __name__ == '__main__':
    run_cases(CombatReports)
