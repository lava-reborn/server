"""Warehouse damage-ranked capture and passive ownership use live memberships."""
import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import combat
import holdings
import mobs
import world
from test_clan_bases import ClanBases, SLOT
from testkit import run_cases


class WarehouseCaptureRules(unittest.TestCase):
    setUp = ClanBases.setUp
    supporters = ClanBases.supporters

    def sites(self):
        return [s for s in holdings.sites().values() if s.kind == 'warehouse']

    def fighters(self, ids, level):
        seats = []
        for char_id in ids:
            sess = NS(char_id=char_id, send=Mock())
            sess.combat = NS(is_player=True, store=self.store, sess=sess,
                             dead=False, level=level, cell=100,
                             present=lambda _rc: True, preparing=lambda: False)
            seats.append(sess)
        return seats

    def capture_scene(self, site, seats, harm):
        room = NS(loc=world.location(site.loc), players=seats, npcs={})
        rc = NS(store=self.store, room=room, boss_spot=lambda mob: 'warehouse-test-'+site.key)
        mob = NS(type_id=site.boss, slot=SLOT, hp_max=1000, sp_max=1000,
                 capture_harm=harm, hp=1000, sp=1000)
        for seat in seats:
            seat.combat.rc = rc
            holdings.record_contribution(seat.combat, mob, harm.get(seat.char_id, 0))
        return rc, mob

    def test_all_seven_warehouses_use_damage_ranking_and_settle_each_cycle_once(self):
        self.assertEqual(len(self.sites()), 7)
        self.assertEqual((holdings.table().squad, holdings.BASE_SQUAD), (2, 3))
        own = [self.cid, self.supporters()[0]['char']]
        account, _ = self.store.register('warehouse-rival', 'test-only')
        rival, _ = self.store.create_character(account, 'WarehouseRival', 0, '1')
        rival_clan = self.store.clan_create(rival, 'Rival clan', 'warehouse-rival', '', None)
        rivals = [rival, self.supporters(rival_clan)[0]['char']]
        for site in self.sites():
            with self.subTest(site=site.key):
                seats = self.fighters(own + rivals, site.min_level)
                rc, mob = self.capture_scene(site, seats,
                    {**dict.fromkeys(own, 1), **dict.fromkeys(rivals, 500)})
                mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                with patch.object(holdings, 'refresh'):
                    self.assertEqual(holdings.settle(rc, mob), 'capture')
                held = self.store.holding(site.key)
                self.assertEqual((held['clan_id'], held['by_char']), (rival_clan, rival))
                self.assertIsNone(holdings.settle(rc, mob))
                mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                self.assertIsNone(holdings.settle(rc, mob))
                self.assertEqual(self.store.holding(site.key)['since'], held['since'])

    def test_eligibility_is_checked_at_hit_and_not_retroactively_at_death(self):
        own = [self.cid, self.supporters()[0]['char']]
        cases = ('one', 'predead', 'low', 'high', 'no_damage', 'duplicate',
                 'dead_after', 'away_after', 'left_clan_after', 'no_killer')
        for site in self.sites():
            for index, case in enumerate(cases):
                with self.subTest(site=site.key, case=case), patch('bosses.clock', return_value=SLOT+index*86400+1):
                    seats = self.fighters(own, site.min_level)
                    harm = dict.fromkeys(own, 10)
                    if case == 'one': harm.pop(own[-1])
                    if case == 'predead': seats[-1].combat.dead = True
                    if case == 'low': seats[-1].combat.level -= 1
                    if case == 'high': seats[-1].combat.level = (site.max_level or 20)+1
                    if case == 'no_damage': harm[own[-1]] = 0
                    if case == 'duplicate': seats = seats[:1]+seats[:1]
                    rc, mob = self.capture_scene(site, seats, harm)
                    mob.slot = SLOT+index*86400
                    if case == 'dead_after': seats[-1].combat.dead = True
                    if case == 'away_after': rc.room.players = []
                    if case == 'left_clan_after': self.store.clan_member_remove(own[-1], self.clan)
                    killer = None if case == 'no_killer' else seats[0].combat
                    mob.capture = holdings.snapshot(rc, mob, killer)
                    valid = case in ('dead_after', 'away_after', 'left_clan_after', 'no_killer') or case == 'high' and site.max_level is None
                    with patch.object(holdings, 'refresh'):
                        self.assertEqual(holdings.settle(rc, mob), 'capture' if valid else 'none')
                    self.assertEqual(self.store.holding(site.key) is not None, valid)
                    if case == 'left_clan_after': self.store.clan_member_add(own[-1], self.clan, 0, '')

    def test_return_home_and_regeneration_do_not_erase_the_first_warehouse_contributor(self):
        own = [self.cid, self.supporters()[0]['char']]
        for site in self.sites():
            with self.subTest(site=site.key):
                seats = self.fighters(own, site.min_level)
                rc, mob = self.capture_scene(site, seats, {own[1]: 700})
                rc.push_vitals = Mock()
                mob.hp = mob.sp = 500
                combat.RoomCombat.mob_recover(rc, mob)
                combat.RoomCombat.regen_mob(rc, mob, 10**9)
                self.assertEqual((mob.hp, mob.sp), (500, 500))
                self.assertEqual(mob.capture_harm, {own[1]: 700})
                rc.push_vitals.assert_not_called()
                mob.capture_harm[own[0]] = 100
                holdings.record_contribution(seats[0].combat, mob, 100)
                mob.hp = 0
                mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                with patch.object(holdings, 'refresh'):
                    self.assertEqual(holdings.settle(rc, mob), 'capture')
                self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)

    def test_halfa_south_and_north_have_identical_mixed_level_capture_rules(self):
        own = [self.cid, self.supporters()[0]['char']]
        for site in (holdings.site('wh_sever'), holdings.site('wh_ug')):
            for index, helper_level in enumerate((12, 16, 17)):
                with self.subTest(site=site.key, levels=(12, helper_level)), \
                        patch('bosses.clock', return_value=SLOT+index*86400+1):
                    seats = self.fighters(own, 12)
                    seats[1].combat.level = helper_level
                    rc, mob = self.capture_scene(site, seats, dict.fromkeys(own, 100))
                    mob.slot = SLOT+index*86400
                    mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                    with patch.object(holdings, 'refresh'):
                        self.assertEqual(holdings.settle(rc, mob),
                                         'capture' if helper_level == 12 else 'none')
                    self.assertEqual(self.store.holding(site.key) is not None, helper_level == 12)

    def test_warehouse_defenders_are_passive_but_retaliate_against_the_owner(self):
        member = self.supporters()[0]['char']
        owner, outsider = [s.combat for s in self.fighters((member, 999999), 20)]
        for site in self.sites():
            self.store.holding_set(site.key, self.clan, 'admin')
            for kind in (site.boss, *site.guards):
                with self.subTest(site=site.key, type_id=kind):
                    rc = combat.RoomCombat.__new__(combat.RoomCombat)
                    rc.store = self.store
                    rc.room = NS(loc=world.location(site.loc))
                    rc.set_ws = Mock()
                    mob = mobs.Mob(123, kind, owner.cell)
                    rc.fighters = lambda: [owner]
                    self.assertTrue(holdings.warehouse_defender_passive(rc, mob, owner))
                    self.assertFalse(holdings.defender_friendly(rc, mob, owner))
                    self.assertIsNone(rc.nearest_fighter(mob.cell, 20, mob))
                    rc.aggro(mob, owner, t=100)
                    self.assertIsNone(mob.target)
                    rc.set_ws.assert_not_called()
                    rc.fighters = lambda: [owner, outsider]
                    self.assertIs(rc.nearest_fighter(mob.cell, 20, mob), outsider)
                    rc.aggro(mob, outsider, t=100)
                    self.assertIs(mob.target, outsider)
                    mob.target = None
                    with patch.object(combat, 'now', return_value=100):
                        rc.after_hostile(owner, mob)
                    self.assertIs(mob.target, owner)
                    self.store.holding_clear(site.key, 'admin')
                    self.assertFalse(holdings.warehouse_defender_passive(rc, mob, owner))
                    self.store.holding_set(site.key, self.clan, 'admin')
        self.assertTrue(self.store.clan_member_remove(member, self.clan))
        self.assertFalse(holdings.warehouse_defender_passive(rc, mob, owner))

    def test_warehouse_passivity_does_not_cover_unrelated_mobs_or_private_clones(self):
        site = self.sites()[0]
        self.store.holding_set(site.key, self.clan, 'admin')
        owner = self.fighters((self.cid,), 20)[0].combat
        rc = NS(store=self.store, room=NS(loc=world.location(site.loc)))
        self.assertFalse(holdings.warehouse_defender_passive(rc, mobs.Mob(1, 82, 100), owner))
        owner.store = object()
        self.assertFalse(holdings.warehouse_defender_passive(rc, mobs.Mob(2, site.boss, 100), owner))


if __name__ == '__main__':
    run_cases(WarehouseCaptureRules)
