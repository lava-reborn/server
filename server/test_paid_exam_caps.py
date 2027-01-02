"""Paid XP services preserve books/payment when learned stats are already capped.

Uses the established isolated QuestTransactions session/SQLite fixture.
NPC lookup is supplied; this verifies payments/books/XP, not walking/client UI.
"""
import copy
import unittest
from unittest.mock import patch
import inventory,items,progression,quests,server
from test_quest_transactions import QuestTransactions
from test_quest_state import contact
from testkit import run_cases
scope = dict(changed_types=list(range(379,401)),
             all_paid_pure_xp_services=[q.type for q in quests.QUESTS.values()
                 if q.service and q.has_fee and(q.rew_xp or q.rew_spec_xp)
                 and not(q.rew_afro or q.rew_gold or q.rew_obj or q.rew_also or q.rew_random)])

class PaidExamCaps(unittest.TestCase):
    give=QuestTransactions.give
    def setUp(self):
        native_given_by=quests.given_by
        QuestTransactions.setUp(self)
        self.enterContext(patch.object(quests,'given_by',side_effect=native_given_by))
        self.store.finish_quest(0,self.cid,367)
        self.s.char.afro=10000000;self.s.char.gold=10000
        for skill in range(progression.SKILLS):self.s.char.set_skill(skill,18)
        for i in range(progression.SPECS):self.s.char.set_spec(i,4)
        self.s.char.save(self.store)
    def select(self,t):
        self.q=quests.get(t);contact(self.s, self.q.give[0])
        self.s._quest_status_snapshot=None
        return self.q
    def ready(self):
        for t,n,m in self.q.objs:
            for _ in range(n):self.give(t)
        progress=self.q.bag_progress(self.s.inv.bag_pieces())
        return self.store.take_quest(self.cid,self.q.type,progress,True)
    def request_take(self):
        self.frames.clear();self.s.cmd_q_st(dict(mob=1,q_idx=quests.given_by(self.q.give[0]).index(self.q.type)))
        return [p['res']for c,p in self.frames if c=='cmdAck']
    def finish(self,qid):
        self.frames.clear();self.s.cmd_q_co(dict(q_id=qid,mob=1,obj_idx=0))
        return [p['res']for c,p in self.frames if c=='cmdAck']
    def snap(self):
        return copy.deepcopy((self.store.money(self.cid),[dict(r)for r in self.s.inv.rows()],[dict(r)for r in self.store.load_stats(self.cid)],self.s.char.rows(),[dict(r)for r in self.store.quests(self.cid)]))
    def history(self):return self.store.quests_done_since(self.cid,0,[self.q.type])
    def test_manual_uses_effective_shooting_like_the_trainer(self):
        self.select(386)
        for skill in range(progression.SKILLS):
            self.s.char.set_skill(skill, 0)
        self.s.char.set_skill(progression.SHOOTING, 12)
        self.s.char.set_spec(6, 2)
        self.assertFalse(self.s.quest_available(self.q))
        self.s.char.bonus_skills[progression.SHOOTING] = 1
        self.assertTrue(self.s.quest_available(self.q))

    def test_saved_second_level_specs_at_learning_threshold(self):
        for t in (382, 393, 386, 397):
            with self.subTest(exam=t):
                self.select(t)
                spec = self.q.requires_spec[0]
                minimum = progression.SPEC_MIN_SKILL[spec]
                for skill in range(progression.SKILLS):
                    self.s.char.set_skill(skill, 0)
                self.s.char.set_skill(progression.SHOOTING, minimum)
                self.s.char.set_spec(spec, 2)
                self.s.char.spec[spec][1] = 123
                self.s.char.save(self.store)
                self.s.char = progression.Character.load(self.store, self.cid)
                self.assertEqual(self.s.skill_level(), minimum)
                self.s.cmd_q_status(dict(q_type=t))
                self.assertEqual(self.frames[-1][1]['status'], 1)
                self.assertEqual(self.q.si_frame()[1]['level'], minimum)
                self.give(self.q.objs[0][0])
                self.assertEqual(self.request_take(), [0])
                qid = self.store.quests(self.cid)[0]['q_id']
                self.assertEqual(self.finish(qid), [0])
                xp = 123 + self.q.rew_spec_xp[0][1]
                levels, remainder = divmod(xp, progression.spec_xp_max(2))
                self.assertEqual(self.s.char.spec[spec][:2], [2 + levels, remainder])

    def test_firearm_exams_recheck_shooting_on_offer_and_saved_handin_at_both_schools(self):
        for t in scope['changed_types']:
            self.select(t)
            spec=self.q.requires_spec[0]
            minimum=progression.SPEC_MIN_SKILL[spec]
            if not minimum:
                continue
            self.s.char.set_spec(spec,0)  # Legacy purchase before skill gates.
            self.s.char.set_skill(progression.SHOOTING,minimum-1)
            self.s.char.save(self.store)
            for npc in self.q.give:
                with self.subTest(quest=t,npc=npc,minimum=minimum):
                    contact(self.s,npc)
                    before=self.snap()
                    self.assertFalse(self.s.quest_available(self.q))
                    self.frames.clear()
                    self.s.cmd_q_st(dict(mob=1,q_idx=quests.given_by(npc).index(t)))
                    self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[server.RES_NOT_AVAILABLE])
                    self.assertEqual(self.snap(),before)
            contact(self.s,self.q.take[0])
            qid=self.ready();before=self.snap();hist=self.history()
            self.s._quest_status_snapshot=None
            self.assertFalse(self.s.quest_available(self.q))
            self.assertEqual(self.finish(qid),[server.RES_NOT_AVAILABLE])
            self.assertEqual(self.snap(),before);self.assertEqual(self.history(),hist)
            self.s.char.set_skill(progression.SHOOTING,minimum)
            self.s.char.save(self.store)
            self.assertTrue(self.s.quest_available(self.q))
            self.assertEqual(self.finish(qid),[0]);self.assertEqual(self.history(),hist+1)
            paid=self.snap();self.assertEqual(self.finish(qid),[server.RES_NO_SUCH])
            self.assertEqual(self.snap(),paid)

    def test_all_paid_pure_xp_services_guard_against_a_fully_capped_character(self):
        self.assertTrue(set(range(379,401)) <= set(scope['all_paid_pure_xp_services']))
        self.assertTrue(all(quests.get(t).until_max for t in scope['all_paid_pure_xp_services']))
    def test_every_exam_at_v_and_legacy_vi_refuses_take_and_old_handin_without_loss(self):
        for t in scope['changed_types']:
            self.select(t);spec=self.q.requires_spec[0]
            for level in (5,6):
                with self.subTest(quest=t,learned=level):
                    self.s.char.spec[spec]=[level,45000001,progression.spec_xp_max(level)];self.s.char.save(self.store)
                    before=self.snap();self.assertEqual(self.request_take(),[server.RES_NOT_AVAILABLE]);self.assertEqual(self.snap(),before)
                    qid=self.ready();before=self.snap();hist=self.history()
                    self.assertEqual(self.finish(qid),[server.RES_NOT_AVAILABLE]);self.assertEqual(self.snap(),before);self.assertEqual(self.history(),hist)
                    self.assertEqual(self.finish(qid),[server.RES_NOT_AVAILABLE]);self.assertEqual(self.snap(),before)
                    self.store.drop_quest(qid,self.cid)
            self.s.char.set_spec(spec,4);self.s.char.save(self.store)
    def test_learned_iv_with_real_pistol_pouch_effective_v_still_gains_xp(self):
        self.select(392);spec=self.q.requires_spec[0]
        row=self.give(3604);self.store.update_item(row['uniq'],slot=inventory.BELT)
        self.s.char.set_gear(inventory.gear_bonus(self.s.inv.rows(),self.s.char))
        self.assertEqual((self.s.char.spec[spec][0],self.s.char.spec_level(spec)),(4,5))
        qid=self.ready();purse=self.store.money(self.cid);before=self.s.char.spec[spec][1]
        self.assertEqual(self.finish(qid),[0]);self.assertEqual(self.s.char.spec[spec][1],before+80000)
        self.assertEqual(self.store.money(self.cid),(purse[0],purse[1]-100));self.assertNotIn(4312,self.s.inv.bag_pieces())
        paid=self.snap();self.assertEqual(self.finish(qid),[server.RES_NO_SUCH]);self.assertEqual(self.snap(),paid)
    def test_afro_exam_keeps_working_when_skill_can_grow_but_specialisation_is_full(self):
        self.select(389);spec=self.q.requires_spec[0];self.s.char.set_spec(spec,5);self.s.char.spec[spec][1]=45000000
        self.s.char.set_skill(progression.INDUSTRY,16);self.s.char.save(self.store)
        qid=self.ready();purse=self.store.money(self.cid);xp=self.s.char.skill[progression.INDUSTRY][1]
        self.assertEqual(self.finish(qid),[0]);self.assertEqual(self.s.char.skill[progression.INDUSTRY][1],xp+40000)
        self.assertEqual(self.s.char.spec[spec][:2],[5,45000000]);self.assertEqual(self.store.money(self.cid),(purse[0]-25000,purse[1]));self.assertNotIn(4322,self.s.inv.bag_pieces())
    def test_afro_exam_reaching_18_pays_once_then_refuses_take_and_old_active_without_fee(self):
        self.select(389);spec=self.q.requires_spec[0]
        self.s.char.set_spec(spec,5);self.s.char.spec[spec][1]=45000000
        self.s.char.set_skill(progression.INDUSTRY,17)
        self.s.char.skill[progression.INDUSTRY][1]=progression.skill_xp_max(17)-10
        self.s.char.save(self.store)
        qid=self.ready();purse=self.store.money(self.cid);hist=self.history()
        self.assertEqual(self.finish(qid),[0])
        self.assertEqual(self.s.char.skill[progression.INDUSTRY],
                         [18,0,progression.skill_xp_max(18)])
        self.assertEqual(self.s.char.spec[spec][:2],[5,45000000])
        self.assertEqual(self.store.money(self.cid),(purse[0]-25000,purse[1]))
        self.assertNotIn(4322,self.s.inv.bag_pieces());self.assertEqual(self.history(),hist+1)
        paid=self.snap();self.assertEqual(self.finish(qid),[server.RES_NO_SUCH]);self.assertEqual(self.snap(),paid)
        before=self.snap();self.assertEqual(self.request_take(),[server.RES_NOT_AVAILABLE]);self.assertEqual(self.snap(),before)
        old=self.ready();before=self.snap();hist=self.history()
        self.assertEqual(self.finish(old),[server.RES_NOT_AVAILABLE]);self.assertEqual(self.snap(),before)
        self.assertEqual(self.history(),hist)

    def test_reaching_v_from_a_lower_level_consumes_one_book_and_clips_new_overflow(self):
        self.select(400);spec=self.q.requires_spec[0];self.s.char.spec[spec]=[4,progression.spec_xp_max(4)-10,progression.spec_xp_max(4)];self.s.char.save(self.store)
        qid=self.ready();purse=self.store.money(self.cid)
        self.assertEqual(self.finish(qid),[0]);self.assertEqual(self.s.char.spec[spec][:2],[5,0]);self.assertEqual(self.store.money(self.cid),(purse[0],purse[1]-100))
        self.assertNotIn(4322,self.s.inv.bag_pieces());self.assertIsNone(self.store.quest(qid));self.assertEqual(self.history(),1)
    def test_error_after_xp_and_fee_writes_rolls_back_book_money_history_and_stats(self):
        self.select(400);qid=self.ready();before=self.snap();hist=self.history();native=self.store.save_character_state;calls=0
        def fail(*a,**kw):
            nonlocal calls
            native(*a,**kw);calls+=1
            if calls==2:raise RuntimeError('fault after fee state write')
        with patch.object(self.store,'save_character_state',side_effect=fail):self.assertEqual(self.finish(qid),[1])
        self.assertEqual(calls,2);self.assertEqual(self.snap(),before);self.assertEqual(self.history(),hist)
        self.assertEqual(self.finish(qid),[0]);after=self.snap();self.assertEqual(self.finish(qid),[server.RES_NO_SUCH]);self.assertEqual(self.snap(),after)

if __name__=='__main__':run_cases(PaidExamCaps)
