"""Real corpse/pickup and hand-in paths for festival tokens and all magazine parts."""
import json
import random
import unittest
from unittest.mock import patch

import accounts
import barter
import combat
import gold_trade
import inventory
import items
import maghrib_tokens as tokens
import mail
import mobs
import natty_pages
import quests
import rooms
import server
import world
import test_release_battle as battle
from testkit import run_cases
from test_scanner_loot import FixedRandom


class QuestRecovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = battle.BattleFixes()
        await self.case.asyncSetUp()
        self.store, self.rc = self.case.store, self.case.rc
        self.s = self.case.players[0]
        self.cid = self.s.char_id
        self.frames = self.s.writer.frames
        self.s.over_weight = lambda *_: False

    async def asyncTearDown(self):
        for bag in self.rc.loot.values():
            if bag.expiry:
                bag.expiry.cancel()
        await self.case.asyncTearDown()

    def at(self, loc, npc):
        self.case.loc.id = loc
        self.case.room.npcs[500] = rooms.NPC(self.s.pos, npc, server.world.COMMONER)

    def done(self, kind):
        self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                              (self.cid, kind, 1))
        self.store.db.commit()

    def take(self, kind):
        self.frames.clear()
        npc = self.s.npc_type(500)
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(npc).index(kind)))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        return next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)

    def finish(self, qid):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=qid, obj_idx=0))
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def corpse(self, kind, scanner=1, restricted=True):
        wanted = quests.wanted_things(self.store, self.cid, self.s.inv.bag_pieces())
        target = mobs.Mob(999, kind, self.s.pos)
        target.quest_wants = wanted
        target.loot_level = 20 if restricted else target.stats.level
        target.loot_multiplier = 0 if restricted else scanner
        target.scanner_multiplier = scanner
        with patch.object(combat, 'RNG', FixedRandom()):
            rows = self.rc.drop_loot(target)
        if rows:
            self.rc.add_to_bag(self.s.pos, rows)
            self.s.combat.open_loot(dict(target=self.s.pos))
            self.frames.clear()
            self.s.cmd_ss_upd(dict(s_status=3))
            self.s.count_bag()  # Run the recount normally queued by BAG_COMMANDS.
            self.assertIn(0, [p['res'] for c, p in self.frames if c == 'cmdAck'])
        return rows

    async def test_all_sixteen_pages_four_assemblies_and_final_reward(self):
        self.at(37, 106)
        intro = self.take(231)
        self.assertEqual(self.finish(intro), [0])
        final = self.take(232)
        for kind, first, part, sources in ((233, 420, 416, (259, 271)),
                                          (234, 424, 417, (301, 315)),
                                          (235, 428, 418, (348, 362)),
                                          (236, 432, 419, (395, 399))):
            qid = self.take(kind)
            self.assertNotEqual(self.finish(qid), [0])
            self.case.loc.id = 84
            rows = []
            for source in sources:
                self.assertTrue(set(natty_pages.SOURCES[source][0]) <= set(range(first, first + 4)))
                rows += self.corpse(source, scanner=3)
            self.assertEqual(sorted(r['type_id'] for r in rows), list(range(first, first + 4)))
            self.assertTrue(self.store.quest(qid)['complete'])
            self.assertTrue(any(c == 'q_di_bring_l_obj' and p['complete'] for c, p in self.frames))
            self.at(37, 106)
            self.assertEqual(self.finish(qid), [0])
            self.assertTrue(all(t not in self.s.inv.bag_pieces() for t in range(first, first + 4)))
            self.assertEqual(self.s.inv.bag_pieces().get(part), 1)
            self.assertNotEqual(self.finish(qid), [0])
        before = self.store.money(self.cid)
        self.assertEqual(self.finish(final), [0])
        self.assertEqual(self.store.money(self.cid), (before[0] + 75000, before[1]))
        self.assertFalse(any(t in self.s.inv.bag_pieces() for t in range(416, 420)))
        self.assertNotEqual(self.finish(final), [0])

    async def test_mauser_uses_only_ordinary_patrol_tokens_and_camp_farming_is_closed(self):
        self.at(62, 103)
        self.done(222)
        intro = self.take(223)
        self.assertEqual(self.finish(intro), [0])
        qid = self.take(224)
        # Model a previously owned retired stack, without reissuing it.
        self.store.create_item(self.cid,tokens.FESTIVAL,**inventory.new_fields(tokens.FESTIVAL,30))
        # A journal marked complete before the update must not bypass payment.
        self.store.update_quest(qid,{'obj_num':[30]},True)
        self.assertNotEqual(self.finish(qid), [0])
        self.case.loc.id = 85
        self.assertEqual(self.corpse(305), [])
        self.case.loc.id = 123
        for i in range(30):
            rows = self.corpse(98, scanner=3, restricted=False)
            self.assertEqual([(r['type_id'], r['count']) for r in rows], [(tokens.ORDINARY, 1)])
        self.at(62, 103)
        self.assertEqual(self.finish(qid), [0])
        self.assertNotIn(tokens.ORDINARY, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(tokens.FESTIVAL), 30)
        self.assertEqual(self.s.inv.bag_pieces().get(25666), 1)
        self.assertNotEqual(self.finish(qid), [0])

    async def test_personal_token_blocks_ground_mail_barter_and_sale(self):
        self.assertTrue(items.out_of_game(tokens.FESTIVAL))
        row = self.store.create_item(self.cid,tokens.FESTIVAL,**inventory.new_fields(tokens.FESTIVAL,1))
        self.assertTrue(items.params_of(tokens.FESTIVAL)['quest'])
        self.assertFalse(barter.tradable(tokens.FESTIVAL))
        self.assertFalse(mail.postable(tokens.FESTIVAL))
        self.assertFalse(gold_trade.transferable(tokens.FESTIVAL))
        self.assertEqual(gold_trade.afro_sale_unit(tokens.FESTIVAL, items.params_of(tokens.FESTIVAL)), 0)
        self.assertFalse(combat.drops_on_death(tokens.FESTIVAL))
        self.s.combat.open_loot(dict(target=self.s.pos))
        self.frames.clear()
        self.s.cmd_ss_upd(dict(s_status=2, obj=inventory.oid_of(row)))
        self.assertNotIn(0, [p['res'] for c, p in self.frames if c == 'cmdAck'])
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)

    async def test_legacy_migration_preserves_items_progress_and_single_reward(self):
        self.at(62, 103)
        self.done(223)
        self.s.inv.give_pieces(tokens.ORDINARY, 17)
        qid = self.store.take_quest(self.cid, 18400, {'obj_num': [17]}, False)
        before = self.store.items_of(self.cid)
        self.store.db.execute('DELETE FROM migrations WHERE name=?',
                              ('maghrib-festival-single-mauser-2026-12-05',))
        self.store.db.commit()
        accounts.migrate(self.store.db)
        accounts.migrate(self.store.db)
        row = self.store.quest(qid)
        self.assertEqual(row['type'], 224)
        self.assertEqual(json.loads(row['progress_json']), {'obj_num': [17]})
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertNotIn(18400, quests.QUESTS)
        self.assertTrue(self.s.quest_available(quests.get(224)))
        self.store.update_quest(qid,{'obj_num':[30]},True)
        self.assertNotEqual(self.finish(qid),[0])
        self.case.loc.id = 85
        self.assertEqual(self.corpse(305), [])
        self.case.loc.id = 123
        for _ in range(13):
            rows = self.corpse(98, scanner=3, restricted=False)
            self.assertEqual([(r['type_id'], r['count']) for r in rows], [(tokens.ORDINARY, 1)])
        self.at(62, 103)
        self.assertEqual(self.finish(qid), [0])
        self.assertNotEqual(self.finish(qid), [0])
        self.assertTrue(self.s.quest_available(quests.get(224)))
        # A paid repeatable exchange stays available with a dependent quest.
        dependent = quests.Quest(dict(type=900098, kind='bring_l_obj', name='reward consumer',
                                      objs=[dict(obj=25666, num=1)], give=[106], take=[106]))
        self.store.take_quest(self.cid, dependent.type, dependent.fresh_progress(), False)
        with patch.dict(quests.QUESTS, {dependent.type: dependent}):
            self.assertTrue(quests.get(224).feeds(dependent))
            self.assertTrue(self.s.quest_available(quests.get(224)))
            self.assertTrue(self.s.quest_available(quests.get(224), self.s.quest_status_state(224)))
        self.assertEqual(self.s.inv.bag_pieces().get(25666), 1)


    def assert_mauser_history_preserved(self, completed_type):
        self.at(62, 103)
        self.done(223)
        self.done(completed_type)
        self.s.inv.give_pieces(tokens.ORDINARY, 30)
        qid = self.store.take_quest(self.cid, 18400, {'obj_num': [30]}, True)
        before = self.store.items_of(self.cid)
        money = self.store.money(self.cid)
        accounts.preserve_maghrib_festival(self.store.db)
        self.store.db.commit()
        self.store.quests_changed(self.cid)
        self.assertTrue(self.store.quest_done(self.cid, 224))
        self.assertIsNone(self.store.quest(qid))
        self.assertTrue(self.s.quest_available(quests.get(224)))
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual(self.store.money(self.cid), money)
        self.assertNotIn(25666, self.s.inv.bag_pieces())
        # History survives; a fresh paid exchange is now deliberately allowed.
        fresh = self.take(224)
        self.assertEqual(self.finish(fresh), [0])
        self.assertNotEqual(self.finish(fresh), [0])
        self.assertNotIn(tokens.ORDINARY, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(25666), 1)

    async def test_saved_mauser_stays_closed_but_fresh_exchange_opens_after_current_completion(self):
        self.assert_mauser_history_preserved(224)

    async def test_saved_mauser_stays_closed_but_fresh_exchange_opens_after_legacy_completion(self):
        self.assert_mauser_history_preserved(18400)

    async def test_two_old_mauser_journals_share_one_reward_and_preserve_unused_tokens(self):
        self.at(62, 103)
        self.done(223)
        self.s.inv.give_pieces(tokens.ORDINARY, 60)
        legacy = self.store.take_quest(self.cid, 18400, {'obj_num': [30]}, True)
        current = self.store.take_quest(self.cid, 224, {'obj_num': [30]}, True)
        accounts.preserve_maghrib_festival(self.store.db)
        self.store.db.commit()
        self.store.quests_changed(self.cid)
        self.assertEqual([(r['q_id'], r['type']) for r in self.store.quests(self.cid)], [(legacy, 224)])
        self.assertEqual(self.finish(legacy), [0])
        before = self.store.items_of(self.cid)
        self.assertNotEqual(self.finish(legacy), [0])
        self.assertNotEqual(self.finish(current), [0])
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual(self.s.inv.bag_pieces().get(tokens.ORDINARY), 30)
        self.assertEqual(self.s.inv.bag_pieces().get(25666), 1)
        self.assertIsNone(self.store.quest(legacy))


