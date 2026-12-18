"""Healing completion guards; isolated characters, no database connections.

The owner's ordinary/battle medicine rule is recorded in PROTOCOL.md.
Verify delayed application, cancelled doses, death and AP at completion;
client bars require the separate Flash check.
"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
sys.path.insert(0, os.path.dirname(__file__))
import combat  # noqa: E402
import inventory  # noqa: E402
import items  # noqa: E402
import progression  # noqa: E402
from testkit import run_cases, healing_fixture, start_healing  # noqa: E402


class PatientSession:
    pass


class HealingCompletion(unittest.IsolatedAsyncioTestCase):

    async def test_insar_sleeping_bag_works_in_combat_and_consumes_one_of_ten_uses(self):
        f, ch, room, used = self.fixture(1289)
        row = f.store.item(1)
        row['use_count'] = 10
        f.store.update_item = lambda _uniq, **fields: row.update(fields)
        f.sess.inv.push_di = lambda _row: None
        room.ws = True
        ch.hp = 1
        ch.sp = 0
        before = ch.vitals()
        args = self.start(f)
        self.assertEqual(row['use_count'], 10)
        f.heal_now(*args)
        after = ch.vitals()
        self.assertEqual(row['use_count'], 9)
        self.assertEqual(used, [])
        self.assertEqual(f.ap, 94)
        self.assertGreater(after['hcur'], before['hcur'])
        self.assertGreater(after['scur'], before['scur'])

    def fixture(self, type_id=6043):
        return healing_fixture(type_id)

    def start(self, f):
        return start_healing(f)

    def other_patient(self, f, hp=25):
        patient = progression.Character()
        patient.hp = hp
        room = f.sess.room
        room.loc = f.sess.loc = NS(width=20, height=20)
        f.cell = 0
        sess = PatientSession()
        sess.room, sess.pos, sess.pid = room, 1, 2
        sess.character = lambda: patient
        target = combat.Fighter(sess)
        room.players = [f.sess, sess]
        f.rc.actor = lambda eid: target if eid == target.eid else None
        return target, patient

    async def test_picodin_reduces_healers_xp_only_at_completion(self):
        for source, percent in ((3201, 50), (3202, 20), (3203, 1),
                                (3205, 50), (3206, 20), (3207, 1)):
            for item, other in ((6043, False), (6043, True), (6055, False), (6055, True)):
                with self.subTest(source=source, item=item, other=other):
                    f, ch, room, used = self.fixture(item)
                    room.ws = item == 6055
                    cost = items.params_of(item)['heal_cost']
                    target, patient = self.other_patient(f, hp=60) if other else (f, ch)
                    before = patient.hp
                    spec = f.healing_spec(patient.vitals())
                    ch.set_spec(spec, 0)
                    boost = NS(source=3561, deadline=20)
                    dose = NS(source=source, deadline=10)
                    f.sess.effects = NS(active={'experience_down': dose, 'experience_up': boost},
                                        clock=lambda: 1)
                    if other:
                        target.sess.effects = NS(active={}, clock=lambda: 1)
                    with patch.object(combat.RNG, 'uniform', side_effect=lambda lo, hi: hi):
                        f.heal_now(1, target, None, cost)
                    self.assertEqual((used, f.ap, patient.hp), ([1], 100 - cost, patient.vitals()['hmax']))
                    total = int((patient.hp - before) * min(2, patient.hp / items.params_of(item)['max_h_rest']))
                    self.assertEqual(ch.skill[progression.MEDICINE][1], (total - total // 2) * percent // 100)
                    self.assertEqual(ch.spec[spec][1], (total // 2) * percent // 100)

    async def test_small_heals_keep_fractions_and_expired_picodin_stops_reducing(self):
        f, ch, room, used = self.fixture()
        f.sess.effects = NS(active={'experience_down': NS(source=3207, deadline=10)}, clock=lambda: 1)
        for _ in range(100):
            ch.hp = ch.vitals()['hmax'] - 1
            f.heal_now(1, f)
        self.assertEqual((len(used), ch.skill[progression.MEDICINE][1]), (100, 1))
        f.sess.effects.clock = lambda: 10
        ch.hp -= 1
        f.heal_now(1, f)
        self.assertEqual(ch.skill[progression.MEDICINE][1], 2)

    async def test_self_only_buff_on_other_player_explains_refusal_without_timeout(self):
        f, ch, room, used = self.fixture(3112)
        target, patient = self.other_patient(f)
        replies = []
        f.ack = f.sess.answer = replies.append
        combat.Fighter.use_heal(f, dict(obj='1', target=str(100000000 + target.eid)),
                                inventory.USE_TARGET)
        self.assertEqual(replies, [inventory.RES_UNWORDED,
                                   'Этот предмет можно применить только к себе.'])
        self.assertEqual((used, f.ap, f.healing), ([], 100, None))

    def start_other(self, f, target):
        combat.Fighter.use_heal(f, dict(obj='1', target=str(100000000 + target.eid)),
                                inventory.USE_TARGET)
        self.assertIsNotNone(f.healing)
        timer = f.healing
        callback, args = timer._callback, timer._args
        timer.cancel()
        return lambda: callback(*args)

    async def test_battle_medicine_costs_scale_once_and_peace_costs_stay_unchanged(self):
        battle_count=0
        for type_id,(root,name) in items.catalogue().items():
            if root != items.HEAL:
                continue
            with patch.object(items,'BATTLE_HEAL_AP_MULTIPLIER',1), \
                    patch.object(items,'BATTLE_HEAL_AFRO_AP_MULTIPLIER',1):
                original=items.static_info(type_id)[1]['heal_cost']
            expected=original
            if name.startswith('Med_Battle_') and (name.endswith('_A') or '_G' in name):
                factor=1.5 if name.endswith('_A') else 2.5
                expected=original * factor
                if name.endswith('_A') or '_G' in name:
                    expected=int(expected+0.5)
            self.assertEqual(items.static_info(type_id)[1]['heal_cost'],expected,type_id)
            self.assertEqual(items.static_info(type_id)[1]['heal_cost'],expected,type_id)
            battle_count+=name.startswith('Med_Battle_')
        self.assertGreaterEqual(battle_count,30)

    async def test_rounded_battle_medicine_cost_checks_and_spends_exactly_once(self):
        f,ch,room,used=self.fixture(7100)
        room.ws=True
        self.assertEqual(items.params_of(7100)['heal_cost'],13)
        acks=[]
        f.ack=acks.append
        f.refuse_no_ap=lambda: combat.Fighter.refuse_no_ap(f)
        f.ap=12.99
        combat.Fighter.use_heal(f,dict(obj='1'),inventory.USE_IDLE)
        self.assertIsNone(f.healing)
        self.assertEqual((f.ap,used),(12.99,[]))
        f.ap=13
        args=self.start(f)
        f.heal_now(*args)
        self.assertEqual((f.ap,used),(0,[1]))
        f.heal_now(*args)
        self.assertEqual((f.ap,used),(0,[1]))

    async def test_players_and_mobs_regenerate_fractional_ap_on_the_same_tick(self):
        f,ch,room,used=self.fixture()
        room.ws=True
        room.loc=NS(id=100)
        f.ap,f.ap_max,f.regen_at=0,100,1e9
        mob=NS(type_id=1,target=None,ap=0,ap_max=100,think=lambda rc,t:None)
        rc=combat.RoomCombat.__new__(combat.RoomCombat)
        rc.room,rc.mobs,rc.ap_last=room,{1:mob},100
        rc.fighters=lambda:[f]
        rc.keep_hours=lambda:None
        rc.calm=lambda t:None
        rc.regen_mob=lambda m,t:None
        with patch.object(progression,'AP_REGEN',2.5), \
                patch.object(progression,'MOB_AP_REGEN',1.5), \
                patch.object(combat.bosses,'uses_camp_recovery',return_value=False):
            with patch.object(combat,'now',return_value=100.601):
                rc._step()
            self.assertEqual((f.ap,mob.ap),(2.5,1.5))
            with patch.object(combat,'now',return_value=101.201):
                rc._step()
            self.assertEqual((f.ap,mob.ap),(5,3))
            f.ap=mob.ap=99
            with patch.object(combat,'now',return_value=101.801):
                rc._step()
            self.assertEqual((f.ap,mob.ap),(100,100))
        f.ap=17.5
        combat.Fighter.c_ap(f)
        self.assertIn(('c_ap',dict(ap=17.5)),f.frames)

    async def test_failed_completion_releases_client_item_without_spending(self):
        for reason in ('ap', 'dead', 'zero_hp', 'missing'):
            with self.subTest(reason=reason):
                f, ch, room, used = self.fixture(6055)
                room.ws = True
                frames = []
                f.sess.send = lambda name, **p: frames.append((name, p))
                args = self.start(f)
                before = ch.hp
                if reason == 'ap':
                    f.ap = 0
                elif reason == 'dead':
                    f.dead = True
                elif reason == 'zero_hp':
                    ch.hp = before = 0
                else:
                    f.store.item = lambda _: None
                frames.clear()
                f.heal_now(*args)
                self.assertIn(('actionCancel', dict(release=1)), frames)
                self.assertEqual((ch.hp, used), (before, []))

    async def test_peace_cannot_finish_after_combat_starts_without_damage(self):
        f, ch, room, used = self.fixture()
        args = self.start(f)
        room.ws = True
        f.heal_now(*args)
        self.assertEqual(ch.hp, 30)
        self.assertEqual(used, [])

    async def test_hp_or_stamina_damage_interrupts_without_consumption(self):
        for damage in ((1, 0), (0, 1)):
            f, ch, room, used = self.fixture()
            args = self.start(f)
            room.ws = True
            combat.Fighter.apply_damage(f, *damage)
            hp, sp = (ch.hp, ch.sp)
            f.heal_now(*args)
            self.assertEqual((ch.hp, ch.sp), (hp, sp))
            self.assertEqual(used, [])

    async def test_dead_patient_preserves_item(self):
        f, ch, room, used = self.fixture(6055)
        args = self.start(f)
        ch.hp = 0
        f.dead = True
        f.heal_now(*args)
        self.assertEqual(ch.hp, 0)
        self.assertEqual(used, [])
        self.assertIn(('actionCancel', dict(release=1)), f.frames)

    async def test_other_patient_dies_or_has_zero_hp(self):
        for dead in (False, True):
            f, ch, room, used = self.fixture(6055)
            target, patient = self.other_patient(f, hp=0)
            target.dead = dead
            f.heal_now(1, target)
            self.assertEqual(patient.hp, 0)
            self.assertEqual(used, [])
            self.assertEqual(f.frames, [('actionCancel', dict(release=1))])

    async def test_other_patient_damage_interrupts_peace_healing(self):
        f, ch, room, used = self.fixture()
        target, patient = self.other_patient(f)
        target.damage_revision = 1
        f.heal_now(1, target, (0, 0))
        self.assertEqual(patient.hp, 25)
        self.assertEqual(used, [])

    async def test_other_patient_must_remain_present_and_in_reach_until_completion(self):
        for reason in ('distance', 'left', 'other_room', 'old_session', 'healer_global'):
            with self.subTest(reason=reason):
                f, ch, room, used = self.fixture(6055)
                target, patient = self.other_patient(f)
                room.ws = True
                finish = self.start_other(f, target)
                before = (patient.hp, patient.sp, f.ap)
                if reason == 'distance':
                    # The walk endpoint is still near; the current cell is not.
                    target.sess.live_cell = lambda: 200
                elif reason == 'left':
                    room.players.remove(target.sess)
                    target.sess.room = None
                elif reason == 'other_room':
                    target.sess.room = NS(players=[target.sess], loc=room.loc)
                elif reason == 'old_session':
                    replacement = PatientSession()
                    replacement.__dict__.update(target.sess.__dict__)
                    room.players = [f.sess, replacement]
                else:
                    f.sess.room = None
                    f.rc = None
                f.frames.clear()
                finish()
                finish()
                self.assertEqual((patient.hp, patient.sp, f.ap), before)
                self.assertEqual(used, [])
                self.assertEqual(f.frames, [('actionCancel', dict(release=1))])
                self.assertFalse(getattr(f.store, '_battle_medicine_deadlines', {}))

    async def test_other_patient_uses_live_cell_and_retained_body_can_be_healed_once(self):
        f, ch, room, used = self.fixture(6055)
        target, patient = self.other_patient(f)
        room.ws = True
        finish = self.start_other(f, target)
        # A distant endpoint and a closed transport do not remove the body here.
        target.sess.pos = 200
        target.sess.live_cell = lambda: 1
        target.sess.closed = True
        finish()
        healed = patient.hp
        finish()
        self.assertGreater(healed, 25)
        self.assertEqual(patient.hp, healed)
        self.assertEqual(used, [1])
        self.assertEqual(f.ap, 100 - items.params_of(6055)['heal_cost'])

    async def test_self_healing_can_complete_on_global(self):
        f, ch, room, used = self.fixture()
        f.sess.room = None
        f.sess.on_map = True
        f.rc = None
        args = self.start(f)
        f.heal_now(*args)
        self.assertGreater(ch.hp, 30)
        self.assertEqual((f.ap, used), (100, [1]))
        self.assertNotIn(('actionCancel', dict(release=1)), f.frames)

    async def test_combat_medicine_completes_after_damage(self):
        f, ch, room, used = self.fixture(6055)
        room.ws = True
        args = self.start(f)
        combat.Fighter.apply_damage(f, 1, 0)
        f.heal_now(*args)
        self.assertGreater(ch.hp, 29)
        self.assertEqual(used, [1])

    async def test_dead_target_cannot_start(self):
        f, ch, room, used = self.fixture()
        f.dead = True
        combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
        self.assertIsNone(f.healing)
        self.assertEqual(used, [])

    async def test_room_war_without_personal_timer_allows_only_battle_medicine(self):
        for type_id in (6043, 6055):
            f, ch, room, used = self.fixture(type_id)
            room.ws = True
            with patch.object(combat, 'now', return_value=100):
                if type_id == 6043:
                    combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
                    self.assertIsNone(f.healing)
                    self.assertEqual((ch.hp, used), (30, []))
                else:
                    args = self.start(f)
                    f.heal_now(*args)
                    self.assertGreater(ch.hp, 30)
                    self.assertEqual(used, [1])

    async def test_medicine_category_follows_room_war_not_recent_hits(self):
        for war in (False, True):
            for type_id in (6043, 6055):
                f, ch, room, used = self.fixture(type_id)
                room.ws = war
                f.last_hit = 99
                acks = []
                f.ack = acks.append
                with patch.object(combat, 'now', return_value=100):
                    allowed = type_id == 6055 or not war
                    if allowed:
                        args = self.start(f)
                        f.heal_now(*args)
                        self.assertEqual(acks, [inventory.RES_OK])
                        self.assertEqual(used, [1])
                    else:
                        combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
                        self.assertEqual(acks, [inventory.RES_NOT_READY])
                        self.assertIsNone(f.healing)
                        self.assertEqual((ch.hp, f.ap, used), (30, 100, []))

    async def test_room_peace_immediately_allows_ordinary_medicine(self):
        f, ch, room, used = self.fixture(6043)
        room.ws = True
        f.ap_max = 100
        f.sess.on_map = False
        rc = combat.RoomCombat.__new__(combat.RoomCombat)
        rc.room, rc.mobs = room, {}
        rc.fighters = lambda: [f]
        f.rc = rc
        with patch.object(combat, 'now', return_value=100):
            combat.Fighter.hit_exchanged(f)
            rc.set_ws(False)
            self.assertEqual(combat.Fighter.exit_timer_left(f), 0)
            args = self.start(f)
            f.heal_now(*args)
        self.assertEqual(used, [1])

    async def test_room_peace_keeps_pending_battle_heal(self):
        f, ch, room, used = self.fixture(6055)
        room.ws = True
        args = self.start(f)
        room.ws = False
        f.heal_now(*args)
        self.assertGreater(ch.hp, 30)
        self.assertEqual(used, [1])
        self.assertEqual(f.ap, 100 - items.params_of(6055)['heal_cost'])
        self.assertNotIn(('actionCancel', dict(release=1)), f.frames)

    async def test_hit_given_or_taken_cancels_pending_heal_immediately(self):
        for type_id in (6043,):
            f, ch, room, used = self.fixture(type_id)
            with patch.object(combat, 'now', return_value=100):
                args = self.start(f)
                timer = f.healing
                combat.Fighter.hit_exchanged(f)
                self.assertIsNone(f.healing)
                self.assertTrue(timer.cancelled())
                f.heal_now(*args)
            self.assertEqual((ch.hp, f.ap, used), (30, 100, []))

    async def test_patient_recent_hit_does_not_block_ordinary_healing_in_peace(self):
        f, ch, room, used = self.fixture(6043)
        target, patient = self.other_patient(f)
        target.last_hit = 99
        with patch.object(combat, 'now', return_value=100):
            finish = self.start_other(f, target)
            finish()
        self.assertEqual(used, [1])
        self.assertGreater(patient.hp, 25)

    async def test_hit_does_not_cancel_pending_battle_medicine(self):
        f, ch, room, used = self.fixture(6055)
        room.ws = True
        with patch.object(combat, 'now', return_value=100):
            combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
            timer = f.healing
            args = timer._args[-1]
            combat.Fighter.hit_exchanged(f)
            self.assertIs(f.healing, timer)
            self.assertFalse(timer.cancelled())
            timer.cancel()
            f.heal_now(*args)
        self.assertGreater(ch.hp, 30)
        self.assertEqual(used, [1])

    async def test_battle_medicine_heals_patient_during_room_war(self):
        f, ch, room, used = self.fixture(6055)
        target, patient = self.other_patient(f)
        target.last_hit = 99
        room.ws = True
        with patch.object(combat, 'now', return_value=100):
            f.heal_now(1, target, None, 8)
        self.assertGreater(patient.hp, 25)
        self.assertEqual(used, [1])
if __name__ == '__main__':
    run_cases(HealingCompletion)
