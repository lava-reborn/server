"""Dongola's paid parts route and one-off Prototype through real handlers.

No client is opened. NPC dialogue, shopping, inventory, quest transactions,
random rewards and native passage plans are real. Scene loading is replaced
by an in-process arrival callback; walking/combat AI are not simulated here.
"""
import logging
import os
import random
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
logging.disable(logging.CRITICAL)
import accounts
import auction
import barter
import combat
import effects
import inventory
import items
import gold_trade
import names
import progression
import prototype
import quests
import rooms
import sets
import storage
import travel
import world
from test_release_battle import BattleFixes
from testkit import run_cases


class PrototypeRoute(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store = self.case.store
        self.frames = self.s.writer.frames
        self.arrivals = []
        self.s.hand_in_way = self.arrive
        self.s.over_weight = lambda *_: False
        self.enterContext(patch.object(quests, 'RNG', random.Random(17)))

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def at(self, loc_id, npc):
        loc = world.location(loc_id)
        self.s.loc = self.case.room.loc = loc
        cell = next(cell for cell, kind in loc.spawns if kind == npc)
        self.s.pos = cell
        role = world.TRADER if npc == 678 else world.COMMONER
        self.case.room.npcs = {500: rooms.NPC(cell, npc, role)}

    def arrive(self, qid, quest):
        plan = travel.plan_quest_way(self.s.loc, quest.type, self.s.gx, self.s.gy)
        self.arrivals.append((quest.type, plan.loc_id))
        self.at(plan.loc_id, {607: 674, 79: 678, 1009: 677, 608: 675}[plan.loc_id])

    def side(self, loc, npc, direction):
        self.assertEqual(travel.side_way(self.s.loc.id, direction)['target_loc_id'], loc)
        self.at(loc, npc)

    def take(self, kind):
        npc = self.s.npc_type(500)
        self.frames.clear()
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(npc).index(kind)))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0], kind)
        return next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == kind)

    def finish(self, qid, index=0):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=qid, obj_idx=index))
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def step(self, kind):
        qid = self.take(kind)
        self.assertEqual(self.finish(qid), [0], kind)
        return qid

    def envelope(self):
        self.assertEqual(self.s.loc.id, 79)
        before = self.store.money(self.s.char_id)
        self.s.inv.trade = inventory.TradeSession(500, 678, 79)
        stock = items.stock_for(678, 79)
        self.assertIn(1309, stock)
        self.frames.clear()
        self.s.inv.buy(dict(obj=format(stock.index(1309), 'x'), param=1), inventory.UPD_BUY)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertEqual(self.store.money(self.s.char_id), (before[0] - 30000, before[1]))
        self.s.count_bag()

    def outside(self):
        self.side(607, 674, 'N')
        self.step(705)
        self.assertEqual(self.s.loc.id, 79)

    async def test_cellar_return_until_box_claimed_on_first_and_later_visits(self):
        cid = self.s.char_id
        free = prototype.CELLAR_RETURN
        self.at(79, 678)
        self.envelope()
        self.envelope()
        self.at(608, 675)
        self.store.finish_quest(self.store.take_quest(cid, 698, {}, True), cid, 698)
        self.assertFalse(self.s.quest_available(quests.get(free)))
        for paid, left in ((699, 1), (704, 0)):
            self.step(paid)
            box = self.take(700) if paid == 704 else None
            for _ in range(2):
                self.step(707)
                self.assertFalse(self.s.quest_available(quests.get(704)))
                self.step(free)
                self.assertEqual(self.s.inv.bag_pieces().get(1309, 0), left)
            self.assertEqual(self.finish(box or self.take(700)), [0])
            self.assertFalse(self.s.quest_available(quests.get(free)))
            self.assertTrue(self.s.quest_available(quests.get(704)))
            stale = self.store.take_quest(cid, free, {}, True)
            self.assertNotEqual(self.finish(stale), [0])
            self.assertEqual(self.s.loc.id, 608)
            self.store.drop_quest(stale, cid)
            bag = self.s.inv.bag_pieces()
            self.assertEqual(sum(bag.get(t, 0) for t in prototype.PARTS), 2 - left)

    async def test_cellar_legacy_payments_each_cover_one_box(self):
        cid = self.s.char_id
        self.at(608, 675)
        # An extra old box, then two paid visits abandoned before the box.
        for kind in (698, 699, 700, 700, 704, 707, 704, 707):
            self.store.finish_quest(self.store.take_quest(cid, kind, {}, True), cid, kind)
        self.s.inv.create(1309)
        for count in (1, 2):
            self.assertFalse(self.s.quest_available(quests.get(704)))
            self.step(prototype.CELLAR_RETURN)
            self.step(707)
            self.step(prototype.CELLAR_RETURN)
            box = self.step(700)
            self.assertNotEqual(self.finish(box), [0])
            bag = self.s.inv.bag_pieces()
            self.assertEqual(sum(bag.get(t, 0) for t in prototype.PARTS), count)
            self.assertEqual(bag.get(1309), 1)
        self.assertFalse(self.s.quest_available(quests.get(prototype.CELLAR_RETURN)))
        self.assertTrue(self.s.quest_available(quests.get(704)))
        self.step(704)
        self.step(700)
        self.assertNotIn(1309, self.s.inv.bag_pieces())

    async def test_cellar_two_unused_payments_require_separate_visits(self):
        cid = self.s.char_id
        self.at(608, 675)
        for kind in (698, 699, 707, 704, 707):
            self.store.finish_quest(self.store.take_quest(cid, kind, {}, True), cid, kind)
        self.step(prototype.CELLAR_RETURN)
        with patch.object(self.s, 'hand_in_way'):
            self.step(700)
            self.assertFalse(self.s.quest_available(quests.get(700)))
            stale = self.store.take_quest(cid, 700, {}, True)
            self.assertNotEqual(self.finish(stale), [0])
            self.store.drop_quest(stale, cid)
        self.step(707)
        self.step(prototype.CELLAR_RETURN)
        self.step(700)
        self.assertFalse(self.s.quest_available(quests.get(prototype.CELLAR_RETURN)))
        self.assertEqual(sum(self.s.inv.bag_pieces().get(t, 0) for t in prototype.PARTS), 2)

    async def test_cellar_clock_rollback_keeps_one_part_per_envelope(self):
        cid = self.s.char_id
        self.at(79, 678)
        self.envelope()
        self.envelope()
        self.at(608, 675)
        self.store.finish_quest(self.store.take_quest(cid, 698, {}, True), cid, 698)
        now = int(time.time())
        with patch.object(time, 'time', return_value=now):
            self.step(699)
        with patch.object(time, 'time', return_value=now - 1):
            self.step(700)
            self.assertFalse(self.s.quest_available(quests.get(prototype.CELLAR_RETURN)))
            self.assertTrue(self.s.quest_available(quests.get(704)))
        with patch.object(time, 'time', return_value=now - 2):
            self.step(704)
            self.step(707)
            self.step(prototype.CELLAR_RETURN)
            self.step(700)
            self.assertFalse(self.s.quest_available(quests.get(prototype.CELLAR_RETURN)))
        bag = self.s.inv.bag_pieces()
        self.assertEqual(bag.get(1309, 0), 0)
        self.assertEqual(sum(bag.get(t, 0) for t in prototype.PARTS), 2)

    async def test_interrupted_box_exit_cannot_pay_twice(self):
        cid = self.s.char_id
        self.at(79, 678)
        self.envelope()
        self.at(608, 675)
        self.store.finish_quest(self.store.take_quest(cid, 698, {}, True), cid, 698)
        self.step(699)
        with patch.object(self.s, 'hand_in_way'):
            self.step(700)
            self.assertFalse(self.s.quest_available(quests.get(700)))
            stale = self.store.take_quest(cid, 700, {}, True)
            self.assertNotEqual(self.finish(stale), [0])
        bag = self.s.inv.bag_pieces()
        self.assertEqual(sum(bag.get(t, 0) for t in prototype.PARTS), 1)
        self.step(707)
        self.assertTrue(self.s.quest_available(quests.get(704)))

    async def test_complete_story_paid_repeat_visits_random_parts_and_one_reward(self):
        initial = self.store.money(self.s.char_id)[0]
        self.at(50, 646)
        intro = self.take(695)
        self.assertFalse(self.s.quest_available(quests.get(prototype.ASSEMBLY)))
        self.at(79, 6504)
        self.assertEqual(self.finish(intro), [0])
        question = self.take(696)
        self.at(79, 678)
        self.assertEqual(self.finish(question), [0])
        entry = self.take(697)
        self.assertNotEqual(self.finish(entry), [0])
        self.assertEqual(self.s.loc.id, 79)
        self.envelope()
        self.assertEqual(self.finish(entry), [0])
        delivery = self.take(698)
        self.side(608, 675, 'S')
        self.assertEqual(self.finish(delivery), [0])
        self.step(699)
        box = self.take(700)
        # A modified client's index cannot select the fourth part: draw stays server-side.
        with patch.object(quests.RNG, 'choices', return_value=[(1310, 1, 1)]):
            self.assertEqual(self.finish(box, 3), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(1310), 1)
        self.assertEqual(sum(self.s.inv.bag_pieces().get(t, 0) for t in prototype.PARTS), 1)
        self.assertEqual(self.s.loc.id, 608)
        self.assertNotEqual(self.finish(box), [0])
        self.assertNotIn(1309, self.s.inv.bag_pieces())
        self.assertFalse(self.s.quest_available(quests.get(prototype.CELLAR_RETURN)))
        unpaid = self.take(704)
        self.assertNotEqual(self.finish(unpaid), [0])
        self.store.drop_quest(unpaid, self.s.char_id)
        report = self.take(701)
        self.outside()
        self.at(50, 646)
        self.assertEqual(self.finish(report), [0])
        final = self.take(prototype.ASSEMBLY)
        self.assertNotEqual(self.finish(final), [0])
        visits = 1
        while not all(self.s.inv.bag_pieces().get(t, 0) for t in prototype.PARTS):
            self.at(79, 678)
            self.envelope()
            self.step(706)
            self.side(608, 675, 'S')
            self.step(704)
            self.step(700)
            visits += 1
            self.outside()
            self.assertLess(visits, 100)
        self.assertEqual(self.store.money(self.s.char_id)[0], initial - 30000 * visits)
        before = self.s.inv.bag_pieces()
        self.at(50, 646)
        self.assertEqual(self.finish(final), [0])
        after = self.s.inv.bag_pieces()
        self.assertEqual(after.get(prototype.WEAPON), 1)
        for part in prototype.PARTS:
            self.assertEqual(after.get(part, 0), before[part] - 1)
        self.assertTrue(self.store.quest_done(self.s.char_id, prototype.ASSEMBLY))
        self.assertFalse(self.s.quest_available(quests.get(prototype.ASSEMBLY)))
        self.assertNotEqual(self.finish(final), [0])
        self.s.inv.take_pieces(prototype.WEAPON, 1)
        self.assertFalse(self.s.quest_available(quests.get(prototype.ASSEMBLY)))
        self.assertIn((700, 608), self.arrivals)
        self.assertIn((704, 1009), self.arrivals)

    async def test_old_journal_survives_login_and_both_rewards_spend_separate_parts(self):
        cid = self.s.char_id
        for kind in (701, prototype.LEGACY_ASSEMBLY):
            self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                                  (cid, kind, 1))
        self.store.db.commit()
        old = self.store.take_quest(cid, prototype.LEGACY_ASSEMBLY, {}, True)
        self.at(50, 646)
        new = self.take(prototype.ASSEMBLY)
        self.s.load_character(cid)
        self.assertEqual(self.store.quest(old)['type'], prototype.LEGACY_ASSEMBLY)
        self.assertEqual(self.store.quest(new)['type'], prototype.ASSEMBLY)
        self.assertEqual(len(self.store.quests(cid)), 2)
        self.assertTrue(self.store.quest_done(cid, prototype.LEGACY_ASSEMBLY))
        self.assertFalse(self.store.quest_done(cid, prototype.ASSEMBLY))
        for part in prototype.PARTS:
            self.s.inv.give_pieces(part, 1)
        self.assertEqual(self.finish(old, 2), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(25815), 1)
        self.assertFalse(any(self.s.inv.bag_pieces().get(t, 0) for t in prototype.PARTS))
        self.assertNotEqual(self.finish(new), [0])
        self.assertIsNotNone(self.store.quest(new))
        self.assertFalse(self.store.quest_done(cid, prototype.ASSEMBLY))
        self.assertNotIn(prototype.WEAPON, self.s.inv.bag_pieces())
        for part in prototype.PARTS:
            self.s.inv.give_pieces(part, 1)
        self.assertEqual(self.finish(new), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(prototype.WEAPON), 1)
        self.assertTrue(self.store.quest_done(cid, prototype.ASSEMBLY))
        self.assertNotEqual(self.finish(old, 2), [0])
        self.assertNotEqual(self.finish(new), [0])
        self.s.load_character(cid)
        self.assertFalse(self.s.quest_available(quests.get(prototype.ASSEMBLY)))
        self.assertTrue(self.store.quest_done(cid, prototype.LEGACY_ASSEMBLY))

    async def test_old_choices_and_daily_limit_stay_available_after_prototype(self):
        cid = self.s.char_id
        for kind in (701, prototype.ASSEMBLY):
            self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                                  (cid, kind, 1))
        self.store.db.commit()
        self.at(50, 646)
        epoch = time.time()
        options = (25299, 25001, 25815, 26185)
        for index, weapon in enumerate(options):
            with self.subTest(weapon=weapon), patch('time.time', return_value=epoch + index * 86400):
                self.assertTrue(self.s.quest_available(quests.get(prototype.LEGACY_ASSEMBLY)))
                qid = self.take(prototype.LEGACY_ASSEMBLY)
                before = self.s.inv.bag_pieces()
                for part in prototype.PARTS:
                    self.s.inv.give_pieces(part, 1)
                self.assertEqual(self.finish(qid, index), [0])
                after = self.s.inv.bag_pieces()
                for option in options:
                    self.assertEqual(after.get(option, 0) - before.get(option, 0), int(option == weapon))
                self.assertFalse(any(after.get(t, 0) for t in prototype.PARTS))
                self.assertFalse(self.s.quest_available(quests.get(prototype.LEGACY_ASSEMBLY)))
                self.assertFalse(self.s.quest_available(quests.get(prototype.ASSEMBLY)))
                self.assertNotEqual(self.finish(qid, index), [0])

    async def test_reward_failure_rolls_back_parts_history_and_journal(self):
        cid = self.s.char_id
        self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                              (cid, 701, 1))
        self.store.db.commit()
        self.at(50, 646)
        for part in prototype.PARTS:
            self.s.inv.give_pieces(part, 1)
        qid = self.take(prototype.ASSEMBLY)
        before = self.store.money(cid), self.s.inv.rows()
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('injected reward failure')):
            self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual((self.store.money(cid), self.s.inv.rows()), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(cid, prototype.ASSEMBLY))
        self.assertEqual(self.finish(qid), [0])

    async def test_actual_fire_uses_base_shooting_and_rechecks_before_spending(self):
        # Stay in the ordinary fixture's combat field, with no quest/scene mocks.
        f = self.s.combat
        self.s.char.set_skill(progression.SHOOTING, 13)
        for spec in self.s.char.spec:
            spec[0] = 5
        fields = inventory.new_fields(prototype.WEAPON)
        root = fields.pop('root')
        fields.update(slot=inventory.PRIMARY, ammo_type=6098, ammo_count=2)
        row = self.store.create_item(self.s.char_id, prototype.WEAPON, root, **fields)
        ap = f.ap
        with patch.object(combat.Fighter, 'schedule_action') as schedule:
            f.use_fire(dict(obj=inventory.oid_of(row), target='00000008'))
        self.assertTrue(schedule.called)
        pending = schedule.call_args.args[5:]
        weapon = pending[3]
        self.assertIsNone(weapon.spec)
        self.assertEqual((weapon.dmin, weapon.dmax, weapon.num_shots), (675, 675, 1))  # Ordinary KS ammunition applies its 0.9 damage modifier.
        self.assertEqual(weapon.crit, progression.crit_chance(self.s.char, prototype.OTHER_WEAPON)[0])
        self.assertGreater(weapon.base_crit, 0)
        self.assertEqual(f.crit_evade_ranged(), progression.crit_chance(self.s.char, prototype.OTHER_WEAPON)[1])
        self.assertGreater(weapon.cone, 0)
        self.s.char.set_skill(progression.SHOOTING, 12)
        f.fire_now(*pending)
        self.assertEqual((self.store.item(row['uniq'])['ammo_count'], f.ap), (2, ap))
        self.s.char.set_skill(progression.SHOOTING, 13)
        with patch.object(self.case.rc, 'burst', return_value=(0, 0, 0, False)), \
                patch.object(combat.WEAR_RNG, 'random', return_value=0):
            f.fire_now(*pending)
        self.assertEqual((self.store.item(row['uniq'])['ammo_count'], f.ap), (1, ap - 30))

    async def test_repeated_same_part_cannot_replace_four_distinct_parts(self):
        cid = self.s.char_id
        self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)', (cid, 701, 1))
        self.store.db.commit()
        self.at(50, 646)
        self.s.inv.give_pieces(1310, 4)
        qid = self.take(prototype.ASSEMBLY)
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(1310), 4)
        self.assertFalse(self.store.quest_done(cid, prototype.ASSEMBLY))
        for part in (1311, 1312, 1313):
            self.s.inv.give_pieces(part, 1)
        self.s.inv.take_pieces(1312, 1)  # A stale complete journal is never proof of ownership.
        self.assertNotEqual(self.finish(qid), [0])
        self.assertFalse(self.store.quest_done(cid, prototype.ASSEMBLY))

    async def test_thirty_actual_shots_break_prototype_independently_of_random_wear(self):
        f = self.s.combat
        self.s.char.set_skill(progression.SHOOTING, 13)
        fields = inventory.new_fields(prototype.WEAPON)
        root = fields.pop('root')
        fields.update(slot=inventory.PRIMARY, ammo_type=6098, ammo_count=30)
        row = self.store.create_item(self.s.char_id, prototype.WEAPON, root, **fields)
        with patch.object(combat.Fighter, 'schedule_action') as schedule:
            f.use_fire(dict(obj=inventory.oid_of(row), target='00000008'))
        self.assertTrue(schedule.called)
        pending = schedule.call_args.args[5:]
        with patch.object(self.case.rc, 'burst', return_value=(0, 0, 0, False)) as burst, \
                patch.object(combat, 'round_wear', side_effect=AssertionError('No random Prototype wear')):
            for remaining in range(29, -1, -1):
                f.ap = 30
                f.fire_now(*pending)
                current = self.store.item(row['uniq'])
                self.assertEqual((current['brk'], current['ammo_count'], f.ap),
                                 (remaining, remaining, 0))
            # Even fresh ammunition cannot make the broken weapon fire again.
            self.store.update_item(row['uniq'], ammo_count=1)
            f.ap = 30
            f.fire_now(*pending)
        self.assertEqual(burst.call_count, 30)
        current = self.store.item(row['uniq'])
        self.assertEqual((current['brk'], current['ammo_count'], f.ap), (0, 1, 30))


