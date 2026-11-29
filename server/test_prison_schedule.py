"""Prison schedule, related windows and player-facing hours stay aligned."""
import os
import unittest
from datetime import datetime
from pathlib import Path

import bosses
import events
import map_labels
import quests
import prison_armbands as bands
from types import SimpleNamespace as NS


class PrisonSchedule(unittest.TestCase):
    def test_city_admission_bands_and_all_block_boundaries(self):
        for prison,lo,hi in (('prison_wh',8,12),('prison_dn',13,15),('prison_ah',16,None)):
            for kind in bands.ENTRY_QUESTS[prison]:
                q=quests.get(kind)
                self.assertEqual((q.level,q.max_level),(lo,hi))
                label = 'от %d-го уровня'%lo if hi is None else '%d-%d уровни'%(lo,hi)
                self.assertIn(label,q.texts[1])
            for loc in bands.PRISONS[prison]:
                for level in list(range(23)) + [30,100]:
                    self.assertEqual(bands.entry_error(loc,level) is None,
                                     level>=lo and (hi is None or level<=hi),
                                     (prison,loc,level))
                    self.assertIsNone(bands.entry_error(loc,level,loc))
                    self.assertIsNone(bands.entry_error(bands.YARDS[prison],level,loc))

    def test_saved_or_direct_entry_outside_band_returns_to_own_yard(self):
        for loc,yard,level in ((647,176,13),(620,159,12),(652,177,15)):
            messages=[]
            s=NS(loc=NS(id=loc),skill_level=lambda:level,say=messages.append)
            bands.enforce_entry(s)
            self.assertEqual(s.loc.id,yard)
            self.assertEqual(len(messages),1)
            self.assertIsNone(s._global_entry)

    def test_daily_windows_and_boss_starts(self):
        schedule = events.table()
        for town in ('wh', 'dn', 'ah'):
            for minute in range(1440):
                t = datetime(2026, 10, 27, minute // 60, minute % 60,
                             tzinfo=bosses.ZONE).timestamp()
                for suffix, lo, hi in (('', 0, 30), ('_gates', -15, 40),
                                       ('_medics', 30, 40), ('_finish', 0, 40)):
                    expected = any(h * 60 + lo <= minute < h * 60 + hi
                                   for h in (13, 17, 21))
                    self.assertEqual(schedule.window('prison_' + town + suffix)
                                     .is_open(t), expected, (town, minute, suffix))
        for h in (13, 17, 21):
            self.assertNotIn(h * 60, bosses.parse_hours(bosses.DEFAULT_HOURS))

    def test_served_quest_texts(self):
        texts = [q.texts[1] for q in quests.QUESTS.values()]
        self.assertGreaterEqual(sum('отправиться в тюрьму' in t and '13:00' in t
                                    for t in texts), 6)
        self.assertFalse(any('12:00, 16:00' in t for t in texts))

    def test_entry_descriptions_match_settlement_and_death_rules(self):
        for kind in (161,162,634,635,882,883):
            text=quests.get(kind).texts[1]
            self.assertIn("после 30 минут боя",text)
            self.assertIn("на 10 минут",text)
            self.assertIn("не больше 30%",text)
            self.assertNotIn("за 5 минут",text)
            self.assertNotIn("за 5 минут",quests.get(kind).texts[2])
            self.assertEqual(quests.served(quests.get(kind),1,text),text)

    def test_map_labels(self):
        resource = os.environ.get('LAVA_RES')
        if not resource:
            self.skipTest('LAVA_RES is required for the client map file')
        raw = (Path(resource) / 'database' / 'locations.xml').read_bytes()
        result, _changed = map_labels.apply(raw)
        import html
        labels = []
        for row in map_labels.ROW.finditer(result):
            attrs = {k.decode(): html.unescape(v.decode('utf-8'))
                     for k, v in map_labels.ATTR.findall(row.group(0))}
            if 'Усиление режима' in attrs.get('text', ''):
                labels.append(attrs['text'])
        self.assertEqual(len(labels), 3)
        for text in labels:
            for time in ('13:00', '17:00', '21:00'):
                self.assertIn(time, text)
            for time in ('12:00', '16:00', '23:00'):
                self.assertNotIn(time, text)


if __name__ == '__main__':
    unittest.main()
