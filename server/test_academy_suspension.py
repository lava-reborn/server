"""Paid academy lessons stay closed; shared book exams and collection dailies work."""
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
logging.disable(logging.CRITICAL)

import accounts
import progression
import quests
import server
import world
from test_quest_state import contact, session
from testkit import run_cases


# book, assembly, A exam, G exam, Abu teacher, specialisation, minimum level
MANUALS = (
    (4320, 368, 379, 390, 1425, 'unarmed', 0),
    (4321, 369, 380, 391, 1425, 'blades', 0),
    (4312, 370, 381, 392, 1426, 'pistols', 0),
    (4313, 371, 384, 395, 1426, 'shotguns', 4),
    (4316, 372, 383, 394, 1426, 'rifles', 6),
    (4315, 373, 382, 393, 1426, 'assault', 12),
    (4314, 374, 385, 396, 1426, 'smg', 8),
    (4317, 375, 386, 397, 1426, 'machineguns', 16),
    (4318, 376, 388, 399, 1427, 'first_aid', 0),
    (4319, 377, 387, 398, 1427, 'surgery', 0),
    (4322, 378, 389, 400, 1428, 'mining', 0),
)


HALFA_EXAMINERS = {379:718, 380:718, 381:719, 382:719, 383:719,
                   384:718, 385:858, 386:859, 387:858, 388:858, 389:718}

