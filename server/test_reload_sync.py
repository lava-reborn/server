"""Reload replacement, atomic ammunition and AP, and stale callback rejection.

PROTOCOL.md action ordering applies to reloads too. Use real Inventory and
Session transactions with SQLite in memory; execute saved timer callbacks,
without sockets, AI, sleeps or a game simulation.
"""
import asyncio
import logging
import os
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
logging.disable(logging.CRITICAL)

import accounts
import combat
import inventory
import items
import progression
import server
from test_quest_state import session
from testkit import run_cases


class PmmMagazine(unittest.TestCase):
    def test_all_pmm_versions_change_only_capacity(self):
        for t, level in ((7055, 2), (7056, 4), (7057, 5), (7058, 2)):
            with self.subTest(type=t):
                with patch.dict(items.PMM_CLIP_SIZES, {}, clear=True):
                    before = items.params_of(t)
                after = items.params_of(t)
                self.assertEqual(max(after['need_skills']), level)
                self.assertEqual(before['clip_size'], 3)
                self.assertEqual(after['clip_size'], 10)
                self.assertEqual(items.static_info(t)[1]['clip_size'], 10)
                self.assertEqual({k: v for k, v in after.items() if k != 'clip_size'},
                                 {k: v for k, v in before.items() if k != 'clip_size'})