class TokenSources(unittest.TestCase):
    def test_only_one_mauser_exchange_and_one_reward_model(self):
        mausers = [q for q in quests.QUESTS.values() if q.name.startswith('Веселый праздник: Маузер')]
        self.assertEqual([q.type for q in mausers], [224])
        q = mausers[0]
        self.assertEqual((q.give, q.take), ([103], [103]))
        self.assertEqual(q.wants(), [(tokens.ORDINARY, 30)])
        self.assertEqual((q.rew_obj, q.num_rew_obj), ([25666], [1]))
        self.assertTrue(q.repeatable)
        self.assertTrue(q.service)
        self.assertEqual(mobs.stats(tokens.SHARED_PATROL).level, 19)
        for qt in tokens.RETIRED_MAUSER_QUESTS:
            self.assertIsNone(quests.get(qt))

    def test_actual_patrol_sources_and_quantity_ignore_scanners(self):
        sources = {(123,98)}
        for loc, kind in sources:
            for scanner in (1, 3):
                drops = mobs.loot_for(mobs.stats(kind), random.Random(17), {tokens.FESTIVAL, tokens.ORDINARY},
                                     loc_id=loc, killer_level=mobs.stats(kind).level,
                                     multiplier=scanner, scanner_multiplier=scanner)
                self.assertEqual([(t, n) for t, n in drops if t in (tokens.FESTIVAL, tokens.ORDINARY)],
                                 [(tokens.ORDINARY, 1)])
        for loc in (85, 87, 84):
            drops = mobs.loot_for(mobs.stats(305), random.Random(17), (), loc_id=loc, killer_level=7)
            self.assertFalse(any(t in (tokens.ORDINARY, tokens.FESTIVAL) for t, _ in drops))
        loc, kind = next(iter(sources))
        self.assertEqual(mobs.loot_for(mobs.stats(kind), random.Random(17), (),
                                      loc_id=loc, killer_level=24), [])

    def test_no_exchange_has_a_camp_token_drop_or_accepts_retired_tokens(self):
        for qt in (224,225,226,227,228,229):
            q=quests.get(qt)
            self.assertEqual({t for t,n in q.wants()},{tokens.ORDINARY})
            self.assertFalse(q.drops)
        for kind in range(301,312):
            self.assertFalse({tokens.ORDINARY,tokens.FESTIVAL} & dict(mobs.quest_table(kind)).keys())
        self.assertTrue(items.out_of_game(tokens.FESTIVAL))
        self.assertFalse(any(tokens.FESTIVAL in [t for t,n in q.wants()] for q in quests.QUESTS.values()))

    def test_all_low_level_sources_reject_wanted_legacy_tokens_even_with_scanner(self):
        # Include the former authored seven-cell patrol ring and random ambushes.
        sources={(loc,kind,None) for loc in (85,87,84) for kind in range(301,312)}
        sources.update((loc,row['type'],None) for loc,rows in world.placements().items()
                       for row in rows if row.get('patrol')==85 and row['type'] in range(301,312))
        sources.add((world.pack(5993,1720),305,85))
        for loc,kind,camp in sources:
            for level in (7,24):
                drops=mobs.loot_for(mobs.stats(kind),FixedRandom(),{286,60027},loc_id=loc,
                    ambush_camp=camp,killer_level=level,multiplier=3,scanner_multiplier=3)
                self.assertFalse(any(t in (286,60027) for t,n in drops),(loc,kind,level))


if __name__ == '__main__':
    run_cases(QuestRecovery, TokenSources)