class PrototypeRules(unittest.TestCase):
    def test_critical_uses_rifle_basis_gear_and_buffs_but_never_specialization(self):
        ch = progression.Character()
        ch.set_skill(progression.SHOOTING, 13)
        for spec in ch.spec:
            spec[0] = 5
        gear = sets.zero()
        gear['cp'], gear['ce'] = 7, 11
        ch.set_gear(gear, repeat=(2, 3))
        kind = prototype.OTHER_WEAPON
        rifle = progression.crit_chance(ch, items.RIFLE)
        self.assertEqual(progression.crit_chance(ch, kind), tuple(v - 5 for v in rifle))
        permanent = progression.crit_chance(ch, kind)
        with patch.object(ch, 'spec_level', side_effect=AssertionError('No specialization for Prototype')):
            self.assertEqual(progression.crit_chance(ch, kind), permanent)
        ch.effects = effects.zero()
        ch.effects['attribs'][progression.AGILITY] = 3
        ch.effects['attribs'][progression.PERCEPTION] = 2
        ch.effects['cp'], ch.effects['ce'] = 12, 17
        ch.set_gear(gear, repeat=(2, 3))
        full = progression.crit_chance(ch, kind)
        temporary = progression.temporary_crit(ch, kind)
        self.assertEqual(temporary, (19.5, 19.5))
        self.assertEqual(tuple(a - b for a, b in zip(full, permanent)), temporary)
        self.assertIsNone(progression.crit_chance(ch, 999))

    def test_published_profile_ammunition_and_player_text(self):
        si = items.params_of(prototype.WEAPON)
        self.assertEqual((si['h_damage_min'][0], si['h_damage_max'][0], si['fire_costs'][0]), (750, 750, 30))
        self.assertEqual((si['clip_size'], si['max_range'][0], si['opt_range'][0], si['end_opt_range'][0]), (30, 12, 8, 12))
        self.assertAlmostEqual(si['target_size'][0] / si['max_range'][0] * 100, 3.3)
        self.assertEqual(si['fire_mods'], [1, 0, 0])
        self.assertEqual(si['need_skills'], [13])
        self.assertEqual(si['need_specs_m'], 0)
        self.assertEqual((si['reload_cost'], si['reload_time']), (4, 1500))
        for round_id in (6098, 6095, 6097, 6099):
            self.assertIn(round_id, si['comp_array'])
        self.assertNotIn(6092, si['comp_array'])
        self.assertEqual(names.text(items.STRING_ID_OFFSET + prototype.WEAPON), 'Прототип')

    def test_retention_exchange_and_strict_shooting(self):
        si = items.params_of(prototype.WEAPON)
        self.assertEqual(si['exchang'], 0)
        self.assertFalse(si.get('quest'))
        self.assertFalse(barter.tradable(prototype.WEAPON))
        self.assertFalse(gold_trade.auctionable(prototype.WEAPON))
        self.assertEqual(auction.meta(prototype.WEAPON), (items.FIRE_ARM, 6, 13, 'Прототип'))
        for t in (prototype.WEAPON, *prototype.PARTS):
            self.assertFalse(combat.drops_on_death(t))
        self.assertFalse(combat.drops_on_death(25299))  # Applied range/accuracy blueprint.
        self.assertTrue(combat.drops_on_death(25287))   # Ordinary unmodified G36.
        ch = progression.Character()
        ch.set_skill(progression.MEDICINE, 17)
        row = dict(type_id=prototype.WEAPON, root=items.FIRE_ARM)
        for level in (0, 10, 12):
            ch.set_skill(progression.SHOOTING, level)
            self.assertIsNotNone(inventory.weapon_requirement_error(row, ch))
        ch.set_skill(progression.SHOOTING, 13)
        self.assertIsNone(inventory.weapon_requirement_error(row, ch))
        self.assertIsNone(combat.SPEC_OF_WEAPON.get(si['weapon_type']))
        self.assertGreater(combat.spread_factor(13, 0), combat.spread_factor(13, 5))
        hp, sp = combat.split_damage(750, 10, 1, False, 1000)
        self.assertGreater(sp, 0)
        self.assertLess(hp, 750)

    def test_random_part_weights_and_distinct_assembly_repeat_policies(self):
        box = quests.get(700)
        self.assertEqual(box.rew_obj, [])
        self.assertEqual(box.rew_random, [(t, 1, 1) for t in prototype.PARTS])
        final = quests.get(prototype.ASSEMBLY)
        self.assertEqual(final.rew_obj, [prototype.WEAPON])
        self.assertFalse(final.repeatable)
        self.assertEqual(final.level, 13)
        self.assertEqual(final.per_day, 0)
        self.assertEqual(quests.get(695).level, 13)
        self.assertIn(prototype.LEGACY_ASSEMBLY, quests.given_by(646))
        old = quests.get(prototype.LEGACY_ASSEMBLY)
        self.assertEqual(old.rew_obj, [25299, 25001, 25815, 26185])
        self.assertEqual((old.repeatable, old.per_day), (1, 1))
        self.assertEqual(old.name, 'Сборка оружия на выбор')
        self.assertEqual(final.name, 'Сборка «Прототипа»')

    def test_receipt_and_item_state_survive_database_reopen(self):
        with tempfile.TemporaryDirectory() as path:
            db = os.path.join(path, 'prototype.sqlite')
            store = accounts.Store(db)
            aid, _ = store.register('proto-persistence', 'local-test')
            cid, _ = store.create_character(aid, 'ProtoPersist', 0, '1')
            qid = store.take_quest(cid, prototype.ASSEMBLY, {}, True)
            fields = inventory.new_fields(prototype.WEAPON)
            root = fields.pop('root')
            fields.update(brk=17, max_break_cur=24, ammo_type=6098, ammo_count=7)
            with storage.atomic(store.db):
                row = store.create_item(cid, prototype.WEAPON, root, **fields)
                store.finish_quest(qid, cid, prototype.ASSEMBLY, require_active=True)
            serial = row['uniq']
            store.close()
            store = accounts.Store(db)
            try:
                self.assertTrue(store.quest_done(cid, prototype.ASSEMBLY))
                self.assertEqual(tuple(store.item(serial)[k] for k in
                                       ('brk', 'max_break_cur', 'ammo_type', 'ammo_count')), (17, 24, 6098, 7))
                store.db.execute('DELETE FROM items WHERE uniq=?', (serial,))
                store.db.commit()
                self.assertTrue(store.quest_done(cid, prototype.ASSEMBLY))
            finally:
                store.close()


if __name__ == '__main__':
    run_cases(PrototypeRules, PrototypeRoute)