class ReloadSync(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        previous = server.STORE
        server.STORE = self.store
        self.addCleanup(setattr, server, 'STORE', previous)
        self.addCleanup(self.store.close)
        account, _ = self.store.register('reload-unit', 'local-password')
        cid, _ = self.store.create_character(account, 'reload-unit', 0, '1')
        self.s = session(self.store, char_id=cid)
        self.s.char = progression.Character.load(self.store, cid)
        for skill in self.s.char.skill:
            skill[0] = 20
        for spec in self.s.char.spec:
            spec[0] = 5
        self.s.char.recalc()
        self.s.char.save(self.store)
        self.s.active = self.store.character(cid)
        self.s.room = None
        self.s.loc = NS(id=49, spawns=[], war=True, width=64, height=64)
        self.s.on_map = False
        self.s.walk = None
        self.s.fee_shown, self.s.skill_shown = {}, {}
        self.s.count_bag = lambda: None
        self.s.answer = lambda message: self.frames.append(('message', message))
        self.frames = []
        self.s.send = lambda cmd, **p: self.frames.append((cmd, p))
        room = NS(ws=True, broadcast=lambda frame, **kw: self.frames.append(frame))
        target = NS(is_player=False, cell=1)
        rc = NS(room=room, actor=lambda _: target, set_ws=lambda _: None)
        self.f = NS(sess=self.s, store=self.store, rc=rc, ap=100, dead=False, cell=0, eid=0,
                    aim=None, strike=None, healing=None, reloading=None,
                    action_revision=0, walk_ap=None, preparing=lambda: False,
                    character=lambda: self.s.char,
                    ack=lambda res: self.s.send('cmdAck', res=res))
        self.s.combat = self.f
        self.f.prepare_weapon = lambda *args: combat.Fighter.prepare_weapon(self.f, *args)
        self.f.c_ap = lambda: combat.Fighter.c_ap(self.f)
        self.f.primary_changed = lambda: combat.Fighter.primary_changed(self.f)
        self.f.refuse_no_ap = lambda: combat.Fighter.refuse_no_ap(self.f)
        self.f.fire_now = lambda *args: None
        self.f.heal_now = lambda *args: None
        self.gun = self.give(25636, slot=inventory.PRIMARY)
        self.ammo_type = items.params_of(25636)['comp_array'][0]
        self.ammo = self.give(self.ammo_type, count=50)

    async def asyncTearDown(self):
        combat.Fighter.cancel_timers(self.f)

    def give(self, t, **changes):
        fields = inventory.new_fields(t)
        root = fields.pop('root')
        fields.update(slot=inventory.BAG)
        fields.update(changes)
        return self.store.create_item(self.s.char_id, t, root, **fields)

    def start(self):
        self.frames.clear()
        with patch.object(inventory.pace, 'paced', return_value=3600):
            self.s.inv.use_load(dict(obj=inventory.oid_of(self.gun), target=inventory.oid_of(self.ammo)))
        self.assertIsNotNone(self.f.reloading)
        timer = self.f.reloading
        return timer._callback, timer._args

    def invoke(self, saved):
        saved[0](*saved[1])

    def resources(self):
        gun, ammo = self.store.item(self.gun['uniq']), self.store.item(self.ammo['uniq'])
        return gun['ammo_count'], ammo['count'] if ammo else 0, self.f.ap

    async def test_stationary_reclicks_during_reload_keep_one_payment(self):
        self.s.room = self.f.rc.room
        self.s.room.loc = self.s.loc
        self.s.room.players = {self.s: None}
        self.s.room.npcs = {}
        self.s.passage = None
        self.s.barter = NS(moved=lambda: None)
        self.s.arm_passage = lambda length: None
        self.f.moved = lambda cells: combat.Fighter.moved(self.f, cells)
        saved = self.start()
        self.frames.clear()
        for _ in range(100):
            self.s.move_in_location(dict(path=[0]))
        self.assertEqual(self.frames, [('cmdAck', dict(res=0, walk_stopped=1))] * 100)
        self.assertEqual(self.resources(), (0, 50, 100))
        self.invoke(saved)
        self.invoke(saved)
        params = items.params_of(self.gun['type_id'])
        clip = params['clip_size']
        self.assertEqual(self.resources(), (clip, 50 - clip, 100 - params['reload_cost']))

    async def test_completion_consumes_ammo_and_ap_once_after_the_deadline(self):
        saved = self.start()
        self.assertEqual(self.resources(), (0, 50, 100))
        self.invoke(saved)
        clip = items.params_of(25636)['clip_size']
        cost = items.params_of(25636)['reload_cost']
        self.assertEqual(self.resources(), (clip, 50 - clip, 100 - cost))
        self.assertEqual([p['res'] for n, p in self.frames if n == 'cmdAck'], [0])
        self.invoke(saved)
        self.assertEqual(self.resources(), (clip, 50 - clip, 100 - cost))

    async def test_context_reload_charges_only_the_selected_inactive_weapon_once(self):
        primary = self.gun
        info = items.params_of(25636)
        for slot in (inventory.SECONDARY, inventory.BAG):
            with self.subTest(slot=slot):
                self.gun = self.give(25636, slot=slot)
                _, ammo, ap = self.resources()
                saved = self.start()
                self.invoke(saved)
                self.invoke(saved)
                clip = info['clip_size']
                self.assertEqual(self.resources(), (clip, ammo - clip, ap - info['reload_cost']))
                self.assertEqual(self.store.item(primary['uniq'])['ammo_count'], 0)
                self.assertEqual(self.store.item(self.gun['uniq'])['slot'], slot)

    async def test_vityaz_loads_each_active_calibre_quality_and_keeps_saved_magazines(self):
        for ammo_type in (6092, 6104, 6116, 6128, 6140, 6152, 6164, 6189):
            for loaded in (0, 7):
                with self.subTest(ammo=ammo_type, loaded=loaded):
                    self.store.delete_item(self.gun['uniq'])
                    self.store.delete_item(self.ammo['uniq'])
                    self.ammo_type = ammo_type
                    self.gun = self.give(7071, slot=inventory.PRIMARY,
                                         ammo_type=ammo_type, ammo_count=loaded)
                    self.ammo = self.give(ammo_type, count=100)
                    self.f.ap = 100
                    before = self.resources()
                    saved = self.start()
                    self.assertEqual(self.resources(), before)
                    self.invoke(saved)
                    p = items.params_of(7071)
                    expected = (p['clip_size'], 100 - (p['clip_size'] - loaded),
                                100 - p['reload_cost'])
                    self.assertEqual(self.resources(), expected)
                    self.assertEqual(self.store.item(self.gun['uniq'])['ammo_type'], ammo_type)
                    self.invoke(saved)
                    self.assertEqual(self.resources(), expected)

    async def test_vityaz_refuses_wrong_calibre_and_disabled_rounds_without_consumption(self):
        self.store.delete_item(self.gun['uniq'])
        self.gun = self.give(7071, slot=inventory.PRIMARY, ammo_type=6104, ammo_count=7)
        for ammo_type, result in ((6107, inventory.RES_WRONG_AMMO), (6176, inventory.RES_REFUSED)):
            with self.subTest(ammo=ammo_type):
                self.store.delete_item(self.ammo['uniq'])
                self.ammo = self.give(ammo_type, count=100)
                before = self.resources()
                self.frames.clear()
                self.s.inv.use_load(dict(obj=inventory.oid_of(self.gun),
                                         target=inventory.oid_of(self.ammo)))
                self.assertIsNone(self.f.reloading)
                self.assertEqual(self.resources(), before)
                self.assertEqual([p['res'] for n, p in self.frames if n == 'cmdAck'], [result])

    async def test_existing_pmm_instances_reload_to_ten_without_free_rounds(self):
        for t in (7055, 7056, 7057, 7058):
            for loaded in (0, 3, 7, 9):
                with self.subTest(type=t, loaded=loaded):
                    self.store.delete_item(self.gun['uniq'])
                    self.store.delete_item(self.ammo['uniq'])
                    self.ammo_type = items.params_of(t)['comp_array'][0]
                    self.gun = self.give(t, slot=inventory.PRIMARY,
                                         ammo_type=self.ammo_type, ammo_count=loaded)
                    self.ammo = self.give(self.ammo_type, count=20)
                    self.f.ap = 100
                    saved = self.start()
                    self.invoke(saved)
                    self.assertEqual(self.resources(),
                                     (10, 20 - (10 - loaded), 100 - items.params_of(t)['reload_cost']))
                    self.assertEqual([p['res'] for n, p in self.frames if n == 'cmdAck'], [0])
                    before = self.resources()
                    self.invoke(saved)
                    self.assertEqual(self.resources(), before)

    async def test_switch_and_movement_cancel_without_ammo_or_ap_consumption(self):
        for action in ('switch', 'move'):
            with self.subTest(action=action):
                saved = self.start()
                if action == 'switch':
                    combat.Fighter.primary_changed(self.f)
                else:
                    self.s.walk = ([0, 1], asyncio.get_running_loop().time())
                    combat.Fighter.moved(self.f, [0, 1])
                    self.s.walk = None
                self.invoke(saved)
                self.assertEqual(self.resources(), (0, 50, 100))
                self.assertIsNone(self.f.reloading)
                self.assertIsNone(self.f.reload_plan)
                self.assertTrue(any(n == 'actionCancel' for n, _ in self.frames))

    async def test_accepted_healing_replaces_reload_and_rejected_medicine_preserves_it(self):
        saved = self.start()
        combat.Fighter.use_heal(self.f, dict(obj='invalid'), inventory.USE_IDLE)
        self.assertIsNotNone(self.f.reloading)
        medicine = self.give(6055)
        self.s.char.hp = 1
        combat.Fighter.use_heal(self.f, dict(obj=inventory.oid_of(medicine)), inventory.USE_IDLE)
        self.assertIsNone(self.f.reloading)
        self.assertIsNotNone(self.f.healing)
        self.invoke(saved)
        self.assertEqual(self.resources(), (0, 50, 100))

    async def test_accepted_shot_replaces_reload_using_only_previously_loaded_rounds(self):
        self.store.update_item(self.gun['uniq'], ammo_count=1, ammo_type=self.ammo_type)
        saved = self.start()
        combat.Fighter.use_fire(self.f, dict(obj=inventory.oid_of(self.gun), target='100000001'))
        self.assertIsNone(self.f.reloading)
        self.assertIsNotNone(self.f.aim)
        self.invoke(saved)
        self.assertEqual(self.resources(), (1, 50, 100))

    async def test_rejected_reload_and_empty_shot_do_not_cancel_existing_reload(self):
        saved = self.start()
        timer = self.f.reloading
        self.s.inv.use_load(dict(obj=inventory.oid_of(self.gun), target='invalid'))
        combat.Fighter.use_fire(self.f, dict(obj=inventory.oid_of(self.gun), target='100000001'))
        self.assertIs(self.f.reloading, timer)
        self.assertFalse(timer.cancelled())
        self.invoke(saved)
        self.assertGreater(self.resources()[0], 0)

    async def test_failed_completion_rolls_back_inputs_without_a_second_ack(self):
        saved = self.start()
        original = self.store.update_item
        def fail(uniq, **fields):
            original(uniq, **fields)
            if uniq == self.gun['uniq']:
                raise RuntimeError('failed after ammunition was changed')
        with patch.object(self.store, 'update_item', side_effect=fail):
            self.invoke(saved)
        self.assertEqual(self.resources(), (0, 50, 100))
        self.assertEqual([p['res'] for n, p in self.frames if n == 'cmdAck'], [0])
        self.assertFalse(any(n.startswith('ss_') for n, _ in self.frames))

    async def test_reload_does_not_use_quest_transaction_or_copy_character(self):
        saved = self.start()
        with patch.object(self.s, 'quest_write', side_effect=AssertionError('quest path used')):
            self.invoke(saved)
        self.assertGreater(self.resources()[0], 0)

    async def test_unconfirmed_commit_discards_frames_and_closes_safely(self):
        saved = self.start()
        raw = self.store.db.raw
        def commit():
            raw.commit()
            raise ConnectionError('commit reply lost')
        proxy = NS(commit=commit, rollback=raw.rollback)
        with patch.object(type(self.store.db), 'raw', property(lambda db: proxy)), \
                patch.object(self.s, 'close') as closed:
            self.invoke(saved)
        closed.assert_called_once_with(force=True)
        self.assertFalse(any(n.startswith('ss_') for n, _ in self.frames))
        self.assertEqual(len([n for n, _ in self.frames if n == 'cmdAck']), 1)
        self.assertIsNone(self.f.reload_plan)

    async def test_changed_ammunition_owner_cannot_be_consumed(self):
        saved = self.start()
        self.store.update_item(self.ammo['uniq'], slot=inventory.BANK)
        self.invoke(saved)
        self.assertEqual(self.resources(), (0, 50, 100))

    async def test_insufficient_ap_refuses_reload_without_replacing_aim(self):
        timer = asyncio.get_running_loop().call_later(3600, lambda: None)
        self.f.aim = timer
        self.f.ap = 0
        self.s.inv.use_load(dict(obj=inventory.oid_of(self.gun), target=inventory.oid_of(self.ammo)))
        self.assertIs(self.f.aim, timer)
        self.assertFalse(timer.cancelled())
        self.assertIsNone(self.f.reloading)
        self.assertEqual(self.resources(), (0, 50, 0))
        self.assertEqual(self.frames[0], ('cmdAck', dict(res=inventory.RES_NO_AP)))

    async def test_old_callback_cannot_finish_a_new_reload(self):
        old = self.start()
        combat.Fighter.primary_changed(self.f)
        current = self.start()
        timer = self.f.reloading
        self.invoke(old)
        self.assertIs(self.f.reloading, timer)
        self.assertEqual(self.resources(), (0, 50, 100))
        self.invoke(current)
        clip = items.params_of(25636)['clip_size']
        self.assertEqual(self.resources()[:2], (clip, 50 - clip))


if __name__ == '__main__':
    run_cases(PmmMagazine, ReloadSync)
