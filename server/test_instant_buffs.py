"""Buff requests commit immediately; ordinary medicine keeps its action timer."""
import copy
import sqlite3
import unittest
from unittest.mock import patch

import combat
import effects
import inventory
import items
import progression
import test_training_ground as fixtures
from test_online_effects import OnlineEffects
from test_release_combat import TimedItems
from testkit import run_cases
from protocol import decode
from training import items as range_items


class InstantBuffs(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.TrainingGround.asyncSetUp
    asyncTearDown = fixtures.TrainingGround.asyncTearDown
    manager = OnlineEffects.manager

    def packets(self):
        return [decode(frame[:-1]) for frame in self.s.writer.frames]

    def request(self, row, session=None):
        (session or self.s).inv.ss_use(dict(type=inventory.USE_IDLE,
                                          obj=inventory.oid_of(row)))

    def assert_no_action(self, packets):
        self.assertNotIn('actionStart', [name for name, _ in packets])
        self.assertIsNone(self.s.combat.healing)

    def assert_ack_before_success(self, packets):
        acknowledgements = [(i, data['res']) for i, (name, data) in enumerate(packets)
                            if name == 'cmdAck']
        self.assertEqual(len(acknowledgements), 1)
        ack, result = acknowledgements[0]
        self.assertEqual(result, inventory.RES_OK)
        success = [i for i, (name, _) in enumerate(packets)
                   if name in ('e_list', 'ss_obj_status', 'ss_di_heal', 'heal')]
        self.assertTrue(success)
        self.assertTrue(all(ack < i for i in success))

    async def test_vaccine_survives_season_end_and_can_be_used_later(self):
        import new_year as ny
        manager = self.manager()
        self.now = ny.EXPIRY - 30
        row = self.s.inv.create(ny.BARMALEY_VACCINE)
        self.s.combat.rc.room.ws = True
        self.request(row)
        manager.close()
        self.now = ny.EXPIRY + 1
        manager.load()
        self.assertEqual(manager.active['barmaley_vaccine'].deadline, ny.EXPIRY + 570)
        self.now = ny.EXPIRY + 570
        manager.refresh()
        self.assertNotIn('barmaley_vaccine', manager.active)

    async def test_stored_vaccine_after_season(self):
        import new_year as ny
        manager = self.manager()
        self.now = ny.EXPIRY - 1
        row = self.s.inv.create(ny.BARMALEY_VACCINE)
        fighter = self.s.combat
        fighter.loot = fighter.cell
        with patch.object(inventory, 'refuse_loot', wraps=inventory.refuse_loot) as refusal:
            self.assertTrue(fighter.ss_upd(dict(s_status=2, obj=inventory.oid_of(row))))
            refusal.assert_called_once_with(fighter, 'Этот предмет нельзя выбросить из рюкзака.')
        fighter.loot = None
        fighter.drop_on_death()
        manager.close()
        self.now = ny.EXPIRY + 90 * 86400
        manager.load()
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.s.char_id)
        self.s.combat.rc.room.ws = True
        self.request(row)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(manager.active['barmaley_vaccine'].deadline, self.now + 600)

    async def test_vaccine_rollback_on_write_error(self):
        import new_year as ny
        manager = self.manager()
        fighter = self.s.combat
        fighter.rc.room.ws = True
        row = self.s.inv.create(ny.BARMALEY_VACCINE)
        self.s.char.hp, self.s.char.sp, fighter.ap = 5, 6, 7
        with patch.object(self.store, 'save_character_state', side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                effects.activate(fighter, row['uniq'], fighter, 0)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertFalse(self.store.effects_for(self.s.char_id))
        self.assertFalse(manager.active)
        self.assertEqual((self.s.char.hp, self.s.char.sp, fighter.ap), (5, 6, 7))

    def assert_vaccine_panel(self):
        import new_year as ny
        tid = effects.FIRST + ny.BARMALEY_VACCINE
        ids = [p['effects'] for name, p in self.packets() if name == 'e_list'][-1]
        self.assertEqual(ids[0], tid)
        self.assertEqual(ids.count(tid), 1)
        self.s.combat.e_get_si({'type': tid})
        self.s.combat.e_get_di({'type': tid, 'mobi_id': 0})
        (si, info), (di, timer) = self.packets()[-2:]
        self.assertEqual((si, di), ('e_si', 'e_di'))
        self.assertEqual((info['type'], info['res_icon'], info['work_time']), (tid, 17, 600000))
        self.assertEqual((timer['type'], timer['time']), (tid, 0))

    async def test_vaccine_with_full_festive_set_and_duplicate_request(self):
        import new_year as ny
        manager = self.manager()
        self.now = ny.OPEN + 3600
        fighter = self.s.combat
        fighter.rc.room.ws = True
        tid = ny.BARMALEY_VACCINE
        self.assertIsNotNone(effects.use_error(fighter, object(), tid))
        for source in (*ny.STAT_ITEMS, *ny.FEAST, ny.ICE_CREAM, 60124, 60125, ny.FROZEN_TIME, 60118, 60119):
            manager.add(source)
        before = dict(manager.active)
        row = self.s.inv.create(tid)
        self.request(row)
        self.request(row)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(len(manager.active), len(before) + 1)
        self.assert_vaccine_panel()
        self.assertTrue(all(manager.active[k] == v for k, v in before.items()))
        self.assertEqual(manager.bonus['attribs'], [20]*5)
        self.assertEqual([manager.bonus[k] for k in ('hp', 'sp', 'od', 'cp', 'ce', 'armor')],
                         [228, 357, 30, 50, 50, 100])
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1.5)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 4)

    async def test_barmaley_vaccine_before_combat(self):
        import new_year as ny
        manager = self.manager()
        self.now = ny.EXPIRY + 86400
        fighter, ch = self.s.combat, self.s.char
        fighter.rc.room.ws = False
        ch.hp, ch.sp, fighter.ap = 1, 2, 0
        row = self.s.inv.create(ny.BARMALEY_VACCINE)
        self.request(row)
        self.assertFalse(fighter.rc.room.ws)
        self.assert_vaccine_panel()
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual((ch.hp, ch.sp, fighter.ap), (ch.hp_max, ch.sp_max, fighter.ap_max // 2))
        fighter.rc.room.ws = True
        self.assertEqual(manager.active['barmaley_vaccine'].deadline, self.now + 600)

    async def test_barmaley_vaccine_in_combat(self):
        import new_year as ny
        manager = self.manager()
        self.now = ny.OPEN + 3600
        fighter, ch = self.s.combat, self.s.char
        manager.add(ny.ICE_CREAM)
        manager.add(next(i for i, d in ny.DOSES.items() if d.stat == 'str'))
        original = copy.deepcopy(manager.bonus)
        hp, sp = ch.hp_max, ch.sp_max
        row = self.s.inv.create(ny.BARMALEY_VACCINE)
        fighter.rc.room.ws = True
        fighter.immobile_until = fighter.cryo_until = combat.now() + 3
        ch.hp, ch.sp, fighter.ap = 1, 2, 0
        self.request(row)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual((ch.hp, ch.sp), (hp + 340, sp + 340))
        saved = self.store.character(self.s.char_id)
        self.assertEqual((saved['hp'], saved['sp']), (ch.hp, ch.sp))
        self.assertEqual(fighter.ap, fighter.ap_max // 2)
        self.assertFalse(fighter.immobilized())
        self.assert_vaccine_panel()
        self.assertEqual(manager.bonus['armor'], original['armor'] + 100)
        self.assertEqual(manager.bonus['attribs'], [n + 10 for n in original['attribs']])
        self.assertEqual(manager.bonus['cp'], original['cp'])
        self.assertEqual(manager.active['barmaley_vaccine'].deadline, self.now + 600)
        self.now += 599
        manager.load()
        self.assertIn('barmaley_vaccine', manager.active)
        self.assertNotIn('ice_cream', manager.active)
        self.now += 1
        manager.refresh()
        self.assertNotIn('barmaley_vaccine', manager.active)
        self.assertEqual(manager.bonus['armor'], original['armor'])
        ids = [p['effects'] for name, p in self.packets() if name == 'e_list'][-1]
        self.assertNotIn(effects.FIRST + ny.BARMALEY_VACCINE, ids)
        self.assertLessEqual(ch.hp, ch.hp_max)
        self.assertLessEqual(ch.sp, ch.sp_max)

    async def test_every_ordinary_effect_commits_before_request_returns_without_action_timer(self):
        manager = self.manager()
        fighter = self.s.combat
        self.s.char.set_skill(progression.SHOOTING, 20)
        for type_id, definition in effects.definitions().items():
            with self.subTest(type_id=type_id):
                # Separate ranks/families without bypassing the actual request.
                self.now += 86401
                manager.refresh(notify=False)
                self.assertFalse(manager.active)
                row = self.s.inv.create(type_id)
                before_doses = row['use_count']
                fighter.ap = fighter.ap_max
                before_ap = fighter.ap
                self.s.writer.frames.clear()
                with patch.object(combat.Fighter, 'schedule_action',
                                  side_effect=AssertionError('buff scheduled a healing action')):
                    self.request(row)
                active = manager.active[definition['family']]
                self.assertEqual(active.source, type_id)
                self.assertEqual(active.deadline - active.started, definition['duration'])
                remaining = self.store.item(row['uniq'])
                self.assertEqual(remaining['use_count'] if remaining else 0, before_doses - 1)
                self.assertEqual(fighter.ap, before_ap)
                self.assertEqual([x['source'] for x in self.store.effects_for(self.s.char_id)],
                                 [type_id])
                packets = self.packets()
                self.assert_no_action(packets)
                self.assert_ack_before_success(packets)
                # Expiry/pulse scheduling is allowed: only the use delay is removed.
                self.assertIsNotNone(manager.timer)
                if remaining is not None:
                    self.store.delete_item(row['uniq'])

    async def test_effect_static_time_is_zero_including_registered_training_templates(self):
        self.manager()
        ordinary = set(effects.definitions())
        copies = {tid for tid, source in range_items.SOURCES.items() if source in ordinary}
        self.assertTrue(copies, 'fixture must register the private effect templates')
        for type_id in ordinary | copies:
            with self.subTest(type_id=type_id):
                self.assertIsNotNone(effects.definition(type_id))
                self.assertEqual(items.static_info(type_id)[1]['heal_time'], 0)
        # A zero delay must never leak to actual healing consumables.
        self.assertIsNone(effects.definition(6055))
        self.assertGreater(items.params_of(6055)['heal_time'], 0)

    async def test_war_request_spends_exact_ap_once_and_replay_of_deleted_singleton_is_inert(self):
        manager = self.manager()
        fighter = self.s.combat
        fighter.rc.room.ws = True
        fighter.ap = fighter.ap_max
        row = self.s.inv.create(3476)
        cost = items.params_of(row['type_id'])['heal_cost']
        self.assertGreater(cost, 0)
        before_ap = fighter.ap
        self.s.writer.frames.clear()
        self.request(row)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(fighter.ap, before_ap - cost)
        self.assert_ack_before_success(self.packets())
        self.assert_no_action(self.packets())
        active = copy.deepcopy(manager.active)
        saved = self.store.effects_for(self.s.char_id)
        self.s.writer.frames.clear()
        self.request(row)
        self.assertEqual(manager.active, active)
        self.assertEqual(self.store.effects_for(self.s.char_id), saved)
        self.assertEqual(fighter.ap, before_ap - cost)
        self.assertEqual([data['res'] for name, data in self.packets() if name == 'cmdAck'],
                         [inventory.RES_NOT_FOUND])
        self.assertNotIn('heal', [name for name, _ in self.packets()])

    async def test_request_from_bag_and_both_hands_consumes_only_one_dose(self):
        manager = self.manager()
        fighter = self.s.combat
        for slot in (inventory.BAG, *inventory.HAND_SLOTS):
            with self.subTest(slot=slot):
                self.now += 86401
                manager.refresh(notify=False)
                row = self.s.inv.create(3476)
                if slot != inventory.BAG:
                    self.s.inv.ss_move(dict(obj=inventory.oid_of(row),
                                            **{'from': inventory.BAG, 'to': slot}))
                self.assertEqual(self.store.item(row['uniq'])['slot'], slot)
                before_strength = self.s.char.attr(progression.STRENGTH)
                self.s.writer.frames.clear()
                self.request(row)
                self.assertIsNone(self.store.item(row['uniq']))
                self.assertEqual(self.s.char.attr(progression.STRENGTH), before_strength + 5)
                self.assertEqual(len(manager.active), 1)
                self.assert_ack_before_success(self.packets())
                self.assert_no_action(self.packets())

    async def test_level_bank_locked_foreign_dead_and_no_ap_refusals_do_not_replace_action(self):
        manager = self.manager()
        fighter = self.s.combat
        for case in ('level', 'bank', 'locked', 'foreign', 'dead', 'no_ap'):
            with self.subTest(case=case):
                # The gold rank is intentionally level-free; use an afro rank
                # for the actual level-gate refusal.
                row = self.s.inv.create(3475 if case == 'level' else 3476)
                if case == 'bank':
                    self.store.update_item(row['uniq'], slot=inventory.BANK)
                elif case == 'locked':
                    self.s.inv.locked.add(row['uniq'])
                elif case == 'foreign':
                    self.store.update_item(row['uniq'], char_id=0)
                elif case == 'level':
                    for skill in range(progression.SKILLS):
                        self.s.char.set_skill(skill, 0)
                    required = items.params_of(row['type_id'])['buff_level']
                    self.assertGreater(required, 0)
                    self.s.char.set_skill(progression.SHOOTING, required - 1)
                fighter.dead = case == 'dead'
                fighter.rc.room.ws = case == 'no_ap'
                fighter.ap = 0 if case == 'no_ap' else fighter.ap_max
                before_row = dict(self.store.item(row['uniq']))
                before_ap = fighter.ap
                revision = fighter.action_revision
                self.s.writer.frames.clear()
                with patch.object(combat.Fighter, 'begin_action',
                                  side_effect=AssertionError(case + ': refusal replaced an action')):
                    self.request(row)
                self.assertEqual(dict(self.store.item(row['uniq'])), before_row)
                self.assertEqual(fighter.ap, before_ap)
                self.assertEqual(fighter.action_revision, revision)
                self.assertFalse(manager.active)
                self.assertFalse(self.store.effects_for(self.s.char_id))
                packets = self.packets()
                acks = [data['res'] for name, data in packets if name == 'cmdAck']
                self.assertEqual(len(acks), 1)
                self.assertNotEqual(acks[0], inventory.RES_OK)
                self.assert_no_action(packets)
                self.assertNotIn('heal', [name for name, _ in packets])
                if case == 'no_ap':
                    self.assertEqual([data['ap'] for name, data in packets if name == 'c_ap'], [0])
                fighter.dead = False
                fighter.rc.room.ws = False
                self.s.char.set_skill(progression.SHOOTING, 17)
                self.s.inv.locked.discard(row['uniq'])
                self.store.delete_item(row['uniq'])

    async def test_weaker_effect_refused_after_ack_corrects_predicted_ap_without_consuming(self):
        manager = self.manager()
        fighter = self.s.combat
        self.request(self.s.inv.create(3476))
        self.now += effects.REUSE_SECONDS  # exercise potency rejection after the reuse window
        row = self.s.inv.create(3474)
        active = copy.deepcopy(manager.active)
        saved = self.store.effects_for(self.s.char_id)
        before_row = dict(self.store.item(row['uniq']))
        fighter.rc.room.ws = True
        fighter.ap = 19
        self.s.writer.frames.clear()
        self.request(row)
        packets = self.packets()
        self.assertEqual([data['res'] for name, data in packets if name == 'cmdAck'], [inventory.RES_OK])
        cancelled = next(i for i, (name, _) in enumerate(packets) if name == 'actionCancel')
        ack = next(i for i, (name, _) in enumerate(packets) if name == 'cmdAck')
        caps = [(i, data['ap']) for i, (name, data) in enumerate(packets) if name == 'c_ap']
        self.assertLess(ack, cancelled)
        self.assertTrue(caps)
        self.assertGreater(caps[-1][0], cancelled)
        self.assertEqual(caps[-1][1], 19)
        self.assertEqual(fighter.ap, 19)
        self.assertEqual(manager.active, active)
        self.assertEqual(self.store.effects_for(self.s.char_id), saved)
        self.assertEqual(dict(self.store.item(row['uniq'])), before_row)
        self.assertNotIn('heal', [name for name, _ in packets])
        self.assert_no_action(packets)

    async def test_family_reuse_guard_survives_reload_without_blocking_other_buffs(self):
        manager = self.manager()
        fighter = self.s.combat
        fighter.rc.room.ws = True
        fighter.ap = fighter.ap_max
        self.request(self.s.inv.create(3470))
        second = self.s.inv.create(3470)
        before = fighter.ap
        saved = self.store.effects_for(self.s.char_id)
        manager.load()
        for delta in (0, 0.999, 1.0):
            self.now += delta
            self.s.writer.frames.clear()
            self.request(second)
            self.assertEqual([p['res'] for n, p in self.packets() if n == 'cmdAck'],
                             [inventory.RES_UNWORDED])
            self.assertNotIn('userMsg', [n for n, _ in self.packets()])
            self.assertEqual([p for n, p in self.packets() if n == 'buffCooldown'],
                             [dict(source=3470, time_ms=round((1000002 - self.now) * 1000))])
            self.assertEqual(fighter.ap, before)
            self.assertIsNotNone(self.store.item(second['uniq']))
            self.assertEqual(self.store.effects_for(self.s.char_id), saved)
        other = self.s.inv.create(3476)
        self.request(other)
        self.assertIsNone(self.store.item(other['uniq']))
        self.now += 0.001
        self.request(second)
        self.assertIsNone(self.store.item(second['uniq']))

    async def test_different_families_activate_back_to_back_with_separate_panel_timers(self):
        manager = self.manager()
        self.s.char.set_skill(progression.SHOOTING, 20)
        seen = set()
        for source, value in effects.definitions().items():
            if value['family'] in seen:
                continue
            row = self.s.inv.create(source)
            self.s.writer.frames.clear()
            self.request(row)
            if value['family'] in effects.XP_FAMILIES and seen.intersection(effects.XP_FAMILIES):
                self.assertIsNotNone(self.store.item(row['uniq']))
                self.assertEqual(set(manager.active), seen)
                continue
            seen.add(value['family'])
            self.assertEqual(set(manager.active), seen)
            self.assertEqual([p for n, p in self.packets() if n == 'buffCooldown'],
                             [dict(source=source, time_ms=2000)])
            self.assert_ack_before_success(self.packets())

    async def test_reuse_window_for_every_family_and_rank_including_periodic_refresh(self):
        manager = self.manager()
        for source, value in effects.definitions().items():
            with self.subTest(source=source):
                manager.active = {value['family']: effects.Active(
                    source, self.now - 100, self.now + value['duration'])}
                for candidate in effects.definitions().values():
                    expected = (dict(source=source, time_ms=2000)
                                if value['family'] == candidate['family'] else None)
                    self.assertEqual(effects.reuse_status(self.s.combat, candidate), expected)
                self.now += 2
                self.assertIsNone(effects.reuse_status(self.s.combat, value))

    async def test_sql_failure_after_effect_insert_rolls_back_effect_dose_and_ap(self):
        manager = self.manager()
        fighter = self.s.combat
        fighter.rc.room.ws = True
        fighter.ap = 19
        row = self.s.inv.create(3476)
        before = dict(self.store.item(row['uniq']))
        self.s.writer.frames.clear()
        with patch.object(self.store, 'put_effect', wraps=self.store.put_effect) as inserted, \
                patch.object(self.store, 'delete_item',
                             side_effect=sqlite3.OperationalError('injected dose write failure')):
            with self.assertRaises(sqlite3.OperationalError):
                self.request(row)
        inserted.assert_called_once()
        self.assertEqual(dict(self.store.item(row['uniq'])), before)
        self.assertFalse(self.store.effects_for(self.s.char_id))
        self.assertFalse(manager.active)
        self.assertEqual(fighter.ap, 19)
        packets = self.packets()
        self.assertEqual([data['res'] for name, data in packets if name == 'cmdAck'], [inventory.RES_OK])
        self.assertEqual([data['ap'] for name, data in packets if name == 'c_ap'][-1], 19)
        self.assertFalse(any(name in ('e_list', 'ss_obj_status', 'heal') for name, _ in packets))
        self.assert_no_action(packets)

    async def test_ordinary_healing_still_waits_for_completion(self):
        TimedItems.manager(self)
        fighter = self.s.combat
        self.s.char.hp = 1
        row = self.s.inv.create(6055)
        self.s.writer.frames.clear()
        self.request(row)
        self.assertIsNotNone(fighter.healing)
        self.addCleanup(fighter.cancel_timers)
        self.assertEqual(self.s.char.hp, 1)
        self.assertEqual(dict(self.store.item(row['uniq'])), dict(row))
        self.assertTrue(any(name == 'actionStart' for name, _ in self.packets()))
        self.assertFalse(any(name == 'heal' for name, _ in self.packets()))

    async def test_private_clone_activates_registered_buff_immediately_without_real_account_changes(self):
        ground = fixtures.TrainingGround.enter(self)
        clone = ground.clone
        clone.char.set_skill(progression.SHOOTING, 20)
        type_id = range_items.copy_type(3476)
        row = clone.inv.create(type_id)
        before = list(self.store.db._db.iterdump())
        fighter = clone.combat
        strength = clone.char.attr(progression.STRENGTH)
        self.s.writer.frames.clear()
        with patch.object(combat.Fighter, 'schedule_action',
                          side_effect=AssertionError('private buff scheduled an action')):
            self.request(row, clone)
        self.assertIsNone(ground.store.item(row['uniq']))
        self.assertEqual(clone.char.attr(progression.STRENGTH), strength + 5)
        self.assertEqual(clone.training_effects.active['Репарин'].source, 3476)
        self.assertIsNone(fighter.healing)
        self.assertNotIn('actionStart', [name for name, _ in self.packets()])
        self.assert_ack_before_success(self.packets())
        self.assertEqual(list(self.store.db._db.iterdump()), before)
        self.assertFalse(self.store.effects_for(self.s.char_id))


if __name__ == '__main__':
    run_cases(InstantBuffs)
