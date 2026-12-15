"""Cancellation before completion; committed attack recovery after completion."""
from types import SimpleNamespace as NS
import unittest
import math
from unittest.mock import patch

import action_animation
import combat
import inventory
import items
import test_release_battle as battle_fixtures
from testkit import run_cases


class ActionRecovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=battle_fixtures.BattleFixes()
        await self.case.asyncSetUp()
        self.a,self.b,_=self.case.players
        self.b.pos=5
        self.gun=self.a.inv.create(25566,slot=inventory.PRIMARY)
        self.a.inv.look = 0
        self.ammo=items.params_of(25566)['comp_array'][0]
        self.case.store.update_item(self.gun['uniq'],ammo_count=8,ammo_type=self.ammo)

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def start_shot(self):
        with self.case.at(100):
            self.a.combat.use_fire(dict(obj=inventory.oid_of(self.gun),target='1%08x'%self.b.pid))
        timer=self.a.combat.aim
        self.assertIsNotNone(timer)
        callback,args,when=timer._callback,timer._args,timer.when()
        return timer,callback,args,when

    def complete_shot(self):
        timer,callback,args,when=self.start_shot()
        timer.cancel()
        with self.case.at(when):
            callback(*args)
        return callback,args,when

    async def test_only_retries_are_marked_and_keep_refusal(self):
        f = self.a.combat
        req = dict(obj=inventory.oid_of(self.gun), target='1%08x' % self.b.pid)
        _, _, when = self.complete_shot()
        f.recovery_until = when + 0.3  # force an active recovery even for zero-pause models
        ammo = self.case.store.item(self.gun['uniq'])['ammo_count']
        ap = f.ap
        with patch.object(self.a, 'send') as send, self.case.at(when):
            for _ in range(20):
                f.use_fire(req)
            acks = [c.kwargs for c in send.call_args_list if c.args[0] == 'cmdAck']
            self.assertEqual(acks, [dict(res=inventory.RES_NOT_READY, attack_retry=1)] * 20)
        self.assertEqual(f.ap, ap)
        self.assertEqual(self.case.store.item(self.gun['uniq'])['ammo_count'], ammo)
        f.recovery_until = 0
        with patch.object(f.rc, 'actor', return_value=None), patch.object(self.a, 'send') as send:
            with self.case.at(101):
                f.use_fire(req)
                send.assert_called_with('cmdAck', res=inventory.RES_NOT_FOUND, attack_retry=1)
                f.use_fire(dict(req, target='10000ffee'))
                send.assert_called_with('cmdAck', res=inventory.RES_NOT_FOUND)
                f.use_fire(dict(req, obj='ffffffff'))
                send.assert_called_with('cmdAck', res=inventory.RES_NOT_FOUND)
            with self.case.at(103):
                f.use_fire(req)
                send.assert_called_with('cmdAck', res=inventory.RES_NOT_FOUND)

    async def test_aim_can_be_cancelled_by_movement_without_spending_rounds(self):
        timer,callback,args,when=self.start_shot()
        with self.case.at(100.1):
            self.a.move_in_location(dict(path=[0,1]))
            self.assertTrue(timer.cancelled())
            callback(*args)
            self.assertFalse(combat.Fighter.recovering(self.a.combat))
        self.assertEqual(self.case.store.item(self.gun['uniq'])['ammo_count'],8)
        self.assertIsNotNone(self.a.walk)

    async def test_unloading_active_slot_during_aim_does_not_commit_a_dry_burst(self):
        timer, callback, args, when = self.start_shot()
        before_ap = self.a.combat.ap
        before_hp = self.b.character().hp
        before_brk = self.case.store.item(self.gun['uniq'])['brk']
        before_stack = self.a.inv.bag_pieces().get(self.ammo, 0)
        with self.case.at(100.1):
            self.a.inv.use_unload(dict(obj=inventory.oid_of(self.gun)))
        self.assertTrue(timer.cancelled())
        self.assertIsNone(self.a.combat.aim)
        with self.case.at(when):
            callback(*args)
            callback(*args)
        row = self.case.store.item(self.gun['uniq'])
        self.assertEqual((row['ammo_count'], row['brk']), (0, before_brk))
        self.assertEqual(self.a.inv.bag_pieces().get(self.ammo), before_stack + 8)
        self.assertEqual((self.a.combat.ap, self.b.character().hp), (before_ap, before_hp))
        for seat in (self.a, self.b):
            self.assertFalse(any(n == 'faShot' for n, _ in seat.writer.frames))
            self.assertEqual(sum(n == 'actionCancel' and bool(p.get('stop_aim'))
                                 for n, p in seat.writer.frames), 1)

    async def test_unloading_spare_and_an_invalid_request_keep_active_aim(self):
        spare = self.a.inv.create(25566, slot=inventory.SECONDARY)
        self.case.store.update_item(spare['uniq'], ammo_count=2, ammo_type=self.ammo)
        timer, callback, args, when = self.start_shot()
        with self.case.at(100.1):
            for oid in (inventory.oid_of(spare), inventory.oid_of(spare), 'ffffffff'):
                self.a.inv.use_unload(dict(obj=oid))
                self.assertIs(self.a.combat.aim, timer)
                self.assertFalse(timer.cancelled())
        timer.cancel()
        with self.case.at(when):
            callback(*args)
        self.assertEqual(self.case.store.item(spare['uniq'])['ammo_count'], 0)
        self.assertEqual(self.case.store.item(self.gun['uniq'])['ammo_count'], 7)
        self.assertTrue(any(n == 'faShot' for n, _ in self.a.writer.frames))

    async def test_accepted_weapon_swap_cancels_aim_even_after_switching_back(self):
        other=self.a.inv.create(25566,slot=inventory.SECONDARY)
        timer,callback,args,when=self.start_shot()
        before_ap=self.a.combat.ap
        before_hp=self.b.character().hp
        with self.case.at(100.1):
            self.a.inv.ss_move(dict(obj=inventory.oid_of(self.gun),
                                   **{'from':inventory.PRIMARY,'to':inventory.SECONDARY}))
            self.assertTrue(timer.cancelled())
            self.assertIsNone(self.a.combat.aim)
            self.a.inv.ss_move(dict(obj=inventory.oid_of(self.gun),
                                   **{'from':inventory.SECONDARY,'to':inventory.PRIMARY}))
        with self.case.at(when):
            callback(*args)
        self.assertEqual(self.case.store.item(self.gun['uniq'])['ammo_count'],8)
        self.assertEqual(self.a.combat.ap,before_ap)
        self.assertEqual(self.b.character().hp,before_hp)
        self.assertFalse(any(n=='faShot' for n,p in self.a.writer.frames))
        for seat in (self.a,self.b):
            self.assertTrue(any(n=='actionCancel' and p.get('stop_aim')
                                for n,p in seat.writer.frames))

    async def test_ready_weapon_starts_next_aim_immediately_and_replayed_completion_is_inert(self):
        callback, args, when = self.complete_shot()
        before = dict(self.case.store.item(self.gun['uniq']))
        ap = self.a.combat.ap
        with self.case.at(when):
            self.assertFalse(combat.Fighter.recovering(self.a.combat))
            callback(*args)
            self.assertEqual(self.case.store.item(self.gun['uniq']), before)
            self.assertEqual(self.a.combat.ap, ap)
            self.a.combat.use_fire(dict(obj=inventory.oid_of(self.gun), target='1%08x' % self.b.pid))
            timer = self.a.combat.aim
            self.assertIsNotNone(timer)
            self.assertAlmostEqual(timer.when() - when, items.params_of(25566)['fire_times'][0] / 1000)
            self.assertEqual(self.case.store.item(self.gun['uniq']), before)

    async def test_all_firearm_classes_modes_partial_magazines_and_spam_keep_exact_costs(self):
        self.case.store.update_item(self.gun['uniq'], slot=inventory.BAG)
        self.a.char.set_skill(combat.progression.SHOOTING, 18)
        for spec in self.a.char.spec:
            spec[0] = 5
        types = (25566, 25938, 25201, 25803, 24990, 25485)
        self.assertEqual({items.params_of(t)['weapon_type'] for t in types}, set(range(6)))
        clock = 100.0
        for type_id in types:
            gun = self.a.inv.create(type_id, slot=inventory.PRIMARY)
            params = items.params_of(type_id)
            for mode, shots in enumerate(params['fire_mods']):
                if not shots:
                    continue
                for rounds in (1, max(1, shots)):
                    with self.subTest(type=type_id, mode=mode, rounds=rounds):
                        self.case.store.update_item(gun['uniq'], cur_mode=mode, ammo_count=rounds,
                                                   ammo_type=params['comp_array'][0])
                        request = dict(obj=inventory.oid_of(gun), target='00000018f')
                        with self.case.at(clock):
                            self.a.combat.ap = 200
                            self.a.combat.use_fire(request)
                            timer = self.a.combat.aim
                            self.assertIsNotNone(timer)
                            self.assertAlmostEqual(timer.when()-clock, params['fire_times'][mode]/1000)
                            for _ in range(50):
                                self.a.combat.use_fire(request)
                                self.assertIs(self.a.combat.aim, timer)
                            aim = next(v for k,v in reversed(self.a.writer.frames) if k == 'faAim')
                            self.assertEqual(aim['num_shots'], shots if params['weapon_type'] == items.SHOTGUN else min(shots, rounds))
                            callback, args, deadline = timer._callback, timer._args, timer.when()
                            timer.cancel()
                        with self.case.at(deadline):
                            callback(*args)
                            state = dict(self.case.store.item(gun['uniq']))
                            ap = self.a.combat.ap
                            callback(*args)
                            self.assertEqual(self.case.store.item(gun['uniq']), state)
                            self.assertEqual(self.a.combat.ap, ap)
                            self.assertFalse(combat.Fighter.recovering(self.a.combat))
                            self.assertGreaterEqual(ap, 0)
                            self.assertEqual(state['ammo_count'], rounds - (1 if params['weapon_type'] == items.SHOTGUN else min(shots, rounds)))
                        clock = deadline
            self.case.store.update_item(gun['uniq'], slot=inventory.BAG)

    async def test_blade_keeps_600ms_strike_without_extra_240ms_or_replayed_costs(self):
        self.case.store.update_item(self.gun['uniq'], slot=inventory.BAG)
        self.a.char.set_skill(combat.progression.MELEE, 17)
        self.a.char.set_spec(1, 3)
        blade = self.a.inv.create(6241, slot=inventory.PRIMARY)
        cost = items.params_of(6241)['strike_cost']
        self.b.pos = 1
        request = dict(obj=inventory.oid_of(blade), target='1%08x' % self.b.pid)
        clock = 100.0
        for _ in range(2):
            with self.case.at(clock):
                self.a.combat.use_fire(request)
                timer = self.a.combat.strike
                self.assertIsNotNone(timer)
                self.assertAlmostEqual(timer.when() - clock, .600)
                callback, args, deadline = timer._callback, timer._args, timer.when()
                before = self.a.combat.ap
                for _ in range(50):
                    self.a.combat.use_fire(request)
                    self.assertIs(self.a.combat.strike, timer)
            timer.cancel()
            with self.case.at(deadline), patch.object(combat, 'roll', return_value=True):
                callback(*args)
                state = dict(self.case.store.item(blade['uniq']))
                callback(*args)
                self.assertEqual(self.case.store.item(blade['uniq']), state)
                self.assertEqual(self.a.combat.ap, before - cost)
                self.assertFalse(combat.Fighter.recovering(self.a.combat))
            clock = deadline

    async def test_first_and_final_shot_packets_explicitly_release_cosmetic_wait(self):
        self.complete_shot()
        packets = [p for n,p in self.a.writer.frames if n == 'faShot']
        self.assertEqual([p['recovery_ms'] for p in packets if 'recovery_ms' in p], [0, 0])
        self.assertEqual([p['status'] for p in packets], [1, 0])

    async def test_mode_change_during_aim_only_changes_the_next_shot(self):
        params = items.params_of(25566)
        self.case.store.update_item(self.gun['uniq'], cur_mode=2)
        timer, callback, args, when = self.start_shot()
        self.assertAlmostEqual(when - 100, params['fire_times'][2] / 1000)
        self.case.store.update_item(self.gun['uniq'], cur_mode=0)
        self.assertFalse(timer.cancelled())
        timer.cancel()
        with self.case.at(when):
            callback(*args)
            self.assertFalse(combat.Fighter.recovering(self.a.combat))
            self.a.combat.use_fire(dict(obj=inventory.oid_of(self.gun), target='1%08x' % self.b.pid))
            self.assertAlmostEqual(self.a.combat.aim.when() - when, params['fire_times'][0] / 1000)

    async def test_every_released_firearm_and_model_has_zero_extra_pause(self):
        with patch.object(action_animation.Path, 'read_text', side_effect=AssertionError('unexpected IO')):
            for look in (0, 1, 80, 999):
                seat = NS(inv=NS(look=look), active={'sex':0})
                for kind in range(6):
                    for mode in range(3):
                        self.assertEqual(action_animation.duration_ms(seat, {'weapon_type':kind}, 12, mode=mode), 0)
        for t, (root, _name) in items.catalogue().items():
            if root != items.FIRE_ARM or items.acquisition_blocked(t) or items.out_of_game(t):
                continue
            params = items.params_of(t)
            for mode, shots in enumerate(params.get('fire_mods', ())):
                if shots:
                    self.assertEqual(action_animation.duration_ms(self.a, params, shots, mode=mode), 0, (t, mode))
        self.assertEqual(action_animation.duration_ms(self.a, items.params_of(6241)), 0)
        self.assertEqual(action_animation.duration_ms(self.a), action_animation.native_duration_ms(self.a))
        self.assertGreater(action_animation.duration_ms(self.a), 0)

    async def test_fist_waits_for_its_complete_animation_without_charging_a_second_hit(self):
        self.b.pos = 1
        request = dict(obj='0', target='1%08x' % self.b.pid)
        with self.case.at(100):
            self.a.combat.use_fire(request)
            self.assertTrue(combat.Fighter.recovering(self.a.combat))
            self.a.combat.use_fire(request)
            self.a.move_in_location(dict(path=[0, 20]))
        self.assertIsNotNone(self.a.walk)
        result = [p for n, p in self.a.writer.frames if n in ('caHit', 'caMiss')]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['recovery_ms'], action_animation.duration_ms(self.a))
        self.assertEqual(self.a.combat.ap, 195)


    async def test_healing_and_reload_remain_cancellable_before_timer(self):
        for kind in ('heal','reload'):
            with self.subTest(kind=kind):
                self.a.pos=0
                medicine=self.a.inv.create(6055)
                stack=self.a.inv.create(self.ammo,30)
                self.case.store.update_item(self.gun['uniq'],ammo_count=0)
                with self.case.at(100):
                    if kind=='heal':
                        self.a.char.hp = 1
                        self.a.combat.use_heal(dict(obj=inventory.oid_of(medicine)),inventory.USE_IDLE)
                        timer=self.a.combat.healing
                    else:
                        self.a.inv.use_load(dict(obj=inventory.oid_of(self.gun),target=inventory.oid_of(stack)))
                        timer=self.a.combat.reloading
                    self.assertIsNotNone(timer)
                    callback,args=timer._callback,timer._args
                old_med=dict(self.case.store.item(medicine['uniq']))
                old_ammo=dict(self.case.store.item(stack['uniq']))
                with self.case.at(100.1):
                    self.a.move_in_location(dict(path=[0,1]))
                    self.assertTrue(timer.cancelled())
                    callback(*args)
                    self.assertFalse(combat.Fighter.recovering(self.a.combat))
                self.assertEqual(dict(self.case.store.item(medicine['uniq'])),old_med)
                self.assertEqual(dict(self.case.store.item(stack['uniq'])),old_ammo)
                self.assertEqual(self.case.store.item(self.gun['uniq'])['ammo_count'],0)


    async def test_death_or_location_departure_clears_committed_stage(self):
        self.complete_shot()
        with self.case.at(100.51):
            self.a.combat.left()
            self.assertFalse(combat.Fighter.recovering(self.a.combat))
            self.a.combat.recovery_until=200
            self.a.combat.die(self.b.combat)
            self.assertEqual(self.a.combat.recovery_until,0)


    async def test_model_recovery_counts_complete_sequences_without_repeated_io_or_sql(self):
        data=action_animation.sequences()
        with patch.object(self.case.store.db,'execute',side_effect=AssertionError('unexpected SQL')), \
                patch.object(action_animation.Path,'read_text',side_effect=AssertionError('repeated IO')):
            for look,model in data['models'].items():
                seat=NS(inv=NS(look=look),active={'sex':0})
                for kind,params in (('fist',None),('knife',{'blade':True}),
                                    ('pistol',{'weapon_type':items.PISTOL}),
                                    ('rifle',{'weapon_type':items.RIFLE})):
                    for count in (1,3,12):
                        cycles=count if kind in ('pistol','rifle') else 1
                        seq=model.get(kind,data['models']['0'][kind])
                        full=(seq['fire_in']+seq['fire']*cycles+seq['fire_out'])*1000/data['frame_rate']
                        delay=action_animation.native_duration_ms(seat,params,count)
                        self.assertGreaterEqual(delay,full-1e-9)
                        self.assertLess(delay,full+1)
            one=action_animation.native_duration_ms(self.a,{'weapon_type':items.SHOTGUN},1)
            self.assertEqual(action_animation.native_duration_ms(self.a,{'weapon_type':items.SHOTGUN},12),one)
            fallback=NS(inv=NS(look='unknown'),active={'sex':0})
            normal=NS(inv=NS(look=0),active={'sex':0})
            self.assertEqual(action_animation.duration_ms(fallback),action_animation.duration_ms(normal))



if __name__ == "__main__":
    run_cases(ActionRecovery)