class AcademySuspension(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        previous = server.STORE
        server.STORE = self.store
        self.addCleanup(setattr, server, 'STORE', previous)
        aid, _ = self.store.register('academy-test', 'local-only')
        self.cid, _ = self.store.create_character(aid, 'AcademyTest', 0, '1')
        self.s = session(self.store, level=17, char_id=self.cid)
        self.s.char = progression.Character.load(self.store, self.cid)
        for skill in self.s.char.skill:
            skill[:] = [17, 0, progression.skill_xp_max(17)]
        for idx in progression.LEARNABLE:
            self.s.char.spec[idx] = [0, 0, progression.spec_xp_max(0)]
        self.s.char.afro, self.s.char.gold = 123456, 100000
        self.s.char.save(self.store)
        self.s.closed, self.s.transport, self.s.residence_timer = False, None, None
        self.s.close = lambda force=False: setattr(self.s, 'closed', True)
        self.npc = 1425
        self.s.loc = NS(id=1295, width=64, height=128, spawns=[])
        self.s.room = NS(npc=lambda _: (0, self.npc, world.COMMONER))
        self.s.pos = 0
        self.s.active = self.store.character(self.cid)
        self.s.fee_shown, self.s.skill_shown = {}, {}
        self.frames, self.messages = [], []
        self.s.send = lambda cmd, **p: self.frames.append((cmd, p))
        self.s.send_player_info = lambda: None
        self.s.say = self.s.answer = self.messages.append

    def snapshot(self):
        return (self.store.character(self.cid), self.s.inv.rows(),
                [dict(r) for r in self.store.load_stats(self.cid)],
                [dict(r) for r in self.store.db.execute(
                    'SELECT * FROM char_quests_done WHERE char_id=? ORDER BY id', (self.cid,))],
                [dict(r) for r in self.store.db.execute(
                    'SELECT * FROM money_ledger WHERE char_id=? ORDER BY id', (self.cid,))],
                self.s.char.rows(), self.s.char.afro, self.s.char.gold)

    def test_gate_matches_all_paid_lessons_and_restored_collection_dailies(self):
        data = Path(__file__).resolve().parents[1] / 'data/questgen_academy.json'
        lessons = {q['type'] for q in json.loads(data.read_text(encoding='utf-8'))['quests']}
        self.assertEqual(len(lessons), 75)
        self.assertEqual(quests.DISABLED_ACADEMY_LESSONS, lessons)
        self.assertTrue(all(quests.acquisition_blocked(quests.get(t)) for t in lessons))
        available = {q.type for q in quests.QUESTS.values()
                     if set(q.give) & {1425, 1426, 1427, 1428}
                     and (q.rew_xp or q.rew_spec_xp) and not quests.acquisition_blocked(q)}
        self.assertEqual(available, {967, 18420, 18421} | set(range(379, 401)))

    def take(self, kind):
        self.frames.clear()
        self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(self.npc).index(kind)))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        return next(p['q_id'] for c, p in self.frames if c.startswith('q_di_'))

    def finish(self, active):
        self.frames.clear()
        self.s.cmd_q_co(dict(q_id=active, mob=1, obj_idx=0))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertIsNone(self.store.quest(active))

    @staticmethod
    def xp_total(row, ceiling):
        return sum(ceiling(level) for level in range(row[0])) + row[1]

    def test_exam_dialogues_match_fees_and_rewards(self):
        for kind in range(379, 401):
            with self.subTest(kind=kind):
                q = quests.get(kind)
                start = q.strings()[q.si_frame()[1]['start_desc']]
                self.assertEqual(start.count('<b>'), start.count('</b>'))
                self.assertEqual(start.count('<b>Задача:</b>'), 1)
                self.assertIn('1 G' if q.cost_gold else '25 000 афро', start)
                self.assertIn('80 000' if q.cost_gold else '40 000', start)
                self.assertTrue(q.texts[quests.NOTFINISH].startswith('Возьми'))
                self.assertNotIn('300000 из 800', q.texts[quests.FINISH])

    def test_manual_profiles_share_all_existing_ids_fees_and_gates(self):
        teachers = [1425, 1426, 1427, 1428]
        self.assertTrue(set(teachers) <= {t for _cell, t in world.location(1295).spawns})
        intro = quests.get(367)
        self.assertEqual((intro.give, intro.take, intro.repeatable, intro.has_fee),
                         ([72] + teachers, [72] + teachers, 0, False))
        self.assertEqual([quests.get(t).level for t in (276, 283, 965, 966)], [16, 16, 0, 0])
        for book, assembly, afro, gold, teacher, key, level in MANUALS:
            spec = quests.SPEC_KEYS[key]
            q = quests.get(assembly)
            self.assertEqual((q.give, q.take, q.rew_obj, q.cost_afro, q.cost_gold,
                              len(q.wants()), q.service, q.per_day),
                             ([6764, teacher], [6764, teacher], [book], 25000, 0, 6, True, 0))
            for kind, is_gold in ((afro, False), (gold, True)):
                q = quests.get(kind)
                self.assertEqual((q.give, q.take),
                                 ([HALFA_EXAMINERS[afro], teacher], q.give))
                self.assertEqual((q.wants(), q.cost_afro, q.cost_gold, q.requires_spec,
                                  q.rew_spec_xp, q.rew_xp, q.level, q.need_all,
                                  q.repeatable, q.service, q.per_day, q.until_max),
                                 ([(book, 1)], 0 if is_gold else 25000, 100 if is_gold else 0,
                                  [spec], [(spec, 80000 if is_gold else 40000)],
                                  [] if is_gold else [(progression.SPEC_SKILL[spec], 40000)],
                                  level, [367], 1, True, 0, True))

    def test_all_manual_services_are_available_at_16_in_halfa_and_abu(self):
        for skill in range(progression.SKILLS):
            self.s.char.set_skill(skill, 16)
        self.s.char.save(self.store)
        for loc in (52, 1295):
            self.s.loc.id = loc
            native = {t for _cell, t in world.location(loc).spawns}
            self.assertTrue(set(HALFA_EXAMINERS.values()) <= native if loc == 52
                            else {1425, 1426, 1427, 1428} <= native)
            self.assertIn(72 if loc == 52 else 1425, quests.get(367).give)
            self.assertTrue(self.s.quest_available(quests.get(367)))
            for kind in range(379, 401):
                self.assertFalse(self.s.quest_available(quests.get(kind)))
        self.store.finish_quest(0, self.cid, 367)
        for loc in (52, 1295):
            self.s.loc.id = loc
            native = {t for _cell, t in world.location(loc).spawns}
            for _book, assembly, afro, gold, teacher, _key, _level in MANUALS:
                assembler = 6764 if loc == 52 else teacher
                examiner = HALFA_EXAMINERS[afro] if loc == 52 else teacher
                for kind, npc in ((assembly, assembler), (afro, examiner), (gold, examiner)):
                    with self.subTest(loc=loc, quest=kind):
                        self.assertIn(npc, native)
                        self.assertIn(npc, quests.get(kind).give)
                        self.assertIn(npc, quests.get(kind).take)
                        self.npc = npc
                        contact(self.s, npc)
                        self.frames.clear()
                        self.s.cmd_q_status(dict(q_type=kind))
                        self.assertEqual([p['status'] for c, p in self.frames
                                          if c == 'q_status'], [1])

    def test_new_abu_student_assembles_all_books_and_pays_each_exam_once(self):
        self.check_new_abu_student(17)

    def test_skill_cap_still_allows_training_the_open_specialisation(self):
        self.check_new_abu_student(18)

    def check_new_abu_student(self, level):
        for skill in range(progression.SKILLS):
            self.s.char.set_skill(skill, level)
        self.s.char.save(self.store)
        self.s.char.afro = 1_000_000
        self.s.char.save(self.store)
        purse = self.store.money(self.cid)
        self.assertFalse(self.s.quest_available(quests.get(381)))
        self.finish(self.take(367))
        self.assertEqual(self.store.money(self.cid), purse)
        self.assertTrue(self.s.quest_available(quests.get(381)))
        with patch.object(server, 'DAILY_MAX', 0):
            for book, assembly, afro, gold, teacher, key, _level in MANUALS:
                self.npc = teacher
                for _ in range(2):
                    for obj, num in quests.get(assembly).wants():
                        self.s.inv.give_pieces(obj, num)
                    before = self.store.money(self.cid)
                    self.finish(self.take(assembly))
                    self.assertEqual(self.store.money(self.cid), (before[0] - 25000, before[1]))
                self.assertEqual(self.s.inv.bag_pieces().get(book, 0), 2)
                spec = quests.SPEC_KEYS[key]
                skill = progression.SPEC_SKILL[spec]
                for kind, is_gold in ((afro, False), (gold, True)):
                    before = self.store.money(self.cid)
                    skill_xp = self.xp_total(self.s.char.skill[skill], progression.skill_xp_max)
                    spec_xp = self.xp_total(self.s.char.spec[spec], progression.spec_xp_max)
                    active = self.take(kind)
                    self.assertEqual(self.store.money(self.cid), before)
                    self.finish(active)
                    self.assertEqual(self.store.money(self.cid),
                                     (before[0] - (0 if is_gold else 25000),
                                      before[1] - (100 if is_gold else 0)))
                    # A exams train level 17; at the new cap only the open
                    # specialisation progresses. G exams train only specs.
                    self.assertEqual(self.xp_total(self.s.char.skill[skill], progression.skill_xp_max),
                                     skill_xp + (40000 if level < 18 and not is_gold else 0))
                    self.assertEqual(self.s.char.skill[skill][0], level)
                    self.assertEqual(self.xp_total(self.s.char.spec[spec], progression.spec_xp_max),
                                     spec_xp + (80000 if is_gold else 40000))
                self.assertEqual(self.s.inv.bag_pieces().get(book, 0), 0)
        self.assertEqual(self.store.money(self.cid), (purse[0] - 825000, purse[1] - 1100))
        before = self.snapshot()
        self.frames.clear()
        self.s.cmd_q_co(dict(q_id=active, mob=1, obj_idx=0))
        self.assertEqual(self.frames, [('cmdAck', dict(res=server.RES_NO_SUCH))])
        self.assertEqual(self.snapshot(), before)

    def test_same_exam_taken_in_halfa_requires_correct_abu_teacher(self):
        self.finish(self.take(367))
        self.s.inv.give_pieces(4312, 1)
        self.s.loc.id, self.npc = 52, 719
        active = self.take(381)
        self.s.loc.id, self.npc = 1295, 1425
        before = self.snapshot()
        self.frames.clear()
        self.s.cmd_q_co(dict(q_id=active, mob=1, obj_idx=0))
        self.assertEqual(self.frames, [('cmdAck', dict(res=server.RES_WRONG_NPC))])
        self.assertEqual(self.snapshot(), before)
        self.npc = 1426
        self.finish(active)
        self.assertEqual(self.s.inv.bag_pieces().get(4312, 0), 0)

    def test_all_75_forged_take_requests_refuse_without_any_writes(self):
        before = self.snapshot()
        for kind in sorted(quests.DISABLED_ACADEMY_LESSONS):
            with self.subTest(quest=kind):
                q = quests.get(kind)
                self.npc = q.give[0]
                offered = quests.given_by(self.npc)
                self.assertIn(kind, offered)  # Stable NPC and journal indices.
                self.assertFalse(self.s.quest_available(q))
                self.frames.clear()
                self.s.cmd_q_st(dict(mob=1, q_idx=offered.index(kind)))
                self.assertEqual(self.frames, [('cmdAck', dict(res=server.RES_NOT_AVAILABLE))])
                self.assertFalse(self.store.has_quest(self.cid, kind))
                self.assertEqual(self.snapshot(), before)

    def test_old_complete_lessons_cannot_charge_or_grant_xp_even_on_replay(self):
        for kind in sorted(quests.DISABLED_ACADEMY_LESSONS):
            with self.subTest(quest=kind):
                self.npc = quests.get(kind).take[0]
                active = self.store.take_quest(self.cid, kind, {'obj': 1}, True)
                before = self.snapshot()
                record = dict(self.store.quest(active))
                for _ in range(2):
                    self.frames.clear()
                    self.s.cmd_q_co(dict(q_id=active, mob=1, obj_idx=0))
                    self.assertEqual(self.frames, [('cmdAck', dict(res=server.RES_NOT_AVAILABLE))])
                    self.assertEqual(self.snapshot(), before)
                    self.assertEqual(dict(self.store.quest(active)), record)
                    self.assertEqual(self.s.char.level, 17)
                    q = quests.get(kind)
                    # The fixture has no completed lessons: a declared chain gate
                    # refuses first; a chain's first lesson reaches the disabled gate.
                    expected = ("Сначала завершите предыдущие задания этой цепочки. Задание и предметы сохранены."
                                if q.need_all or q.need_any else
                                "Учебные занятия на получение опыта отключены. Задание можно отменить в журнале.")
                    self.assertEqual(self.messages[-1], expected)
                self.store.drop_quest(active)

    def test_every_old_lesson_can_be_cancelled_without_charging_or_rewarding(self):
        for kind in sorted(quests.DISABLED_ACADEMY_LESSONS):
            with self.subTest(quest=kind):
                active = self.store.take_quest(self.cid, kind, {'obj': 1}, True)
                before = self.snapshot()
                self.frames.clear()
                self.s.cmd_q_ca(dict(q_id=active))
                self.assertIn(('cmdAck', dict(res=0)), self.frames)
                self.assertIsNone(self.store.quest(active))
                self.assertEqual(self.snapshot(), before)

    def test_entry_exit_and_knives_remain_available_and_rewards_unchanged(self):
        for kind in (965, 966, 967):
            self.assertFalse(quests.acquisition_blocked(quests.get(kind)))
        q = quests.get(967)
        self.assertEqual((q.rew_xp, q.rew_spec_xp, q.rew_afro, q.per_day),
                         ([], [(quests.SPEC_KEYS['unarmed'], 200000)], 25000, 1))
        self.npc = 1425
        self.assertTrue(self.s.quest_available(q))
        self.s.inv.give_pieces(4203, 50)
        active = self.store.take_quest(self.cid, 967, q.bag_progress(self.s.inv.bag_pieces()), True)
        before = self.s.char.afro
        skills = [list(skill) for skill in self.s.char.skill]
        self.frames.clear()
        self.s.cmd_q_co(dict(q_id=active, mob=1, obj_idx=0))
        self.assertIn(('cmdAck', dict(res=0)), self.frames)
        self.assertIsNone(self.store.quest(active))
        self.assertEqual(self.s.char.afro, before + 25000)
        self.assertEqual(self.s.char.skill, skills)
        self.assertEqual(self.s.char.spec[0], [3, 108750, 640000])


if __name__ == '__main__':
    run_cases(AcademySuspension)
