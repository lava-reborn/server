"""One shared deadline: A 3s, P 4.5s, G 6s, after commitment."""
import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import battle_medicine
import combat
import inventory
import items
import protocol
import progression
from test_healing_completion import HealingCompletion
from testkit import run_cases


class BattleMedicineCooldown(unittest.IsolatedAsyncioTestCase):
    def fixture(self, type_id=7100):
        result = HealingCompletion().fixture(type_id)
        if items.premium(type_id):
            result[1].premium = 1
            result[1].set_skill(progression.MEDICINE, 10)
        return result

    def use(self, f):
        return HealingCompletion().start(f)

    async def test_each_battle_model_consumes_exactly_one_dose_in_war_and_peace(self):
        for type_id in items.catalogue():
            if not items.battle_medicine(type_id):
                continue
            si = items.params_of(type_id)
            for war in (True, False):
                with self.subTest(type_id=type_id, war=war):
                    f, ch, room, consumed = self.fixture(type_id)
                    ch.set_skill(progression.MEDICINE, 10)
                    room.ws = war
                    ch.sp = 1
                    row = f.store.item(1)
                    uses = si.get('use_count', 1)
                    count = 10 if items.heapable(type_id) else 1
                    row.update(use_count=uses, count=count)
                    f.store.update_item = lambda uniq, **fields: row.update(fields)
                    f.sess.inv.push_di = lambda row: None
                    with patch.object(combat, 'now', return_value=100):
                        f.heal_now(*self.use(f))
                    self.assertEqual(f.ap, 100 - (si['heal_cost'] if war else 0))
                    remaining = 0 if consumed else row['count'] * row['use_count']
                    self.assertEqual(remaining, count * uses - 1)
                    self.assertEqual(battle_medicine.remaining_ms(f.store, 1, 100),
                                     int(1000 * battle_medicine.duration(type_id)) if war else 0)

    async def test_skill_gate_and_full_patient_at_start_and_completion(self):
        for type_id in (6047, 6059, 6902, 6071):
            for war in (False, True) if items.battle_medicine(type_id) else (False,):
                for case in ('low', 'skill_drop', 'full', 'topped_up', 'stamina_only'):
                    with self.subTest(type_id=type_id, war=war, case=case):
                        f, ch, room, used = self.fixture(type_id)
                        room.ws = war
                        ch.set_skill(progression.MEDICINE, 7 if case == 'low' else 8)
                        ch.hp = ch.hp_max if case in ('full', 'stamina_only') else 1
                        ch.sp = 1 if case == 'stamina_only' else ch.sp_max
                        acks, messages = [], []
                        f.ack, f.sess.answer = acks.append, messages.append
                        if case in ('low', 'full'):
                            combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
                            self.assertIsNone(f.healing)
                            self.assertEqual(acks, [inventory.RES_LEVEL if case == 'low'
                                                    else inventory.RES_UNWORDED])
                        else:
                            args = self.use(f)
                            if case == 'skill_drop':
                                ch.set_skill(progression.MEDICINE, 7)
                            if case == 'topped_up':
                                ch.hp = ch.hp_max
                            f.heal_now(*args)
                            if case == 'stamina_only':
                                self.assertGreater(ch.sp, 1)
                                self.assertEqual(used, [1])
                                continue
                            self.assertIn(('actionCancel', dict(release=1)), f.frames)
                        notices = [p['message'] for cmd, p in f.frames if cmd == 'medicineNotice']
                        if case in ('full', 'topped_up'):
                            self.assertFalse(messages)
                            self.assertEqual(len(notices), 1)
                            self.assertIn('полностью', notices[0])
                        else:
                            self.assertTrue(messages)
                            self.assertFalse(notices)
                        self.assertEqual((used, f.ap), ([], 100))
                        self.assertEqual(battle_medicine.remaining_ms(f.store, 1, combat.now()), 0)

    async def test_afro_dose_sets_three_seconds_and_switching_to_gold_cannot_bypass_it(self):
        f, ch, room, used = self.fixture(6055)
        room.ws = True
        with patch.object(combat, 'now', return_value=100):
            f.heal_now(*self.use(f))
        self.assertEqual(used, [1])
        self.assertEqual(battle_medicine.remaining_ms(f.store, 1, 100), 3000)
        f.store.item(1)['type_id'] = 7100
        with patch.object(combat, 'now', return_value=102):
            self.assertEqual(combat.Fighter.medicine_cooldown_blocked(f, 7100), 1000)
        self.assertEqual(battle_medicine.remaining_ms(f.store, 1, 103), 0)

    def test_all_live_currency_variants_have_their_expected_duration(self):
        for type_id, (root, name) in items.catalogue().items():
            if not items.battle_medicine(type_id):
                continue
            with self.subTest(type_id=type_id):
                expected = 4.5 if items.premium(type_id) else (3 if name.endswith('_A') else 6)
                self.assertEqual(battle_medicine.duration(type_id), expected)

    async def test_success_starts_only_after_dose_commits_and_expires_at_six_seconds(self):
        f,ch,room,used=self.fixture()
        room.ws=True
        with patch.object(combat,'now',return_value=100):
            args=self.use(f)
            self.assertEqual(battle_medicine.remaining_ms(f.store,1,100),0)
            f.heal_now(*args)
        self.assertEqual(used,[1])
        self.assertEqual(battle_medicine.remaining_ms(f.store,1,100),6000)
        self.assertEqual(battle_medicine.remaining_ms(f.store,1,105.999),1)
        self.assertEqual(battle_medicine.remaining_ms(f.store,1,106),0)
        self.assertEqual(f.frames[-1],('medCooldown',dict(time_ms=6000,description=battle_medicine.DESCRIPTION)))

    async def test_shared_by_all_battle_items_and_rejection_keeps_aim_ap_and_dose(self):
        f,ch,room,used=self.fixture()
        ch.premium = 1
        ch.set_skill(progression.MEDICINE, 10)
        room.ws=True
        with patch.object(combat,'now',return_value=100):
            f.heal_now(*self.use(f))
        row=f.store.item(1)
        for type_id in (t for t in items.catalogue() if items.battle_medicine(t)):
            row['type_id']=type_id
            f.ap=100
            aim=object()
            f.aim=aim
            revision=f.action_revision
            ordered=[]
            f.ack=lambda res:ordered.append(('ack',res))
            f.sess.send=lambda name,**p:ordered.append((name,p))
            with patch.object(combat,'now',return_value=101):
                combat.Fighter.use_heal(f,dict(obj='1'),inventory.USE_IDLE)
            self.assertEqual(ordered[0],('ack',inventory.RES_NOT_READY))
            self.assertEqual(ordered[1][0],'medCooldown')
            self.assertEqual((f.ap,used),(100,[1]))
            self.assertIs(f.aim,aim)
            self.assertEqual(f.action_revision,revision)
            f.aim=None

    async def test_no_cooldown_for_peace_use_or_cancelled_or_failed_heal(self):
        for mode in ('peace','cancelled','dead','no_ap'):
            f,ch,room,used=self.fixture()
            room.ws=mode!='peace'
            with patch.object(combat,'now',return_value=100):
                args=self.use(f)
                if mode=='cancelled':
                    combat.Fighter.cancel_pending(f)
                else:
                    if mode=='dead':
                        f.dead=True
                    if mode=='no_ap':
                        f.ap=0
                    f.heal_now(*args)
            self.assertEqual(battle_medicine.remaining_ms(f.store,1,100),0,mode)
            self.assertEqual(used,[1] if mode=='peace' else [],mode)

    async def test_reconnect_room_change_and_reflash_snapshot_keep_deadline(self):
        f,ch,room,used=self.fixture()
        with patch.object(combat,'now',return_value=100):
            battle_medicine.start(f.store,1,100)
        replacement,_,_,_=self.fixture()
        replacement.store=f.store
        replacement.rc=None
        with patch.object(combat,'now',return_value=101):
            combat.Fighter.resend_room(replacement,resumed=True)
            self.assertEqual(combat.Fighter.medicine_cooldown_blocked(replacement,7101),5000)
        self.assertEqual(replacement.frames[-1][1]['time_ms'],5000)
        self.assertEqual(battle_medicine.remaining_ms(f.store,2,101),0)
        self.assertEqual(combat.Fighter.medicine_cooldown_blocked(replacement,6043),False)

    async def test_expiry_callback_cannot_remove_a_newer_deadline(self):
        store=NS()
        callbacks=[]
        loop=NS(call_later=lambda delay,fn:callbacks.append((delay,fn)))
        with patch.object(battle_medicine.asyncio,'get_running_loop',return_value=loop):
            battle_medicine.start(store,1,100)
            battle_medicine.start(store,1,106)
        self.assertEqual([delay for delay,_ in callbacks],[6,6])
        callbacks[0][1]()
        self.assertEqual(battle_medicine.remaining_ms(store,1,106),6000)
        callbacks[1][1]()
        self.assertEqual(store._battle_medicine_deadlines,{})

    async def test_new_frame_keeps_russian_hint_and_millisecond_precision(self):
        source=protocol.encode('medCooldown',time_ms=2100,description=battle_medicine.DESCRIPTION)
        command=protocol.decode(source)
        self.assertEqual(command[0],'medCooldown')
        self.assertEqual(command[1]['time_ms'],2100)
        self.assertEqual(command[1]['description'],battle_medicine.DESCRIPTION)

    async def test_p_dose_commits_one_of_five_and_sets_shared_4500ms_deadline(self):
        f,ch,room,used=self.fixture(6067)
        room.ws=True
        row=f.store.item(1)
        row['use_count']=5
        ch.sp=1
        hp,sp=ch.hp,ch.sp
        f.store.update_item=lambda uniq,**values: row.update(values)
        f.sess.inv.push_di=lambda row:None
        with patch.object(combat,'now',return_value=100):
            args=self.use(f)
            self.assertEqual(battle_medicine.remaining_ms(f.store,1,100),0)
            f.heal_now(*args)
        self.assertEqual((row['use_count'],used,f.ap),(4,[],93))
        self.assertGreater(ch.hp,hp)
        self.assertGreater(ch.sp,sp)
        self.assertEqual(battle_medicine.remaining_ms(f.store,1,100),4500)
        self.assertEqual(f.frames[-1][1]['time_ms'],4500)
        for type_id in (6055,6067,7100):
            with patch.object(combat,'now',return_value=104.499):
                self.assertEqual(combat.Fighter.medicine_cooldown_blocked(f,type_id),1)
        replacement,_,_,_=self.fixture(6067)
        replacement.store=f.store
        replacement.rc=None
        with patch.object(combat,'now',return_value=102):
            combat.Fighter.resend_room(replacement,resumed=True)
        self.assertEqual(replacement.frames[-1][1]['time_ms'],2500)
        self.assertEqual(battle_medicine.remaining_ms(f.store,1,104.5),0)

    async def test_p_refuses_without_status_or_medicine_and_rechecks_at_completion(self):
        for mode in ('no_status','no_skill','expired_before_commit'):
            f,ch,room,used=self.fixture(6071)
            room.ws=True
            hp,ap=ch.hp,f.ap
            if mode=='no_status': ch.premium=0
            if mode=='no_skill': ch.set_skill(progression.MEDICINE,7)
            if mode=='expired_before_commit':
                args=self.use(f)
                ch.premium=0
                f.heal_now(*args)
            else:
                combat.Fighter.use_heal(f,dict(obj='1'),inventory.USE_IDLE)
                self.assertIsNone(f.healing)
            self.assertEqual((ch.hp,f.ap,used),(hp,ap,[]),mode)
            self.assertEqual(battle_medicine.remaining_ms(f.store,1,combat.now()),0)

    async def test_committed_dose_keeps_cooldown_after_notification_failure(self):
        for stage in ('broadcast', 'push_di', 'push_status'):
            with self.subTest(stage=stage):
                f, ch, room, used = self.fixture(6072)
                room.ws = True
                row = f.store.item(1)
                row['use_count'] = 1 if stage == 'push_status' else 5
                f.store.update_item = lambda _, **fields: row.update(fields)
                hp = ch.hp
                args = self.use(f)
                recipient = room if stage == 'broadcast' else f.sess.inv
                with patch.object(recipient, stage, create=True, side_effect=ConnectionError), \
                        patch.object(combat, 'now', return_value=100):
                    with self.assertRaises(ConnectionError):
                        f.heal_now(*args)
                self.assertGreater(ch.hp, hp)
                self.assertEqual(f.ap, 100 - items.params_of(6072)['heal_cost'])
                self.assertEqual((used, row['use_count']),
                                 ([1], 1) if stage == 'push_status' else ([], 4))
                self.assertEqual(battle_medicine.remaining_ms(f.store, 1, 100), 4500)

    async def test_p_failed_dose_write_grants_no_healing_ap_cost_or_cooldown(self):
        f,ch,room,used=self.fixture(6070)
        room.ws=True
        row=f.store.item(1)
        row['use_count']=5
        f.store.update_item=lambda *args,**values: (_ for _ in ()).throw(RuntimeError('write failed'))
        hp,ap=ch.hp,f.ap
        args=self.use(f)
        with patch.object(combat.log,'exception'):
            f.heal_now(*args)
        self.assertEqual((ch.hp,f.ap,row['use_count'],used),(hp,ap,5,[]))
        self.assertEqual(battle_medicine.remaining_ms(f.store,1,combat.now()),0)


if __name__=='__main__':
    run_cases(BattleMedicineCooldown)
