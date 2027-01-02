import unittest
from unittest.mock import patch
import effects
import test_online_effects as online
import items
import new_year as ny


def collect_drop(fighter, eligible=True, seasonal=False):
    from types import SimpleNamespace
    import combat
    import inventory
    import ny27_quests as story
    s = fighter.sess
    combat.Fighter.count_kill(fighter, 291, mandarin=eligible)
    if not eligible:
        return
    found = []
    rc = SimpleNamespace(store=fighter.store, place=(41, None, None),
                         add_to_bag=lambda cell, rows, until: found.extend(until))
    before = s.inv.bag_pieces()
    story.drop_collection(rc, s, 0, seasonal=seasonal)
    assert before == s.inv.bag_pieces()
    if found:
        fighter.store.pick_up(found, s.char_id, inventory.BAG)
        s.count_bag()


class YagaLocation(unittest.TestCase):
    def test_hut_background_served_from_unpacked_archive(self):
        import bootstrap_http
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            library = Path(root) / 'locations' / 'libs'
            library.mkdir(parents=True)
            (library / 'NY_yaga.swf').write_bytes(b'archive')
            handler = Mock()
            with patch.object(bootstrap_http, 'RES_ROOT', root):
                bootstrap_http.Handler._resource(handler, '/res/locations/libs/background/NY_yaga.swf')
            self.assertEqual(handler._send.call_args.args[0], b'archive')

    def test_arrivals_can_reach_hut(self):
        import mobs
        import world
        loc = world.location(1450)
        self.assertEqual((loc.width, loc.height, loc.pvp), (64, 128, 0))
        self.assertTrue(loc.entries)
        self.assertIn(43 * loc.width + 32, loc.obstacles)
        doorstep = 46 * loc.width + 32
        for start in loc.entries:
            self.assertNotIn(start, loc.obstacles)
            self.assertTrue(mobs.find_path(loc, start, lambda c: c == doorstep,
                                           {}, limit=loc.width * loc.height))


class Storybooks(unittest.TestCase):
    def test_winter_directions_and_ticket_titles(self):
        import quests
        import ny27_quests as story
        gifts = quests.get(story.DAILY_TURN)
        self.assertEqual((gifts.give, gifts.take), ([story.FROST], [story.FROST]))
        self.assertIn(f'у Деда Мороза задание «{gifts.texts[0]}»', quests.get(19523).texts[3])
        self.assertEqual(story.BUNKER_BONUSES[19561], 5)
        self.assertEqual(quests.get(19561).texts[0], 'Пятая победа')
        self.assertNotEqual(quests.get(story.TICKET_EXCHANGE).texts[0], quests.get(19561).texts[0])

    def test_season_book_rewards(self):
        import ny27_quests as story
        for level, amount in ((1, 1), (8, 1), (9, 2), (11, 2), (12, 3), (14, 3),
                              (15, 4), (16, 4), (17, 5), (20, 5)):
            self.assertEqual(story.book_gold(level), amount * 100)
        for tid in ny.BOOK_ITEMS:
            si = items.params_of(tid)
            self.assertEqual((si['quest'], si['exchang'], si['weight'], si['action_map']), (1, 0, 0, 0))
            self.assertTrue(items.npc_buyback_forbidden(tid))

    def test_collection_labels(self):
        import names
        for tid, suffix in ((40397, ''), (40398, ' (G)')):
            cmd, info = items.static_info(tid)
            self.assertEqual(cmd, 'ss_si_coldarm')
            self.assertEqual(names.text(info['name']), 'Книга сказок' + suffix + '$Коллекционное')
            self.assertIn('Старые добрые зимние сказки.', names.text(info['desc']))
            self.assertIn('Новогодняя коллекция.', names.text(info['desc']))


class Costumes(unittest.TestCase):
    def test_archived_souvenir_and_costume_descriptions(self):
        import json
        from pathlib import Path
        import names

        archive = json.loads((Path(__file__).resolve().parents[1] / 'data' / 'wiki_items.json').read_text('utf8'))
        titles = {**items.SOUVENIR_HATS, **items.costume_names(), ny.BANANA: 'Банан'}
        titles[3137] = 'Сапоги крокодила'
        for tid, title in titles.items():
            with self.subTest(tid=tid):
                original = items.clean_text(archive[title.replace('-я часть', 'я часть')]['description'])
                actual = names.text(items.params_of(tid)['desc'])
                self.assertTrue(original and actual.startswith(original), actual)

    def test_six_afro_sets_have_five_distinct_slots(self):
        import inventory
        import names
        expected = set(range(3085, 3091)) | set(range(3124, 3148))
        self.assertEqual(len(items.COSTUME_SETS), 6)
        self.assertEqual(set(items.COSTUME_SLOTS), expected)
        for animal, parts in items.COSTUME_SETS.items():
            self.assertEqual(names.text(items.STRING_ID_OFFSET + parts[0]), 'Маска ' + animal)
            self.assertEqual(len(parts), 5)
            for tid, slot in zip(parts, (0, 1, 5, 2, 4)):
                self.assertIn('пять частей костюма ' + animal, names.text(items.DESC_ID_OFFSET + tid))
                p = items.params_of(tid)
                self.assertEqual((p['max_break_abs'], p['g_cost'], p['premium']), (600, 0, 0))
                self.assertEqual(p['armor_class'], 1)
                self.assertEqual(p['cost'], 1500 if slot == 0 else 500)
                row = dict(type_id=tid, root=items.root_of(tid))
                self.assertEqual([s for s in inventory.WEAR_SLOTS if inventory.fits(row, s)],
                                 [inventory.HEAD + slot])


class Calendar(unittest.TestCase):
    def test_season_quest_items(self):
        import ny27_quests
        import quests
        table = {key: quests.get(key) for key in ny27_quests.TYPES}
        self.assertFalse(quests.item_problems(table))
        parcels = {tid for quest in table.values() for tid, count in quest.start_obj if count > 0}
        self.assertEqual(parcels, set(ny.PARCELS) - {ny.DAILY_GIFT, ny.BANANA, ny.MANDARIN, ny.STOLEN_GIFT, ny.SNOWFLAKE, ny.YAGA_KEY, ny.FESTIVE_BUNDLE, *ny.BOOK_ITEMS})
        for tid in (*ny.PARCELS, ny.CERTIFICATE):
            self.assertNotIn('/нг', ny.CERT_DESC if tid == ny.CERTIFICATE else ny.PARCELS[tid][2])

    def test_calendar(self):
        for channel, end in [('sales', ny.SALES_END), ('quests', ny.CLOSE),
                             ('exchange', ny.EXCHANGE_END), ('patrol', ny.LAST_ENTRY)]:
            key = 'LAVA_NY27_' + channel.upper()
            with patch.dict(ny.os.environ, {key: '1'}):
                for now in (ny.OPEN - 1, end):
                    self.assertFalse(ny.enabled(channel, now))
                for now in (ny.OPEN, end - 1):
                    self.assertTrue(ny.enabled(channel, now))
            with patch.dict(ny.os.environ, {key: '0'}):
                self.assertFalse(ny.enabled(channel, ny.OPEN))
        self.assertEqual(ny.EXPIRY, 1803848400)

    def test_default_calendar_after_late_deployment(self):
        with patch.dict(ny.os.environ, {}, clear=True):
            for channel in ('sales', 'quests', 'exchange'):
                self.assertFalse(ny.enabled(channel, ny.OPEN - 1))
                self.assertTrue(ny.enabled(channel, ny.OPEN))
                for second in (0, 43200, 86399):
                    self.assertTrue(ny.enabled(channel, ny.midnight(2026, 12, 23) + second))
            self.assertFalse(ny.enabled('patrol', ny.OPEN))
            self.assertTrue(ny.enabled('sales', ny.midnight(2027, 1, 26) - 1))
            self.assertFalse(ny.enabled('sales', ny.midnight(2027, 1, 26)))
            self.assertTrue(ny.enabled('quests', ny.midnight(2027, 2, 28)))
            self.assertEqual(ny.LAST_ENTRY, ny.midnight(2027, 2, 28) + 23*3600 + 45*60)
            self.assertFalse(ny.enabled('quests', ny.midnight(2027, 3, 1)))
            self.assertFalse(ny.enabled('quests', ny.midnight(2027, 12, 23)))

    def test_archive_toy_names_and_effects(self):
        names, descriptions = items.wiki_names(), items.wiki_descs()
        for source, title, stat, flavour in (
                (60112, 'Игрушка зайца', 'dex', 'ловкости'),
                (60126, 'Игрушка зайца', 'dex', 'ловкости'),
                (60131, 'Игрушка-ракета', 'per', 'взрывоопасную игрушку')):
            self.assertEqual(names[source], title)
            self.assertIn(flavour, descriptions[source])
            self.assertEqual(items.params_of(source)['bonus_act_time'], 3600)
            self.assertEqual(effects.definition(source)['bonuses']['attribs'][ny.ATTRIBUTES.index(stat)], 10)
        self.assertNotIn('орех', descriptions[ny.FROZEN_TIME])
        self.assertIn('орех', descriptions[60118])

    def test_release_windows_without_overrides(self):
        import ny27_quests as story
        import ny27_runtime as runtime
        with patch.dict(ny.os.environ):
            for flag in ('QUESTS', 'COSTUMES', 'YAGA', 'PATROL'):
                ny.os.environ.pop('LAVA_NY27_' + flag, None)
            for now, expected in ((ny.OPEN - 1, None), (ny.OPEN, ny.OPEN),
                                  (ny.CLOSE - 1, ny.OPEN), (ny.CLOSE, None)):
                with patch.object(ny.time, 'time', return_value=now):
                    self.assertEqual(story.YagaWindow.slot(None), expected)
                    self.assertEqual(story.MasqueradeWindow.slot(None), expected)
                    self.assertFalse(ny.enabled('patrol'))
            self.assertFalse(runtime.GROUP_ENCOUNTERS)
            with patch.object(ny.time, 'time', return_value=ny.OPEN):
                ny.os.environ['LAVA_NY27_QUESTS'] = '0'
                self.assertIsNone(story.YagaWindow.slot(None))
                self.assertIsNone(story.MasqueradeWindow.slot(None))

    def test_distinct_catalogue(self):
        self.assertEqual(len(ny.DOSES), 31)
        self.assertEqual(sum(bool(d.afro) for d in ny.DOSES.values()), 13)
        self.assertEqual(sum(bool(d.gold) for d in ny.DOSES.values()), 0)
        self.assertEqual({d.stat: d.quota for d in ny.DOSES.values() if d.afro and d.stat in ('hp', 'sp')}, {'hp': 25, 'sp': 25})
        for i, d in ny.DOSES.items():
            self.assertEqual(items.catalogue()[i], (items.HEAL, 'NY27_' + str(i)))
            self.assertNotIn(i, items.wiki())
            self.assertTrue(d.description().strip())
            self.assertNotRegex(d.description(), r'\d|онлайн|выхода из игры')


class Doses(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = online.OnlineEffects.asyncSetUp
    asyncTearDown = online.OnlineEffects.asyncTearDown
    activate = online.OnlineEffects.activate

    def manager(self):
        manager = online.OnlineEffects.manager(self)
        self.now = ny.midnight(2026, 12, 23)
        return manager

    async def test_no_early_or_wasted_activation(self):
        manager = self.manager()
        self.now = ny.OPEN - 1
        row = self.s.inv.create(60119)
        actor = self.s.combat
        effects.activate(actor, row['uniq'], actor, 0)
        self.assertFalse(manager.active)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.now = ny.EXPIRY - 30
        effects.activate(actor, row['uniq'], actor, 0)
        self.now += 3
        with self.assertRaises(ValueError):
            manager.check(60119)
        from protocol import decode
        manager.dynamic(effects.FIRST + 60119)
        _, timer = decode(self.s.writer.frames[-1][:-1])
        self.assertEqual(ny.DOSES[60119].minutes * 60000 - timer['time'], 27000)

    async def test_war_dose_is_charged_once_and_family_cooldown_still_applies(self):
        import inventory
        manager = self.manager()
        fighter = self.s.combat
        fighter.rc.room.ws = True
        fighter.ap = fighter.ap_max
        before = fighter.ap
        tid = 60113
        cost = items.params_of(tid)['heal_cost']
        self.assertGreater(cost, 0)
        first, second = (self.s.inv.create(tid) for _ in range(2))
        family = effects.definition(tid)['family']
        for row in (first, first, second):
            self.s.cmd_ss_use(dict(type=inventory.USE_IDLE, obj=inventory.oid_of(row)))
            self.assertIsNone(self.store.item(first['uniq']))
            self.assertIsNotNone(self.store.item(second['uniq']))
            self.assertEqual(fighter.ap, before - cost)
            self.assertEqual(manager.active[family].source, tid)

    async def test_seasonal_doses_usable_at_every_level(self):
        self.manager()
        fighter = self.s.combat
        for level in range(1, 21):
            for skill in self.s.char.skill:
                skill[0] = level
            self.assertEqual(fighter.character().level, level)
            for tid in (*ny.DOSES, ny.BARMALEY_VACCINE):
                fighter.rc.room.ws = tid == ny.BARMALEY_VACCINE
                self.assertIsNone(effects.use_error(fighter, fighter, tid), (level, tid))

    async def test_effect_icon_duration_and_server_timer_for_every_consumable(self):
        from protocol import decode
        manager = self.manager()
        expected = {'max_health':5, 'max_stamina':9, 'action_points':1,
                    'critical_probability':3, 'critical_evade':12,
                    'experience_up':4, 'experience_down':10, 'mob_drop':2,
                    'ice_cream':18, 'barmaley_vaccine':17}
        for source, value in effects.live_definitions().items():
            with self.subTest(source=source):
                tid = effects.FIRST + source
                self.assertTrue(manager.static(tid))
                info = decode(self.s.writer.frames[-1][:-1])[1]
                stats = [icon for icon, n in zip((13,15,23,21,22), value['bonuses']['attribs']) if n]
                icon = expected.get(value['family'], stats[0] if len(stats) == 1 else 14)
                self.assertEqual(info['res_icon'], icon)
                self.assertGreater(info['work_time'], 0)
                manager.active = {value['family']: effects.Active(
                    source, self.now, self.now + value['duration'])}
                self.now += 1
                self.assertTrue(manager.dynamic(tid))
                frame = decode(self.s.writer.frames[-1][:-1])[1]
                self.assertEqual(info['work_time'] - frame['time'], (value['duration'] - 1) * 1000)
        manager.active.clear()

    async def test_all_seasonal_clocks(self):
        from protocol import decode
        manager = self.manager()
        icons = {}
        for skill in self.s.char.skill:
            skill[0] = 1
        self.assertEqual(self.s.combat.character().level, 1)
        for source, dose in ny.DOSES.items():
            self.assertEqual(items.params_of(source)['buff_level'], 0)
            self.assertIsNone(effects.use_error(self.s.combat, self.s.combat, source))
            with self.subTest(source=source):
                online_only = source in (60119, ny.ICICLE, ny.FROZEN_TIME)
                self.assertEqual(dose.online_only, online_only)
                self.activate(source)
                tid = effects.FIRST + source
                frames = [decode(frame[:-1]) for frame in self.s.writer.frames]
                self.assertIn(tid, [p['effects'] for name, p in frames if name == 'e_list'][-1])
                self.s.writer.frames.clear()
                manager.static(tid)
                _, info = decode(self.s.writer.frames[-1][:-1])
                self.assertEqual(info['type'], tid)
                self.assertEqual(info['name'], items.STRING_ID_OFFSET + source)
                self.assertEqual(items.wiki_names()[source], dose.title)
                self.assertEqual(info['work_time'], dose.minutes * 60000)
                self.assertEqual(info['res_icon'], icons.setdefault(dose.stat, info['res_icon']))
                self.assertEqual(info['mob_exp'] < 1, dose.stat == 'anti_xp')
                self.now += 20
                manager.close()
                self.now += 300
                manager.load()
                family = effects.definition(source)['family']
                remaining = dose.minutes * 60 - (20 if online_only else 320)
                if remaining <= 0:
                    self.assertNotIn(family, manager.active)
                    self.assertFalse(self.store.effects_for(self.s.char_id))
                    continue
                active = manager.active[family]
                self.assertEqual(active.deadline - self.now, remaining)
                manager.dynamic(tid)
                _, timer = decode(self.s.writer.frames[-1][:-1])
                self.assertEqual(info['work_time'] - timer['time'], remaining * 1000)
                self.now = active.deadline
                manager.refresh(notify=False)
        self.assertEqual(len(set(icons.values())), len(icons))
        self.assertEqual(icons['od'], 1)

    async def test_loot_bag_online_time_and_scanner_exclusion(self):
        manager = self.manager()
        active = self.activate(60119)
        self.assertEqual(active.deadline - self.now, 2400)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 4)
        for scanner in effects.SCANNERS:
            with self.assertRaises(ValueError):
                manager.check(scanner)
        self.now += 60
        manager.close()
        self.now += 86400
        manager.load()
        self.assertEqual(manager.active['mob_drop'].deadline - self.now, 2340)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 4)
        self.now += 2340
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 1)

    async def test_boundary_and_offline(self):
        manager = self.manager()
        self.now = ny.EXPIRY - 1
        self.activate(60119)
        self.activate(60100)
        self.now += 1
        manager.close()
        self.now += 900
        manager.load()
        self.assertFalse(manager.active)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 1)
        self.assertFalse(list(self.store.effects_for(self.s.char_id)))
        self.activate(4183)

    async def test_no_extension_across_disconnect_or_ordinary_buff_expiry(self):
        manager = self.manager()
        self.now = ny.EXPIRY - 30
        self.assertEqual(self.activate(60119).deadline, ny.EXPIRY)
        ordinary = self.activate(4183)
        self.assertGreater(ordinary.deadline, ny.EXPIRY)
        manager.pause()
        self.now += 20
        manager.resume()
        self.assertEqual(manager.active['mob_drop'].deadline, ny.EXPIRY)
        self.now = ny.EXPIRY
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 1)
        manager.refresh(notify=False)
        self.assertEqual([a.source for a in manager.active.values()], [4183])

    async def test_expired_doses_are_not_spent(self):
        manager = self.manager()
        self.now = ny.EXPIRY
        for source in ny.DOSES:
            row = self.s.inv.create(source)
            actor = self.s.combat
            before = actor.ap
            effects.activate(actor, row['uniq'], actor, 0)
            self.assertEqual(self.store.item(row['uniq'])['use_count'], 1)
            self.assertEqual(actor.ap, before)
            self.assertFalse(manager.active)

    async def test_wait_for_lock_crosses_midnight(self):
        manager = self.manager()
        self.now = ny.EXPIRY - 1
        row = self.s.inv.create(60118)
        def lock(cid):
            self.now += 1
            return True
        with patch.object(self.store, 'lock_quest_character', lock):
            effects.activate(self.s.combat, row['uniq'], self.s.combat, 0)
        self.assertTrue(self.store.item(row['uniq']))
        self.assertFalse(manager.active)

    def test_banana_injectors_are_standard_tradeable_single_doses(self):
        import barter
        import gold_trade
        import mail
        import ny27_quests as story
        self.assertEqual(story.BANANA_REWARD, ((6075, 4), (ny.ICE_CREAM, 5)))
        self.assertEqual(items.params_of(6075)['use_count'], 1)
        self.assertTrue(items.battle_medicine(6075))
        self.assertNotIn(6075, ny.PERSONAL)
        self.assertTrue(barter.tradable(6075))
        self.assertTrue(gold_trade.auctionable(6075))
        self.assertTrue(mail.postable(6075))

    async def test_treat_preserves_stronger_health_buff(self):
        manager = self.manager()
        self.activate(4935)
        self.now += 3
        row = self.s.inv.create(60105)
        for t in (100, 100.1, 103):
            with patch.object(effects.time, 'monotonic', return_value=t):
                effects.activate(self.s.combat, row['uniq'], self.s.combat, 0)
            self.assertEqual(manager.active['max_health'].source, 4935)
            self.assertIsNotNone(self.store.item(row['uniq']))

    async def test_ball_replaces_gold_alpha_without_stacking(self):
        manager = self.manager()
        self.activate(4183)
        self.assertEqual(self.s.char.bonus_cp, 30)
        self.now += 3
        actor = self.s.combat
        row = self.s.inv.create(60124)
        with patch.object(effects.time, 'monotonic', return_value=10) as clock:
            effects.activate(actor, row['uniq'], actor, 0)
            self.assertIsNotNone(self.store.item(row['uniq']))
            clock.return_value += 0.1
            effects.activate(actor, row['uniq'], actor, 0)
            self.assertIsNotNone(self.store.item(row['uniq']))
            clock.return_value += 3
            effects.activate(actor, row['uniq'], actor, 0)
        self.assertEqual(self.s.char.bonus_cp, 50)
        self.assertEqual(len(manager.active), 1)
        manager.check(4183)
        self.now += 300
        manager.refresh(notify=False)
        self.assertEqual(self.s.char.bonus_cp, 0)

    async def test_wreath_and_ball_have_independent_families(self):
        manager = self.manager()
        self.activate(60124)
        self.activate(60125)
        self.assertEqual((self.s.char.bonus_cp, self.s.char.bonus_ce), (50, 50))
        manager.check(4185)
        self.now += 300
        manager.refresh(notify=False)
        self.assertEqual((self.s.char.bonus_cp, self.s.char.bonus_ce), (0, 0))

    async def test_ordinary_crit_replaces_festive_only_after_confirmation(self):
        manager = self.manager()
        actor = self.s.combat
        for seasonal, ordinary, field in ((60124, 4183, 'cp'), (60125, 4185, 'ce')):
            self.activate(seasonal)
            self.now += 3
            row = self.s.inv.create(ordinary)
            with patch.object(effects.time, 'monotonic', return_value=100) as clock:
                effects.activate(actor, row['uniq'], actor, 0)
                self.assertEqual(manager.bonus[field], 50)
                self.assertIsNotNone(self.store.item(row['uniq']))
                clock.return_value += 3
                effects.activate(actor, row['uniq'], actor, 0)
            self.assertEqual(manager.bonus[field], effects.definition(ordinary)['bonuses'][field])
            self.assertEqual(manager.active[effects.definition(ordinary)['family']].source, ordinary)
        self.assertEqual(len(manager.active), 2)

    async def test_experience_directions_are_exclusive(self):
        manager = self.manager()
        directions = [[tid for tid, effect in effects.live_definitions().items()
                       if effect['family'] == family] for family in effects.XP_FAMILIES]
        for positive, negative in (directions, directions[::-1]):
            for first in positive:
                self.activate(first)
                for other in negative:
                    with self.assertRaises(ValueError, msg=(first, other)):
                        manager.check(other)
                self.now += 86400
                manager.refresh(notify=False)

    async def test_conflicting_saved_effects_keep_latest(self):
        manager = self.manager()
        for source, age in ((3114, 20), (3207, 10)):
            self.store.put_effect(self.s.char_id, effects.definition(source)['family'], source,
                                  self.now - age, self.now + 300, checkpoint_at=self.now)
        manager.load()
        self.assertEqual(set(manager.active), {'experience_down'})
        self.assertEqual([r['source'] for r in self.store.effects_for(self.s.char_id)], [3207])

    async def test_festive_crit_ratings(self):
        import combat
        import progression
        from protocol import decode
        manager = self.manager()
        ch = self.s.char

        def ratings():
            return (*progression.crit_chance(ch, items.PISTOL),
                    combat.melee_crit(ch, combat.SPEC_FIST), combat.melee_crit_evade(ch))

        before = ratings()
        for source, field in ((60116, 'critical_probability'), (60117, 'critical_evade')):
            self.activate(source)
            self.assertEqual(ny.DOSES[source].value, 40)
            manager.static(effects.FIRST + source)
            self.assertEqual(decode(self.s.writer.frames[-1][:-1])[1][field], 40)
            manager.check(ny.DOSES[source].base)
        self.assertEqual(ratings(), tuple(n + 40 for n in before))
        self.now += 3600
        manager.refresh(notify=False)
        self.assertEqual(ratings(), before)

    async def test_frozen_time_online_only(self):
        manager = self.manager()
        active = self.activate(ny.FROZEN_TIME)
        self.assertEqual(active.deadline - self.now, 1800)
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1.5)
        self.assertEqual(effects.multiplier(self.s, 'pl_exp'), 1.5)
        for tid in effects.EXPERIENCE_UP:
            self.assertEqual(effects.definition(tid)['family'], effects.definition(ny.FROZEN_TIME)['family'])
        self.now += 60
        manager.close()
        self.now += 86400
        manager.load()
        self.assertEqual(manager.active['experience_up'].deadline - self.now, 1740)
        self.now += 1740
        manager.refresh(notify=False)
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1)

    async def test_bread_cannot_overlap_festive_strength_or_dexterity(self):
        manager = self.manager()
        self.activate(3914)
        for tid in (60112, 60113):
            with self.assertRaises(ValueError):
                manager.check(tid)
        self.activate(60114)
        self.now += 86400
        manager.refresh(notify=False)
        self.activate(60113)
        with self.assertRaises(ValueError):
            manager.check(3914)

    async def test_all_five_attributes(self):
        manager = self.manager()
        for index, tid in enumerate((60113, 60112, 60132, 60131, 60114)):
            fields = items.static_info(tid)[1]
            self.assertEqual(fields['bonus_attribs_m'], 1 << index)
            self.assertEqual(fields['bonus_attribs'], [10])
            self.activate(tid)
        self.assertEqual(list(manager.bonus['attribs']), [10] * 5)

    async def test_chocolate_replaces_intelligence(self):
        manager = self.manager()
        self.activate(3470)
        self.now += 3
        self.activate(60114)
        self.assertEqual(manager.bonus['attribs'][4], 10)
        for tid in (3468, 3469, 3470, 60128):
            with self.assertRaises(ValueError):
                manager.check(tid)

    async def test_hare_replaces_dexterity(self):
        manager = self.manager()
        self.activate(3473)
        self.now += 3
        active = self.activate(60112)
        self.assertEqual(active.deadline - self.now, 3600)
        self.assertEqual(manager.bonus['attribs'][1], 10)
        for tid in (3471, 3472, 3473, 60126):
            with self.assertRaises(ValueError):
                manager.check(tid)

    async def test_olivier_replaces_strength(self):
        manager = self.manager()
        self.activate(3476)
        self.assertEqual(manager.bonus['attribs'][0], 5)
        self.now += 3
        active = self.activate(60113)
        self.assertEqual(active.deadline - self.now, 3600)
        self.assertEqual(manager.bonus['attribs'][0], 10)
        for tid in (3474, 3475, 3476, 60127):
            with self.assertRaises(ValueError):
                manager.check(tid)
        self.now += 3600
        manager.refresh(notify=False)
        self.assertEqual(manager.bonus['attribs'][0], 0)

    async def test_consumed_nut_keeps_xp_and_remaining_time(self):
        import accounts
        manager = self.manager()
        cid = self.s.char_id
        for source in (60118, 60120):
            self.store.put_effect(cid, 'experience_up', source, self.now - 2100, self.now + 300, checkpoint_at=self.now)
            accounts.preserve_nut_experience(self.store.db)
            self.now += 600
            manager.load()
            self.assertEqual(manager.active['experience_up'].source, ny.FROZEN_TIME)
            self.assertEqual(manager.active['experience_up'].deadline - self.now, 300)
            self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1.5)
            self.assertEqual(manager.bonus['od'], 0)

    async def test_nut_and_frozen_time_stack(self):
        manager = self.manager()
        self.activate(60118)
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1)
        self.now += 3
        self.activate(ny.FROZEN_TIME)
        self.assertEqual(manager.bonus['od'], 30)
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1.5)
        self.assertNotEqual(effects.definition(60118)['res_icon'], effects.definition(ny.FROZEN_TIME)['res_icon'])
        self.now += 1800
        manager.refresh(notify=False)
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1)
        self.assertEqual(manager.bonus['od'], 30)

    async def test_nut_replaces_ordinary_od(self):
        manager = self.manager()
        self.activate(3897)
        self.assertEqual(manager.bonus['od'], 20)
        self.now += 3
        row = self.s.inv.create(60118)
        actor = self.s.combat
        with patch.object(effects.time, 'monotonic', return_value=10) as clock:
            effects.activate(actor, row['uniq'], actor, 0)
            self.assertEqual(manager.bonus['od'], 20)
            self.assertIsNotNone(self.store.item(row['uniq']))
            clock.return_value = 13
            effects.activate(actor, row['uniq'], actor, 0)
        active = manager.active['action_points']
        self.assertEqual(active.source, 60118)
        self.assertEqual(active.deadline - self.now, 3600)
        self.assertEqual(manager.bonus['od'], 30)
        with self.assertRaises(ValueError):
            manager.check(3897)
        self.now += 3600
        manager.refresh(notify=False)
        self.assertEqual(manager.bonus['od'], 0)

    async def test_ice_stacks_with_treats_and_preserves_deadlines(self):
        manager = self.manager()
        hp = self.activate(60100)
        sp = self.activate(60106)
        deadlines = (hp.deadline, sp.deadline)
        ice = self.activate(ny.ICE_CREAM)
        self.assertEqual(ice.deadline, self.now + 300)
        self.assertEqual((manager.bonus['hp'], manager.bonus['sp']), (128, 257))
        self.now += 120
        refreshed = self.activate(ny.ICE_CREAM)
        self.assertEqual(refreshed.deadline, self.now + 300)
        self.assertEqual(refreshed.started, self.now)
        self.assertEqual((manager.bonus['hp'], manager.bonus['sp']), (128, 257))
        manager.close()
        self.now += 181
        manager.load()
        self.assertEqual(manager.active['ice_cream'].deadline - self.now, 119)
        self.assertEqual((manager.bonus['hp'], manager.bonus['sp']), (128, 257))
        self.now += 119
        manager.refresh(notify=False)
        self.assertEqual((manager.bonus['hp'], manager.bonus['sp']), (93, 187))
        self.assertEqual(sorted(x.deadline for x in manager.active.values()), sorted(deadlines))

    async def test_ice_season_expiry_and_ordinary_buffs(self):
        manager = self.manager()
        actor = self.s.combat
        first = self.s.inv.create(ny.ICE_CREAM)
        self.now += 86401
        effects.activate(actor, first['uniq'], actor, 0)
        self.assertEqual(manager.active['ice_cream'].deadline, self.now + 300)
        self.activate(4919)
        self.activate(4939)
        self.assertEqual(manager.bonus['hp'], 35 + effects.definition(4919)['bonuses']['hp'])
        self.assertEqual(manager.bonus['sp'], 70 + effects.definition(4939)['bonuses']['sp'])

        second = self.s.inv.create(ny.ICE_CREAM)
        self.now = ny.EXPIRY
        effects.activate(actor, second['uniq'], actor, 0)
        self.assertIsNotNone(self.store.item(second['uniq']))

    async def test_treat_values_all_ranks(self):
        for tid in range(60100, 60112):
            stat, field, value = ('hp', 'bonus_hp', 93) if tid < 60106 else ('sp', 'bonus_st', 187)
            self.assertEqual(effects.definition(tid)['bonuses'][stat], value)
            self.assertEqual(items.params_of(tid)[field], value)

    async def test_icicle(self):
        manager = self.manager()
        self.activate(60119)
        self.now += 3
        active = self.activate(ny.ICICLE)
        self.assertEqual(active.deadline - self.now, 3600)
        for key in ('mob_exp', 'pl_exp'):
            self.assertEqual(effects.multiplier(self.s, key, bonus=0.5), 0)
        self.assertEqual(effects.skill_xp_factor(self.s), 0)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 4)
        for tid in effects.EXPERIENCE_UP + effects.EXPERIENCE_DOWN + (ny.FROZEN_TIME,):
            with self.assertRaises(ValueError):
                manager.check(tid)
        self.now += 3600
        self.assertEqual(effects.skill_xp_factor(self.s), 1)
        self.activate(ny.FROZEN_TIME)
        self.now += 3
        row = self.s.inv.create(ny.ICICLE)
        effects.activate(self.s.combat, row['uniq'], self.s.combat, 0)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1.5)

    async def test_overlap(self):
        manager = self.manager()
        self.activate(3561)
        self.now += 10
        with self.assertRaises(ValueError):
            manager.check(ny.FROZEN_TIME)
        for i, d in ny.DOSES.items():
            family = {ny.ICE_CREAM: 'ice_cream', 60131: 'perception', 60132: 'constitution'}.get(i, effects.definition(d.base)['family'])
            self.assertEqual(effects.definition(i)['family'], family)
            self.assertEqual(items.params_of(i)['g_cost'], d.gold)
            self.assertEqual(items.params_of(i)['effects'], [effects.FIRST + i])
            self.assertFalse(items.heapable(i))
            self.assertFalse(items.no_combat(i))


class Loot(unittest.TestCase):
    def test_bag_only_multiplies_common_quantities(self):
        import mobs
        import random
        rolls = [(41, 3), (333, 2), (2258, 1), (next(iter(items.GOLD_INGOTS)), 1)]
        with patch.object(mobs, 'roll_table', return_value=rolls) as roll, \
                patch.object(mobs, 'carried', return_value=[]):
            drops = dict(mobs.loot_for(mobs.stats(291), random.Random(1),
                                       multiplier=5.2, scanner_multiplier=4, gold_multiplier=1.3))
            self.assertEqual(roll.call_args.args[2], 5.2)
            self.assertEqual(roll.call_args.kwargs['scanner_multiplier'], 4)
            for tid, count in rolls:
                self.assertEqual(drops[tid], count * (4 if tid in (41, 333) else 1))


class ShopFixture(unittest.TestCase):
    def setUp(self):
        import test_mortimer_sales
        import inventory
        test_mortimer_sales.MortimerSales.setUp(self)
        self.store.set_money(self.cid, 100000, 10000)
        self.inv.trade = inventory.TradeSession(1, 1013, 41)
        self.now = ny.OPEN
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_SALES': '1'}))
        self.enterContext(patch.object(ny.time, 'time', lambda: self.now))
        self.enterContext(patch.object(self.inv, 'current_trade_rates', return_value=dict(pmod=1)))

    def buy(self, tid, n=1):
        import inventory
        if tid == ny.CERTIFICATE and self.inv.trade.trader_type != ny.TREE:
            self.inv.trade = inventory.TradeSession(1, ny.TREE, 41)
            self.enterContext(patch.dict(ny.os.environ, LAVA_NY27_QUESTS='1'))
            self.enterContext(patch.object(self.inv, 'trade_present', return_value=True))
            self.enterContext(patch.object(self.s, 'send_npc_info'))
        trade = self.inv.trade
        index = items.stock_for(trade.trader_type, trade.loc_id).index(tid)
        self.frames.clear()
        code = inventory.UPD_BUY if tid in ny.DOSES and ny.DOSES[tid].afro else inventory.UPD_BUY_GOLD
        self.inv.buy(dict(obj=format(index, 'x'), param=n), code)
        acks = [p['res'] for cmd, p in self.frames if cmd == 'cmdAck']
        self.assertEqual(len(acks), 1)
        return acks[0]

    def test_costume_shop(self):
        import inventory
        self.enterContext(patch.dict(ny.os.environ, LAVA_NY27_COSTUMES='1', LAVA_NY27_QUESTS='1'))
        for loc, seller in items.SOUVENIR_SELLERS.items():
            self.now = ny.EXPIRY
            regular = items.stock_for(seller, loc)
            self.assertTrue(set(items.COSTUME_SLOTS).isdisjoint(regular))
            self.now -= 1
            self.assertEqual(items.stock_for(seller, loc), regular + list(items.COSTUME_SLOTS))
        self.inv.trade = inventory.TradeSession(1, seller, loc)
        stock = items.stock_for(seller, loc)
        def purchase(tid, code=inventory.UPD_BUY):
            self.frames.clear()
            self.inv.buy(dict(obj=format(stock.index(tid), 'x'), param=1), code)
            return [p['res'] for cmd, p in self.frames if cmd == 'cmdAck']
        self.assertNotEqual(purchase(3085, inventory.UPD_BUY_GOLD), [0])
        for tid in range(3085, 3091):
            self.assertEqual(purchase(tid), [0])
        self.assertEqual(self.store.character(self.cid)['afro'], 91000)
        for tid in range(3124, 3128):
            self.assertEqual(purchase(tid), [0])
        owner = self.store.character(self.cid)
        self.assertEqual((owner['afro'], owner['gold']), (89000, 10000))
        self.assertEqual(len(self.inv.rows()), 10)
        for row in self.inv.rows():
            self.assertEqual((row['brk'], row['max_break_cur']), (600, 600))
        self.now = ny.EXPIRY
        self.assertNotEqual(purchase(3085), [0])
        self.assertEqual(self.store.character(self.cid)['afro'], 89000)

    def test_costume_appearance(self):
        import inventory
        import sets
        import names
        from types import SimpleNamespace
        models = {3085: 125, 3086: 98, 3087: 97, 3088: 127, 3089: 99, 3090: 96}
        self.s.combat.ap = self.s.combat.ap_max = 100
        observer = inventory.Inventory(self.s, self.store)
        self.s.room.players = [SimpleNamespace(inv=observer)]
        for animal, parts in items.COSTUME_SETS.items():
            model = models[parts[0]]
            for tid in parts:
                frame = sets.frame(items.params_of(tid)['set_type'])
                self.assertEqual(frame['res'], model)
                self.assertEqual(names.text(frame['name']), 'Костюм ' + animal)
                self.assertIn(animal, names.text(frame['desc']))
            self.assertEqual(sets.bonuses(parts), sets.zero())
            rows = [self.store.create_item(self.cid, tid, items.WEAR, brk=600, max_break_cur=600,
                                           slot=inventory.HEAD + items.COSTUME_SLOTS[tid])
                    for tid in parts]
            self.inv.refresh_gear()
            self.assertEqual(observer.shown[self.s.pid], model)
            login = inventory.Inventory(self.s, self.store)
            login.refresh_gear(push=False)
            self.assertEqual(login.look, model)
            login.ss_get(dict(target=0, slot=inventory.MASK_WEAR))
            self.assertEqual(self.frames[-1][1]['set_res'], model)
            for row in rows:
                self.store.update_item(row['uniq'], slot=inventory.BAG)
                self.inv.refresh_gear()
                self.assertEqual(observer.shown[self.s.pid], 0)
                self.store.update_item(row['uniq'], slot=row['slot'])
                self.inv.refresh_gear()
                self.assertEqual(observer.shown[self.s.pid], model)
            other = 3086 if parts[0] == 3085 else 3085
            self.store.update_item(rows[0]['uniq'], slot=inventory.BAG)
            mask = self.store.create_item(self.cid, other, items.WEAR, slot=inventory.HEAD, brk=600)
            self.inv.refresh_gear()
            self.assertEqual(observer.shown[self.s.pid], 0)
            for row in [*rows, mask]:
                self.store.delete_item(row['uniq'])

    def test_costume_expiry(self):
        import inventory
        import ny27_rewards
        from types import SimpleNamespace
        online = SimpleNamespace(by_char={self.cid: self.s})
        self.s.combat.ap = self.s.combat.ap_max = 100
        for tid in items.COSTUME_SETS['собаки']:
            self.store.create_item(self.cid, tid, items.WEAR, brk=600,
                                   slot=inventory.HEAD + items.COSTUME_SLOTS[tid])
        self.inv.refresh_gear(push=False)
        self.assertEqual(self.inv.look, 125)
        for tid, slot in ((3128, inventory.BANK), (3129, inventory.BAG), (items.FROST_HAT, inventory.BAG)):
            self.store.create_item(self.cid, tid, items.root_of(tid), slot=slot)
        self.now = ny.EXPIRY - 1
        ny27_rewards.expire_snow(self.store, online)
        self.assertEqual(len(self.inv.rows()), 8)
        self.now += 1
        with patch.object(self.inv, 'push_look') as look:
            ny27_rewards.expire_snow(self.store, online)
            ny27_rewards.expire_snow(self.store, online)
            look.assert_called_once()
            self.assertEqual(self.inv.look, 0)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [items.FROST_HAT])

    def reserve_dose(self, cid, tid):
        import ny27_store
        return ny27_store.reserve_sale(self.store.db, cid, tid, 1)

    def buy_certificate(self):
        return self.buy(ny.CERTIFICATE)


class Shop(ShopFixture):
    def afro_shop(self):
        import inventory
        self.inv.trade = inventory.TradeSession(1, 2018, 609)

    def test_cross_client_purchase_message(self):
        self.afro_shop()
        with patch.object(self.s, 'answer') as chat:
            self.assertEqual(self.buy(60119), 0)
            chat.assert_not_called()
            self.assertNotEqual(self.buy(60119), 0)
            reason = next(p['ny_reason'] for c, p in self.frames if c == 'cmdAck')
            self.assertIn('Лимит на сегодня', reason)
            chat.assert_not_called()

    def test_last_daily_unit_across_connections(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from tempfile import TemporaryDirectory
        import accounts
        import inventory
        import ny27_store
        import storage
        with TemporaryDirectory() as folder:
            path = folder + '/daily.db'
            with patch.object(storage, 'DB_URL', ''):
                store = accounts.Store(path)
            aid, _ = store.register('season-test', 'test-only')
            heroes = [store.create_character(aid, n, 0, '1')[0] for n in ('FirstNY', 'SecondNY')]
            store.close()
            gate = Barrier(2, timeout=10)

            def reserve(cid):
                db = storage.SqliteDB(path)
                try:
                    gate.wait()
                    with storage.atomic(db):
                        return ny27_store.reserve_sale(db, cid, 60119, 1)
                finally:
                    db.close()

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(reserve, heroes))
            self.assertEqual(results.count(None), 1)
            self.assertIn('Лимит на сегодня', next(x for x in results if x))

    def test_icicle_daily_account_limit(self):
        import storage
        self.afro_shop()
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        self.assertIsNone(ny.DOSES[ny.ICICLE].quota)
        before = self.store.money(self.cid)
        for _ in range(3):
            self.assertEqual(self.buy(ny.ICICLE), 0)
        with storage.atomic(self.store.db):
            self.assertIn('Лимит на сегодня', self.reserve_dose(peer, ny.ICICLE))
        self.assertEqual(self.store.money(self.cid), (before[0] - 150, before[1]))
        self.now += 86400
        self.assertEqual(self.buy(ny.ICICLE), 0)

    def test_ice_sales(self):
        import storage
        self.now = ny.midnight(2026, 12, 23)
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'IceTester', 0, '1')
        for _ in range(10):
            self.assertEqual(self.buy(ny.ICE_CREAM), 0)
        with storage.atomic(self.store.db):
            self.assertIn('Лимит на сегодня', self.reserve_dose(peer, ny.ICE_CREAM))
        self.assertNotEqual(self.buy(ny.ICE_CREAM), 0)
        self.now += 86400
        self.assertEqual(self.buy(ny.ICE_CREAM), 0)
        self.now = ny.midnight(2027, 1, 26) - 1
        self.assertEqual(self.buy(ny.ICE_CREAM), 0)
        self.now += 1
        self.assertNotIn(ny.ICE_CREAM, items.stock_for(1013, 41))

    def test_december_23_midnight(self):
        self.afro_shop()
        self.now = ny.midnight(2026, 12, 23) - 1
        with patch.dict(ny.os.environ, {}, clear=True):
            for wait in ('меньше минуты', '24 ч'):
                self.assertEqual(self.buy(60119), 0)
                self.assertNotEqual(self.buy(60119), 0)
                reason = next(p['ny_reason'] for c, p in self.frames if c == 'cmdAck')
                self.assertIn(f'До обновления {wait}.', reason)
                self.now += 1

    def test_certificate_single_purchase(self):
        self.fill_slots(4)
        self.assertNotEqual(self.buy(ny.CERTIFICATE, 2), 0)
        self.assertEqual(self.store.money(self.cid)[1], 10000)
        self.assertEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertIsNone(self.inv.trade.season_quote)
        self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertEqual(self.store.money(self.cid)[1], 7000)
        self.assertEqual(len(self.store.items_of(self.cid, type_id=ny.CERTIFICATE)), 1)

    def test_certificate_purchase_hides_offer_for_account(self):
        import inventory
        self.fill_slots(4)
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'NextHero', 0, '1')
        self.store.save_spec_slots(peer, 4)
        def stock(cid, loc):
            return inventory.visible_stock(self.store, ny.TREE, loc, cid)
        self.assertIn(ny.CERTIFICATE, stock(peer, 41))
        self.assertEqual(self.buy_certificate(), 0)
        for cid in (self.cid, peer):
            for loc in (41, 255, 445, 446):
                self.assertNotIn(ny.CERTIFICATE, stock(cid, loc))
                self.assertEqual(list(stock(cid, loc)), list(ny.TREE_GIFTS))

    def test_certificate_gateway_purchase(self):
        self.s.via_gateway = True
        self.fill_slots(4)
        self.assertEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertEqual(self.store.money(self.cid)[1], 7000)

    def test_tree_hides_certificate_at_capacity(self):
        import inventory
        for learned, slots in ((0, 4), (0, 11), (0, 12), (12, 4)):
            self.fill_slots(learned)
            self.store.save_spec_slots(self.cid, slots)
            for loc in (41, 255, 445, 446):
                stock = inventory.visible_stock(self.store, ny.TREE, loc, self.cid)
                self.assertEqual(ny.CERTIFICATE in stock, max(learned, slots) < 12)
                self.assertEqual(list(stock[:len(ny.TREE_GIFTS)]), list(ny.TREE_GIFTS))

    def fill_slots(self, n):
        ch = self.s.char
        ch.afro, ch.gold = self.store.money(self.cid)
        ch.spec[:n] = [[0, 0, 1250] for _ in range(n)]
        ch.spec_slots = n
        ch._spec_slots_dirty = True
        ch.save(self.store)
        return ch

    def test_certificate(self):
        import ny27_certificate as cert
        import progression
        import quests
        import spec_access_service as teacher
        self.assertTrue(quests.kept_on_death(ny.CERTIFICATE))
        self.assertTrue(quests.not_on_ground(ny.CERTIFICATE))
        self.fill_slots(3)
        for _ in range(2):
            self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.fill_slots(4)
        self.assertNotEqual(self.buy(ny.CERTIFICATE, 2), 0)
        self.assertEqual(self.buy_certificate(), 0)
        self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertEqual(self.store.money(self.cid)[1], 7000)
        ch = self.s.char
        self.assertIn('25 G', cert.use(self.s, ['да']))
        self.now = ny.EXPIRY
        self.assertIn('бесплатно', cert.use(self.s, ['да']))
        self.assertEqual(self.store.spec_slots(self.cid), 5)
        self.assertFalse(self.inv.rows())
        self.assertIn('уже использован', cert.use(self.s, ['да']))
        self.assertEqual(teacher.apply(self.store, ch, progression.UPD_LEARN, 8), (0, (0, 0)))
        self.assertEqual(self.store.money(self.cid)[1], 7000)

    def test_certificate_and_reset_share_capacity(self):
        import ny27_certificate as cert
        import progression as p
        import spec_access_service as teacher

        ch = self.fill_slots(4)
        self.assertEqual(self.buy_certificate(), 0)
        ch.set_skill(p.SHOOTING, 17)
        ch.save(self.store)
        paid = self.store.money(self.cid)
        for idx in (2, 3):
            self.assertEqual(teacher.apply(self.store, ch, p.UPD_FORGET, idx)[0], 0)
        self.assertIn('Подтвердите', cert.use(self.s, []))
        self.assertEqual(cert.pending(self.store, self.cid), 1)
        self.assertEqual(len(self.store.items_of(self.cid, type_id=ny.CERTIFICATE)), 1)
        for idx in (4, 5):
            self.assertEqual(teacher.apply(self.store, ch, p.UPD_LEARN, idx), (0, (0, 0)))
        self.assertIn('Подтвердите', cert.use(self.s, []))
        self.assertIn('Получен 1 заряд', cert.use(self.s, ['да']))
        self.assertEqual(cert.pending(self.store, self.cid), 0)
        ch = p.Character.load(self.store, self.cid)
        self.assertEqual(ch.spec_capacity(), 5)
        self.assertEqual(teacher.apply(self.store, ch, p.UPD_LEARN, 6), (0, (0, 0)))
        self.assertEqual(teacher.apply(self.store, ch, p.UPD_FORGET, 6)[0], 0)
        ch = p.Character.load(self.store, self.cid)
        self.assertEqual(teacher.apply(self.store, ch, p.UPD_LEARN, 7), (0, (0, 0)))
        self.assertEqual(ch.spec_capacity(), 5)
        self.assertEqual(ch.spec_cost(), (0, 75 * p.GOLD_OUNCE))
        self.assertEqual(self.store.money(self.cid), paid)

    def test_certificate_account_and_rollback(self):
        self.fill_slots(4)
        import ny27_certificate as cert
        import storage
        with patch.object(self.inv, 'create', side_effect=ValueError):
            self.assertNotEqual(self.buy_certificate(), 0)
        self.assertEqual(self.store.money(self.cid)[1], 10000)
        self.assertEqual(self.buy_certificate(), 0)
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        with storage.atomic(self.store.db):
            self.assertIn('уже приобретён', cert.reserve(self.store, self.store.character(peer), ny.CERT_PRICE, self.inv.trade))
        self.fill_slots(4)
        self.store.save_spec_slots(self.cid, 5)
        self.assertIn('место №6', cert.use(self.s, ['да']))
        self.assertTrue(cert.pending(self.store, self.cid))

    def exchange_for_test(self):
        import ny27_certificate as cert
        import ny27_store as ledger
        import storage
        cid = self.inv.char_id
        aid = self.store.character(cid)['account_id']
        with storage.atomic(self.store.db):
            self.store.lock_quest_character(cid)
            # Seed credits directly to test exchange independently of the calendar cap.
            ledger.grant_locked(self.store.db, aid, cid, f'santa_snow_{cid}', 0)
            for day in range(cert.SNOW_PRICE // 2):
                ledger.grant_locked(self.store.db, aid, cid, f'day_{day + cid * 100}', 0)
            if cert.exchange_error(self.store, cid, aid):
                return None
            cert.reserve_exchange(self.store, cid)
            return self.inv.create(ny.CERTIFICATE)

    def test_certificate_independent_free_and_purchase(self):
        import ny27_certificate as cert
        self.store.set_money(self.cid, 0, 20000)
        self.fill_slots(10)
        with patch.object(self.inv, 'carry_limit', return_value=-1):
            self.assertIsNotNone(self.exchange_for_test())
        self.assertIsNone(self.exchange_for_test())
        self.assertEqual(self.buy_certificate(), 0)
        self.assertEqual(cert.pending(self.store, self.cid), 2)
        first, second = self.store.items_of(self.cid, type_id=ny.CERTIFICATE)
        self.assertIn('бесплатно', cert.use(self.s, [], serial=second['uniq']))
        self.assertEqual(self.store.spec_slots(self.cid), 11)
        self.assertEqual(cert.pending(self.store, self.cid), 1)
        self.assertNotIn('бесплатно', cert.use(self.s, [], serial=second['uniq']))
        self.assertIn('бесплатно', cert.use(self.s, [], serial=first['uniq']))
        self.assertEqual(self.store.spec_slots(self.cid), 12)
        self.assertEqual(cert.pending(self.store, self.cid), 0)
        self.assertEqual(self.store.money(self.cid)[1], 17000)
        self.assertFalse(self.inv.rows())
        self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertIsNone(self.exchange_for_test())
        self.assertEqual(self.store.money(self.cid)[1], 17000)

    def test_certificate_purchase_then_exchange_before_use(self):
        import ny27_certificate as cert
        self.fill_slots(4)
        self.assertEqual(self.buy_certificate(), 0)
        self.assertIsNotNone(self.exchange_for_test())
        self.assertEqual(cert.pending(self.store, self.cid), 2)
        for slots, row in enumerate(self.store.items_of(self.cid, type_id=ny.CERTIFICATE), 5):
            self.assertIn('бесплатно', cert.use(self.s, [], serial=row['uniq']))
            self.assertEqual(self.store.spec_slots(self.cid), slots)
        self.assertEqual(self.store.spec_slots(self.cid), 6)
        self.assertEqual(cert.pending(self.store, self.cid), 0)

    def test_certificate_free_once_across_heroes(self):
        import ny27_certificate as cert
        self.fill_slots(4)
        self.assertEqual(self.buy_certificate(), 0)
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'PeerGift', 0, '1')
        with patch.object(self.s, 'char_id', peer):
            self.assertIsNotNone(self.exchange_for_test())
            self.assertIsNone(self.exchange_for_test())
        self.assertIsNone(self.exchange_for_test())
        self.assertEqual(cert.pending(self.store, peer), 1)
        self.assertEqual(cert.pending(self.store, self.cid), 1)

    def test_certificate_last_slot(self):
        import ny27_certificate as cert
        import progression
        import spec_access_service as teacher
        self.store.set_money(self.cid, 0, 20000)
        ch = self.fill_slots(11)
        self.assertEqual(self.buy_certificate(), 0)
        self.assertIn('45 G', cert.use(self.s, []))
        self.assertIn('бесплатно', cert.use(self.s, ['да']))
        self.assertEqual(self.store.spec_slots(self.cid), 12)
        self.assertEqual(self.store.money(self.cid)[1], 17000)

    def test_certificate_survives_paid_last_slot_until_new_specialization(self):
        import ny27_certificate as cert
        import progression as p
        import spec_access_service as teacher

        self.store.set_money(self.cid, 0, 20000)
        ch = self.fill_slots(11)
        self.assertEqual(self.buy_certificate(), 0)
        coupon, = self.store.items_of(self.cid, type_id=ny.CERTIFICATE)
        price = ch.spec_cost()
        self.assertEqual(teacher.apply(self.store, ch, p.UPD_LEARN, 11), (0, price))
        self.assertEqual(self.store.money(self.cid)[1], 17000 - price[1])
        self.assertEqual(self.store.spec_slots(self.cid), 12)
        serial = coupon['uniq']
        self.assertEqual(cert.use(self.s, [], serial=serial), cert.FULL)
        self.assertEqual(teacher.apply(self.store, ch, p.UPD_FORGET, 11)[0], 0)
        self.assertEqual(cert.use(self.s, [], serial=serial), cert.FULL)
        self.assertEqual(cert.pending(self.store, self.cid), 1)
        self.assertIsNotNone(self.store.item(serial))
        self.assertEqual(teacher.apply(self.store, ch, p.UPD_LEARN, 11), (0, (0, 0)))
        self.now = ny.EXPIRY + 1
        with patch.object(p, 'LEARNABLE', p.LEARNABLE | {12}):
            self.assertIn('место №13', cert.use(self.s, [], serial=serial))
            self.assertEqual(self.store.spec_slots(self.cid), 13)
            self.assertEqual(teacher.apply(self.store, ch, p.UPD_LEARN, 12), (0, (0, 0)))
            self.assertEqual(self.store.money(self.cid)[1], 17000 - price[1])
            self.assertIsNone(self.store.item(serial))
            self.assertEqual(cert.pending(self.store, self.cid), 0)

    def test_last_charge_keeps_exchange_for_another_hero(self):
        import ny27_certificate as cert
        import ny27_store as ledger
        import ny27_rewards as rewards
        self.fill_slots(11)
        aid = self.store.character(self.cid)['account_id']
        self.assertEqual(self.buy_certificate(), 0)
        self.assertIn('Нужно 75', cert.exchange_error(self.store, self.cid, aid))
        self.assertIn('Подтвердите', cert.use(self.s, []))
        self.assertIn('Получен 1 заряд', cert.use(self.s, ['да']))
        self.assertTrue(cert.exchange_open(self.store, self.cid, aid))
        self.assertIsNone(self.exchange_for_test())
        self.assertIn(cert.FULL, cert.exchange_error(self.store, self.cid, aid))
        self.assertIn(cert.OTHER, cert.exchange_error(self.store, self.cid, aid))
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, self.cid)), 75)
        self.assertFalse(ledger.claimed(self.store.db, aid, cert.FREE))
        peer, _ = self.store.create_character(aid, 'NextHero', 0, '1')
        self.store.save_spec_slots(peer, 4)
        with patch.object(self.s, 'char_id', peer):
            self.assertIsNotNone(self.exchange_for_test())
        self.assertEqual(cert.pending(self.store, peer), 1)
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, self.cid)), 75)

    def test_certificate_expired_confirmation_and_rollback(self):
        import ny27_certificate as cert
        self.fill_slots(5)
        self.assertEqual(self.buy_certificate(), 0)
        with patch.object(cert.time, 'monotonic', side_effect=[10, 70, 71]):
            self.assertIn('45 G', cert.use(self.s, []))
            self.assertIn('Подтвердите', cert.use(self.s, ['да']))
            with patch.object(self.store, 'delete_item', side_effect=ValueError):
                with self.assertRaises(ValueError):
                    cert.use(self.s, ['да'])
        self.assertTrue(cert.pending(self.store, self.cid))
        self.assertEqual(self.store.spec_slots(self.cid), 5)
        self.assertEqual(self.s.char.spec_slots, 5)
        self.assertEqual(len(self.inv.rows()), 1)

    def test_full_no_purchase(self):
        self.fill_slots(12)
        self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertEqual(self.store.money(self.cid)[1], 10000)


    def test_personal_items(self):
        import combat
        import inventory
        from test_gold_death import AlwaysDrop
        self.assertIn(ny.BARMALEY_VACCINE, ny.PERSONAL)
        self.assertTrue({3156, 3157} <= ny.PERSONAL)
        for tid in ny.CAMP_TOYS:
            self.assertTrue(items.npc_buyback_forbidden(tid))
            self.assertFalse(items.params_of(tid)['exchang'])
        rows = [dict(type_id=tid, uniq=tid, count=1, slot=inventory.BAG) for tid in ny.PERSONAL]
        self.assertEqual(combat.death_losses(rows, rng=AlwaysDrop()), [])
        import barter
        import gold_trade
        import mail
        import quests
        for tid in ny.PERSONAL:
            with self.subTest(tid=tid):
                self.assertFalse(barter.tradable(tid))
                self.assertFalse(mail.postable(tid))
                self.assertFalse(gold_trade.auctionable(tid))
                self.assertTrue(quests.kept_on_death(tid))
                self.assertTrue(quests.not_on_ground(tid))

    def test_doses_use_single_purchase_and_reject_whole_excess(self):
        before = self.store.money(self.cid)
        with patch.object(self.inv.trade, 'confirm_season_purchase', side_effect=AssertionError):
            self.assertEqual(self.buy(60100, 2), 0)
            self.assertNotEqual(self.buy(60100, 2), 0)
            self.assertEqual(self.buy(60100), 0)
            self.assertNotEqual(self.buy(60100), 0)
        self.assertEqual(self.store.money(self.cid), (before[0] - 300, before[1]))
        self.assertEqual(self.inv.bag_pieces()[60100], 3)

    def test_wreath_gift(self):
        import ny27_gifts
        self.assertNotIn(60117, ny27_gifts.contents(0, 1))
        self.assertEqual(ny27_gifts.contents(0, 1).count(60125), 3)
        self.assertEqual(items.params_of(60125)['bonus_act_time'], 300)

    def test_perception_limit(self):
        self.check_daily_and_season_limits(60131)

    def test_constitution_limit(self):
        self.check_daily_and_season_limits(60132)

    def test_late_treats(self):
        self.now = ny.SALES_END
        self.assertIn(60100, items.stock_for(1013, 36))
        self.assertNotIn(60131, items.stock_for(2018, 609))
        self.assertEqual(self.buy(60100), 0)
        self.now = ny.EXPIRY
        self.assertNotIn(60100, items.stock_for(1013, 36))

    def test_nut_limit(self):
        self.check_daily_and_season_limits(60118)

    def test_chocolate_limit(self):
        self.check_daily_and_season_limits(60114)

    def test_hare_limit(self):
        import gold_trade
        self.assertFalse(gold_trade.transferable(60112))
        self.assertFalse(gold_trade.auctionable(60112))
        self.check_daily_and_season_limits(60112)

    def test_gift_equivalence(self):
        import ny27_gifts
        for label, old, current in [('ловкость', 60126, 60112), ('сила', 60127, 60113),
                                    ('интеллект', 60128, 60114)]:
            self.assertIn(current, ny27_gifts.contents(0, 1), label)
            self.assertEqual(ny.DOSES[current].value, 10)
            self.assertEqual(ny.DOSES[current].minutes, 60)
            self.assertEqual(effects.definition(old), effects.definition(current))
            self.assertEqual(ny.DOSES[old].description(), ny.DOSES[current].description())
            self.assertNotIn(old, items.stock_for(2018, 609))

    def test_olivier_limit(self):
        import gold_trade
        self.assertFalse(gold_trade.transferable(60113))
        self.assertFalse(gold_trade.auctionable(60113))
        self.check_daily_and_season_limits(60113)

    def check_daily_and_season_limits(self, tid):
        import storage
        self.assertNotIn(tid, items.stock_for(1013, 41))
        self.afro_shop()
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'LimitTester', 0, '1')
        self.store.set_money(self.cid, 150000, 10000)
        quota = 14 if tid == 60118 else 25
        for day in range((quota + 1) // 2):
            self.now = ny.OPEN + day * 86400
            for _ in range(min(2, quota - day * 2)):
                self.assertEqual(self.buy(tid), 0)
            if day == 0:
                with storage.atomic(self.store.db):
                    self.assertIn('Лимит на сегодня', self.reserve_dose(peer, tid))
        self.now += 86400
        with storage.atomic(self.store.db):
            self.assertIn('Лимит на сезон', self.reserve_dose(peer, tid))
        self.assertEqual(self.store.money(self.cid), (150000 - 100 * quota, 10000))

    def test_afro_crit_sales(self):
        import inventory
        import ny27_store
        self.store.set_money(self.cid, 1500000, 10000)
        self.inv.trade = inventory.TradeSession(1, 2018, 609)
        stock = items.stock_for(2018, 609)
        self.assertTrue({60116, 60117}.isdisjoint(stock))
        self.assertTrue({60124, 60125}.isdisjoint(items.stock_for(1013, 609)))

        def attempt(tid, code=inventory.UPD_BUY):
            self.frames.clear()
            self.inv.buy(dict(obj=format(stock.index(tid), 'x'), param=1), code)
            ack, = [p for cmd, p in self.frames if cmd == 'cmdAck']
            return ack

        for tid in (60124, 60125):
            self.assertNotEqual(attempt(tid, inventory.UPD_BUY_GOLD)['res'], 0)
        self.assertTrue({60116, 60117}.isdisjoint(items.stock_for(1013, 609)))
        for day in range(10):
            self.now = ny.OPEN + day * 86400
            for tid in [60124] * 5 + [60125] * 5:
                self.assertEqual(attempt(tid)['res'], 0)
            self.assertIn('Лимит на сегодня', attempt(60124)['ny_reason'])
            self.assertIn('Лимит на сегодня', attempt(60125)['ny_reason'])
        self.assertIn('Шар 0/25', ny27_store.quota(self.store.db, self.cid))
        self.now += 86400
        self.assertIn('Кевлар 5/25', ny27_store.quota(self.store.db, self.cid))
        self.assertIn('Шар 5/25', ny27_store.quota(self.store.db, self.cid))
        self.assertEqual(self.store.money(self.cid), (1490000, 10000))
        self.now = ny.SALES_END
        self.assertTrue({60124, 60125}.isdisjoint(items.stock_for(2018, 609)))

    def test_afro_limits_follow_account(self):
        import inventory
        import ny27_store
        import storage
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'AfroTester', 0, '1')
        with storage.atomic(self.store.db):
            def reserve(cid):
                return ny27_store.reserve_sale(self.store.db, cid, 60124, 1)
            for cid in (self.cid, peer, self.cid, peer, self.cid):
                self.assertIsNone(reserve(cid))
            self.assertIn('До обновления 24 ч.', reserve(peer))
            self.now += 86400
            self.assertIsNone(reserve(peer))
            self.assertIn('Шар 4/69', ny27_store.quota(self.store.db, self.cid))

    def test_afro_crit_items(self):
        import gold_trade
        import quests
        for tid, gold, stat, price, amount, duration in (
                (60124, 4183, 'cp', 100, 50, 300),
                (60125, 4185, 'ce', 100, 50, 300)):
            info = items.params_of(tid)
            self.assertEqual((info['cost'], info['g_cost']), (price, 0))
            value = effects.definition(tid)
            self.assertEqual(value['family'], effects.definition(gold)['family'])
            manager = effects.Effects(self.s)
            manager.active[value['family']] = effects.Active(gold, self.now, self.now + 600)
            manager.check(tid)
            self.assertGreater(amount, effects.definition(gold)['bonuses'][stat])
            self.assertEqual(value['bonuses'][stat], amount)
            self.assertEqual(value['duration'], duration)
            self.assertNotIn(tid, effects.ONLINE_ONLY)
            self.assertFalse(gold_trade.transferable(tid))
            self.assertFalse(gold_trade.auctionable(tid))
            self.assertTrue(quests.kept_on_death(tid))
            self.assertTrue(quests.not_on_ground(tid))

    def test_snowman_full_daily_stock_in_one_order_per_item(self):
        import inventory
        self.now = ny.EVENT.ice_start
        self.inv.trade = inventory.TradeSession(1, ny.SNOWMAN, 41)
        balance = self.store.money(self.cid)[0]
        for tid in items.stock_for(ny.SNOWMAN, 41):
            dose = ny.DOSES[tid]
            self.assertEqual(self.buy(tid, dose.daily), 0, dose.title)
            self.assertNotEqual(self.buy(tid), 0)
            balance -= dose.afro * dose.daily
            self.assertEqual(self.store.money(self.cid)[0], balance)
            self.assertEqual(self.inv.bag_pieces()[tid], dose.daily)

    def test_snowman_daily_and_season_limits_all_items(self):
        import inventory
        self.inv.trade = inventory.TradeSession(1, ny.SNOWMAN, 41)
        cash = self.store.money(self.cid)[0]
        used = {tid: 0 for tid, dose in ny.DOSES.items() if dose.afro}
        for day in range(26):
            self.now = ny.EVENT.ice_start + day * 86400
            self.assertCountEqual(items.stock_for(ny.SNOWMAN, 41), used.keys())
            for tid in used:
                dose = ny.DOSES[tid]
                count = dose.daily
                if dose.quota is not None:
                    count = min(count, dose.quota - used[tid])
                if count:
                    self.assertEqual(self.buy(tid, count), 0, (day, tid))
                    used[tid] += count
                    cash -= dose.afro * count
                self.assertNotEqual(self.buy(tid), 0, (day, tid))
                self.assertEqual([cmd for cmd, _ in self.frames], ['cmdAck'])
                reason = self.frames[-1][1]['ny_reason']
                self.assertIn('сезон' if used[tid] == dose.quota else '24 ч', reason)
                self.assertEqual(self.store.money(self.cid)[0], cash)
            self.assertEqual(self.inv.bag_pieces(), used)

    def test_snowman_stock_and_calendar_indices(self):
        import ny27_quests as story
        for town in story.TREE_LOCATIONS:
            self.now = ny.EVENT.ice_start - 1
            first = items.stock_for(ny.SNOWMAN, town)
            self.now += 1
            full = items.stock_for(ny.SNOWMAN, town)
            self.assertEqual(full, first + [ny.ICE_CREAM])
            self.assertCountEqual(full, [tid for tid, dose in ny.DOSES.items() if dose.afro])
            self.assertEqual(len({ny.DOSES[i].title for i in full}), len(full))
            self.now = ny.SALES_END
            self.assertEqual(items.stock_for(ny.SNOWMAN, town), list(ny.FEAST))
            self.now = ny.CLOSE
            self.assertEqual(items.stock_for(ny.SNOWMAN, town), [])

    def test_limit(self):
        self.assertNotEqual(self.buy(60100, 4), 0)
        self.assertEqual(self.buy(60100), 0)
        self.assertEqual(self.buy(60100), 0)
        self.assertEqual(self.buy(60100), 0)
        self.assertNotEqual(self.buy(60100), 0)
        self.assertIn('До обновления 24 ч.', self.frames[-1][1]['ny_reason'])
        self.assertEqual(self.buy(60106), 0)
        self.afro_shop()
        self.assertEqual(self.buy(60119), 0)
        self.assertEqual(self.buy(60118), 0)
        self.assertEqual(self.store.money(self.cid), (99300, 10000))
        self.now += 86400
        self.assertEqual(self.buy(60118), 0)
        self.assertEqual(len(self.inv.rows()), 7)
        self.now = ny.SALES_END
        self.assertNotIn(60118, items.stock_for(2018, 609))

    def test_rollback(self):
        self.afro_shop()
        before = self.store.money(self.cid)
        with patch.object(self.inv, 'create', side_effect=ValueError):
            self.assertNotEqual(self.buy(60119), 0)
        self.assertEqual(self.store.money(self.cid), before)
        self.assertEqual(self.buy(60119), 0)

    def test_account_treats(self):
        import storage
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        self.assertTrue(peer)
        with storage.atomic(self.store.db):
            def reserve(cid, tid):
                return self.reserve_dose(cid, tid)
            for tid in (60104, 60105, 60110, 60111):
                self.assertTrue(reserve(self.cid, tid))
            for _ in range(8):
                self.assertIsNone(reserve(self.cid, 60100))
                self.assertIsNone(reserve(peer, 60100))
                self.assertIsNone(reserve(peer, 60100))
                self.assertTrue(reserve(peer, 60100))
                self.now += 86400
            self.now = ny.EXPIRY - 1
            self.assertIsNone(reserve(peer, 60100))
            self.assertIn('Лимит на сезон', reserve(self.cid, 60100))
            self.now = ny.EXPIRY
            self.assertIn('закрыты', reserve(peer, 60100))

    def test_retry_reward(self):
        import storage
        import ny27_store as ledger
        with storage.atomic(self.store.db):
            self.assertTrue(ledger.grant(self.store.db, self.cid, 'rescue1', 9))
            self.assertFalse(ledger.grant(self.store.db, self.cid, 'rescue1', 17))
        self.assertIsNone(ledger.deliver(self.inv, 'rescue1', 60103))
        with patch.object(self.inv, 'carry_limit', return_value=0):
            self.assertTrue(ledger.deliver(self.inv, 'rescue1', 60100))
        self.assertIsNone(ledger.deliver(self.inv, 'rescue1', 60100))
        self.assertEqual(self.buy(60100), 0)


class Story(ShopFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_QUESTS': '1'}))
        import progression
        self.s.char.set_skill(progression.SHOOTING, 10)
        self.s.via_gateway = False
        self.s.active = self.store.character(self.cid)

    def visit(self, loc, kind):
        import test_quest_state
        import world
        self.s.loc = world.location(loc)
        test_quest_state.contact(self.s, kind)
        self.frames.clear()

    def start(self, loc, npc, q):
        import quests
        self.visit(loc, npc)
        self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(npc).index(q)))
        self.assertTrue(self.store.has_quest(self.cid, q), self.frames)

    def finish(self, loc, npc, q, choice=0):
        self.visit(loc, npc)
        row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
        self.s.cmd_q_co(dict(mob=1, q_id=row['q_id'], obj_idx=choice))
        self.assertFalse(self.store.has_quest(self.cid, q), self.frames)

    def test_season_warning_texts(self):
        import quests
        import ny27_quests as story
        warnings = {19511, 19524, 19525, 19527, 19528, 19529, 19531, 19545,
                    19532, 19540, 19544, 19546, 19547, 19548, 19554, 19559}
        for t in story.TYPES:
            with self.subTest(quest=t):
                start = quests.get(t).texts[quests.START]
                alert = '<Br><Br><b>Внимание:</b> '
                note = '<Br><Br><b>Примечание:</b> '
                self.assertEqual(start.count(alert), int(t in warnings))
                self.assertLessEqual(start.count(alert) + start.count(note), 1)
                for tag in ('hint', 'b'):
                    self.assertEqual(start.count('<' + tag + '>'), start.count('</' + tag + '>'))
                if t in story.LETTERS:
                    self.assertIn('выбери одно письмо', start)
                if t in (story.BUNKER_CLAIM, story.BUNKER_SOLO):
                    self.assertIn('одна на аккаунт за сезон', start)
                if t in story.YAGA_MILESTONES or t in story.BUNKER_BONUSES:
                    self.assertIn('только этим персонажем', start)
                if t in story.TREATS:
                    self.assertIn('на персонажа', start)

    def test_season_reward_cards(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        import quests
        self.visit(41, story.TREE)

        def cards(q):
            self.s.cmd_q_si(dict(q_type=q))
            frame = self.frames[-1][1]
            self.assertEqual(len(frame['rew_obj']), len(frame['num_rew_obj']))
            return list(zip(frame['rew_obj'], frame['num_rew_obj']))

        for q in story.TYPES:
            for tid, count in cards(q):
                self.assertGreater(count, 0)
                self.assertTrue(items.params_of(tid))
        self.assertEqual(cards(19511), [(60118, 1), (60124, 1), (60125, 1)])
        self.assertEqual(cards(story.BANANAS), [*story.BANANA_REWARD, (ny.SNOWFLAKE, 3)])
        self.assertEqual(cards(story.CAMP_TOYS), [(ny.SNOWFLAKE, 2)])
        self.assertEqual(cards(story.FEAST_EXCHANGE), story.feast_reward(10))
        self.assertEqual(cards(story.TICKET_EXCHANGE), [(rewards.gold_ticket(10), 1)])
        self.assertEqual(cards(19550), list(story.YAGA_FIFTH))
        for q, amount in ((19551, 10), (19552, 15), (19553, 20)):
            self.assertEqual(cards(q), [(ny.SNOWFLAKE, amount)])
        self.assertEqual(cards(story.YAGA_BUNDLE), [(ny.FESTIVE_BUNDLE, 1)])
        self.assertEqual(cards(story.YAGA_DAILY), [(ny.SNOWFLAKE, 3)])
        self.assertEqual(cards(story.DAILY_TURN), [(ny.SNOWFLAKE, 2)])
        self.assertEqual(quests.get(19511).rew_obj, [60118])

    def test_frost_oasis_levels_and_quest_owner(self):
        import ny27_quests as story
        import quests
        trip = quests.get(story.TO_OASIS)
        self.assertEqual((trip.give, trip.take), ([story.FROST], [story.FROST]))
        for town in story.TREE_LOCATIONS:
            self.visit(town, story.FROST)
            for level in range(1, 21):
                with patch.object(self.s, 'skill_level', return_value=level):
                    self.assertEqual(story.available(self.s, self.store, trip.type), 6 <= level <= 18)

    def test_intro_levels_and_leaving_nubia(self):
        import ny27_quests as story
        import quests
        with patch.object(self.s, 'skill_level', return_value=5):
            for loc in (41, 255, 445, 446):
                self.visit(loc, story.TREE)
                self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(story.TREE).index(story.INTRO)))
                self.assertFalse(self.store.has_quest(self.cid, story.INTRO))
        with patch.object(self.s, 'skill_level', return_value=6):
            self.visit(255, story.TREE)
            self.assertTrue(story.available(self.s, self.store, story.INTRO))
        with patch.object(self.s, 'skill_level', return_value=1):
            self.start(185, story.TREE, story.INTRO)
            self.finish(41, story.SNOWMAN, story.INTRO)

    def test_intro_cancel_and_stale_turn_in_across_towns(self):
        import ny27_quests as story
        self.start(185, story.TREE, story.INTRO)
        first, = self.store.quests(self.cid)
        old_id = first['q_id']
        self.s.cmd_q_ca(dict(q_id=old_id))
        self.assertFalse(self.store.has_quest(self.cid, story.INTRO))
        self.assertFalse(self.store.items_of(self.cid, type_id=60122))
        self.start(255, story.TREE, story.INTRO)
        self.visit(185, story.SNOWMAN)
        self.s.cmd_q_co(dict(mob=1, q_id=old_id, obj_idx=0))
        self.assertTrue(self.store.has_quest(self.cid, story.INTRO))
        self.assertEqual(len(self.store.items_of(self.cid, type_id=60122)), 1)
        self.finish(446, story.SNOWMAN, story.INTRO)
        self.assertFalse(self.store.items_of(self.cid, type_id=60122))
        self.assertTrue(self.store.quest_done(self.cid, story.INTRO))

    def test_market_intro_and_letters(self):
        import quests
        import ny27_quests as story

        def refused(loc, npc, kind):
            self.visit(loc, npc)
            self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(npc).index(kind)))
            self.assertFalse(self.store.has_quest(self.cid, kind))

        self.assertNotIn(379, story.TREE_LOCATIONS)
        self.assertEqual(story.TREE_LOCATIONS, {41, 255, 445, 446, 185})
        self.start(185, story.TREE, story.INTRO)
        self.finish(185, story.SNOWMAN, story.INTRO)
        self.assertTrue(self.store.quest_done(self.cid, story.INTRO))
        refused(41, story.TREE, story.INTRO)
        refused(185, story.TREE, story.INTRO)
        self.start(185, story.SNOWMAN, 19501)

    def test_single_treat_offer_per_level_band(self):
        import ny27_quests as story
        import progression
        for rank, level in enumerate((6, 9, 13, 17)):
            aid, _ = self.store.register(f'treat{level}', 'test-only')
            cid, _ = self.store.create_character(aid, f'Treat{level}', 0, '1')
            self.cid = self.s.char_id = cid
            self.s.account = {'id': aid}
            self.s.active = self.store.character(cid)
            self.s.char = progression.Character.load(self.store, cid)
            self.s.char.set_skill(progression.SHOOTING, level)
            self.store.finish_quest(-1, cid, story.RESCUE)
            expected = 19512 + rank
            self.visit(41, story.FROST)
            self.assertEqual([q for q in story.TREATS if story.available(self.s, self.store, q)], [expected])
            self.start(41, story.FROST, expected)
            self.finish(41, story.FROST, expected)
            self.assertEqual(self.inv.bag_pieces(), {60100: 2, 60106: 2})
            self.assertFalse(any(story.available(self.s, self.store, q) for q in story.TREATS))

    def test_rescue_bundle_missing_history_and_full_bag(self):
        import ny27_quests as story
        self.assertFalse(story.available(self.s, self.store, 19513))
        self.store.finish_quest(-1, self.cid, 19511)
        self.start(185, 2435, 19513)
        qid = self.store.quests(self.cid)[0]['q_id']
        with patch.object(self.s, 'over_weight', return_value=True):
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertFalse(self.store.has_quest(self.cid, 19513))
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [60100]*2 + [60106]*2)
        self.assertFalse(any(story.available(self.s, self.store, q) for q in story.TREATS))

    def test_banana_cannot_be_stored_or_traded(self):
        import bank_storage
        import gold_trade
        import inventory
        row = self.inv.create(ny.BANANA, 1)
        oid = inventory.oid_of(row)
        self.assertFalse(gold_trade.transferable(ny.BANANA))
        self.assertFalse(gold_trade.auctionable(ny.BANANA))
        with self.assertRaises(bank_storage.Refused):
            bank_storage.transfer(self.inv, oid, 1, 1, True)
        with patch.object(self.inv, 'npc_reachable', return_value=True):
            self.inv.bank_legacy_transfer(dict(obj=oid), True)
        self.assertEqual(self.store.item(row['uniq'])['slot'], inventory.BAG)

    def test_lapland_bananas(self):
        import bank_storage
        import combat
        import eden
        import inventory
        import quests
        import ny27_quests as story
        from types import SimpleNamespace
        q = story.BANANAS
        quest = quests.get(q)
        self.assertNotIn(ny.BANANA, eden.LOCAL_ITEMS)
        self.assertIn(ny.BANANA, ny.PERSONAL)
        self.assertEqual(self.inv.pieces_weight(ny.BANANA, 20), 5000)
        self.assertEqual(items.params_of(ny.BANANA)['exchang'], 0)
        self.assertEqual(items.params_of(ny.BANANA)['quest'], 1)
        fighter = SimpleNamespace(sess=self.s, store=self.store, character=self.s.character)

        def kill(eligible=True):
            collect_drop(fighter, eligible=eligible)

        self.store.finish_quest(-1, self.cid, story.RESCUE)
        kill()
        self.assertFalse(self.inv.rows())
        self.assertFalse(story.available(self.s, self.store, q))
        self.store.finish_quest(-1, self.cid, 19517)
        self.start(185, 2435, q)
        self.inv.create(3571, 20)
        self.assertFalse(quest.is_complete(quest.bag_progress({3571: 20, 4235: 20})))
        kill(False)
        with patch.object(self.s, 'over_weight', return_value=True):
            kill()
        self.assertEqual(self.inv.bag_pieces()[ny.BANANA], 1)
        row = next(r for r in self.inv.rows() if r['type_id'] == ny.BANANA)
        with self.assertRaisesRegex(bank_storage.Refused, 'банан'):
            bank_storage.transfer(self.inv, inventory.oid_of(row), 1, 1, True)
        self.s.cmd_q_ca(dict(q_id=self.store.quests(self.cid)[0]['q_id']))
        self.assertEqual(self.inv.bag_pieces(), {3571: 20})
        self.start(185, 2435, q)
        kill()
        self.now += 86401
        for _ in range(18):
            kill()
        self.assertFalse(self.store.quests(self.cid)[0]['complete'])
        kill()
        kill()
        self.assertTrue(self.store.quests(self.cid)[0]['complete'])
        self.assertEqual(self.inv.bag_pieces()[ny.BANANA], 20)
        bananas = [r for r in self.inv.rows() if r['type_id'] == ny.BANANA]
        self.assertEqual(sum(r['count'] for r in bananas), 20)
        self.assertTrue(quests.kept_on_death(ny.BANANA))
        self.assertTrue(quests.not_on_ground(ny.BANANA))
        part = bananas[0]
        self.inv.use_delete(dict(obj=inventory.oid_of(part)))
        self.s.count_bag()
        self.assertTrue(self.store.quests(self.cid)[0]['complete'])
        self.assertEqual(self.inv.bag_pieces()[ny.BANANA], 20)
        kill()
        kill()
        self.assertTrue(self.store.quests(self.cid)[0]['complete'])
        import ny27_rewards as rewards
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'BananaPeer', 0, '1')
        def balance(cid):
            return rewards.balance(rewards.keys(self.store.db, aid, cid))
        qid = self.store.quests(self.cid)[0]['q_id']
        packet = dict(mob=1, q_id=qid, obj_idx=0)
        self.visit(185, 2435)

        give = self.inv.give_pieces

        def fail_second(tid, count):
            if tid == ny.ICE_CREAM:
                raise RuntimeError('test interrupted parcel')
            return give(tid, count)

        self.visit(185, 2435)
        with patch.object(self.inv, 'give_pieces', side_effect=fail_second) as attempts:
            self.s.cmd_q_co(packet)
        self.assertEqual([c.args for c in attempts.call_args_list], list(story.BANANA_REWARD))
        self.assertEqual(self.inv.bag_pieces(), {3571: 20, ny.BANANA: 20})
        self.assertEqual(balance(self.cid), 0)
        self.assertTrue(self.store.has_quest(self.cid, q))
        with patch.object(self.inv, 'carry_limit', return_value=-1):
            self.finish(185, 2435, q)
        self.s.cmd_q_co(packet)
        self.assertEqual(balance(self.cid), 3)
        self.assertEqual(balance(peer), 0)
        self.assertFalse(story.ledger.calendar_days(self.store.db, aid))
        self.assertFalse(story.available(self.s, self.store, q))
        kill()
        self.assertEqual(self.inv.bag_pieces(), {3571: 20, 6075: 4, ny.ICE_CREAM: 5, ny.SNOWFLAKE: 3})

    def test_old_rescue_choices(self):
        import storage
        import ny27_quests as story
        self.store.finish_quest(-1, self.cid, 19511)
        with storage.atomic(self.store.db):
            story.finish(self.store, self.cid, 19511, 9, [])
        self.assertTrue(story.ledger.deliver(self.inv, 'rescue1', 60100))
        self.store.db.execute('UPDATE ny27_rewards SET delivered=60101 WHERE char_id=? AND delivered=60100',
                              (self.cid,))
        self.assertEqual(story.treat_balance(self.store, self.cid, 17),
                         (19513, [(60100, 1), (60106, 2)]))
        self.assertTrue(story.ledger.deliver(self.inv, 'rescue2', 60100))
        self.store.finish_quest(-1, self.cid, 19513)
        self.store.finish_quest(-1, self.cid, 19517)
        self.start(185, 2435, 19513)
        self.finish(185, 2435, 19513)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [60100]*2 + [60106]*2)

    def test_old_second_treat_still_claimable(self):
        import ny27_quests as story
        self.store.finish_quest(-1, self.cid, 19511)
        self.store.take_quest(self.cid, 19517, [], True)
        self.assertFalse(story.available(self.s, self.store, 19513))
        self.finish(185, 2435, 19517)
        self.assertEqual(len(self.inv.rows()), 4)

    def test_december_23_without_activation_flags(self):
        import combat
        import events
        import ny27_quests
        import rooms
        import world
        self.now = ny.midnight(2026, 12, 23) + 12 * 3600
        with patch.dict(ny.os.environ, {}, clear=True):
            locations = rooms.Rooms(world.mob_types())
            for loc_id in ny27_quests.SPAWNS.keys() | ny27_quests.YAGA_SPAWNS.keys():
                placements = ny27_quests.SPAWNS.get(loc_id, ()) + ny27_quests.YAGA_SPAWNS.get(loc_id, ())
                room = locations.get(loc_id)
                rc = combat.room_combat(room, self.store)
                events.keep(rc)
                events.keep(rc)
                kinds = {kind for _, _, kind in placements}
                self.assertCountEqual(
                    [(npc.cell, npc.type_id) for npc in room.npcs.values() if npc.type_id in kinds],
                    [(y * room.loc.width + x, kind) for x, y, kind in placements])
                with patch.object(ny.time, 'time', return_value=ny.CLOSE):
                    events.keep(rc)
                    self.assertFalse({npc.type_id for npc in room.npcs.values()}
                                     & {kind for _, _, kind in placements})
            self.assertEqual(ny27_quests.Window.slot(None), ny.OPEN)
            for loc, npc in items.SOUVENIR_SELLERS.items():
                self.assertTrue(set(items.COSTUME_SLOTS) <= set(items.stock_for(npc, loc)))
            from training import catalog
            self.assertTrue(set(items.COSTUME_SLOTS).isdisjoint(catalog.item_catalogue()))
            self.assertIn(60118, items.stock_for(2018, 609))
            self.start(41, 6538, 19511)

    def collect_mandarin(self):
        import combat
        from types import SimpleNamespace
        fighter = SimpleNamespace(sess=self.s, store=self.store, character=self.s.character)
        collect_drop(fighter, eligible=True)

    def test_legacy_mandarins_and_cancel(self):
        import ny27_quests as story
        qid = self.store.take_quest(self.cid, story.RESCUE, {'kill_num': [12]}, False)
        for _ in range(2):
            story.restore_quest_items(self.inv, self.store, self.cid)
            self.assertEqual(self.inv.bag_pieces(), {ny.MANDARIN: 12})
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertEqual(self.inv.bag_pieces(), {})

    def test_rescue(self):
        import quests
        self.start(41, 6538, 19511)
        self.assertFalse(quests.kill_progress(self.store, self.cid, 6546))
        for _ in range(20):
            self.collect_mandarin()
        self.assertEqual(self.inv.bag_pieces().get(ny.MANDARIN), 20)
        self.finish(185, 6538, 19511)
        self.assertNotIn(ny.MANDARIN, self.inv.bag_pieces())
        import ny27_quests
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        self.assertFalse(ny27_quests.rescued(self.store, peer))
        self.assertEqual(tuple(quests.QUESTS[19523].need_account), (19511,))
        self.assertTrue(quests.QUESTS[19523].account_prerequisites_met(self.store, peer))
        self.assertFalse(quests.QUESTS[19520].need_account)
        self.assertFalse(ny27_quests.ledger.boxes(self.store, self.cid))
        self.assertFalse(ny27_quests.available(self.s, self.store, 19517))
        self.start(185, 2435, 19513)
        self.finish(185, 2435, 19513)
        self.assertFalse(ny27_quests.available(self.s, self.store, 19513))
        self.assertEqual([r['type_id'] for r in self.inv.rows()],
                         [60118, 60124, 60125, 60100, 60100, 60106, 60106])
        self.start(1448, 6539, 19523)
        self.finish(1448, 6539, 19523)
        self.assertEqual(sum(r['type_id'] == 60118 for r in self.inv.rows()), 4)

    def test_oasis(self):
        import travel
        import world
        import ny27_quests
        oasis = world.location(1448)
        self.assertFalse(oasis.war)
        self.assertTrue(travel.no_map(1448))
        self.assertTrue(world.location(195).war)
        for loc, home in [(41, 19521), (185, 19522)]:
            gx, gy = world.cell_of(loc)
            dest = travel.plan_quest_way(world.location(loc), 19520, gx, gy)
            self.assertEqual(dest.loc_id, 1448)
            self.s.loc, self.s.gx, self.s.gy = oasis, dest.gx, dest.gy
            self.now = ny.CLOSE
            self.assertTrue(ny27_quests.available(self.s, self.store, home))
            self.assertFalse(ny27_quests.available(self.s, self.store, 39043 - home))
            back = travel.plan_quest_way(oasis, home, dest.gx, dest.gy)
            self.assertEqual((back.loc_id, back.gx, back.gy), (loc, gx, gy))

    def test_gold_ticket_tiers(self):
        import ny27_rewards as rewards
        import quests
        tiers = [(0, 8, 309, 1333), (9, 10, 520, 2649), (11, 11, 521, 2650),
                 (12, 15, 722, 2651), (16, 16, 919, 2654), (17, 17, 920, 2655), (18, 20, 921, 3575)]
        for low, high, qid, tid in tiers:
            lottery = quests.get(qid)
            self.assertEqual(lottery.wants(), [(tid, 1)])
            city = {309: 102, 520: 187, 521: 187, 722: 103, 919: 446, 920: 446, 921: 446}[qid]
            self.assertIn(tid, items.stock_for(lottery.give[0], city))
            self.assertGreater(items.params_of(tid)['g_cost'], 0)
            for level in range(low, high+1):
                self.assertEqual(rewards.gold_ticket(level), tid)
                self.assertTrue(lottery.level <= level <= lottery.max_level)
        self.assertIsNone(rewards.gold_ticket(21))

    def test_ticket_limit_shared_by_heroes_not_bunker_or_afro(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        import ny27_store as ledger
        import storage
        db = self.store.db
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'TicketPeer', 0, '1')
        q = story.TICKET_EXCHANGE
        with storage.atomic(db):
            for day in range(25):
                ledger.grant_locked(db, aid, self.cid, f'day_{day}', 0)
                ledger.grant_locked(db, aid, peer, f'yaga_day_{day}', 0)
            for win in (5, 10, 15):
                ledger.grant_locked(db, aid, self.cid, f'bunker_snow_{win}', 0)
            rewards.spend_snow(self.store, peer, 18, 'ticket')
        self.start(41, story.SNOWMAN, q)
        self.finish(41, story.SNOWMAN, q)
        self.start(41, story.SNOWMAN, q)
        with storage.atomic(db):
            rewards.spend_snow(self.store, peer, 18, 'ticket')
        self.assertTrue(rewards.limit_reached(db, aid, 'ticket'))
        self.assertFalse(rewards.limit_reached(db, aid + 1, 'ticket'))
        self.assertFalse(story.available(self.s, self.store, q))
        before = self.inv.bag_pieces().copy()
        row, = self.store.quests(self.cid)
        for web in (False, True):
            self.frames.clear()
            with patch.object(self.s, 'via_gateway', web):
                self.s.cmd_q_co(dict(mob=1, q_id=row['q_id'], obj_idx=0))
            ack, = [p for c, p in self.frames if c == 'cmdAck']
            self.assertIn('исчерпан лимит обменов', str(ack.get('loot_error')))
            notices = [p['message'] for c, p in self.frames if c == 'medicineNotice']
            self.assertEqual(notices, [str(ack['loot_error'])] if web else [])
            self.assertEqual(self.inv.bag_pieces(), before)
            self.assertTrue(self.store.has_quest(self.cid, q))
        with self.assertRaises(ValueError), storage.atomic(db):
            rewards.spend_snow(self.store, self.cid, 18, 'ticket')
        self.assertEqual(rewards.balance(rewards.keys(db, aid, self.cid)), 36)
        self.start(41, story.SNOWMAN, story.AFRO_EXCHANGE)
        self.finish(41, story.SNOWMAN, story.AFRO_EXCHANGE)
        self.assertEqual(rewards.balance(rewards.keys(db, aid, self.cid)), 35)
        self.s.cmd_q_ca(dict(q_id=row['q_id']))
        self.assertFalse(self.store.has_quest(self.cid, q))
        self.assertEqual(rewards.balance(rewards.keys(db, aid, self.cid)), 35)

    def test_santa_name_and_book_buyer(self):
        import names
        import ny27_quests as story
        self.assertEqual(names.ALL[8200101], 'Злобный Санта')
        self.assertEqual(names.ALL[story.FROST], 'Дед Мороз')
        self.assertEqual(story.BOOK_NPCS[story.BOOK_AFRO], story.FROST)
        for loc in story.TREE_LOCATIONS:
            types = [t for _, _, t in story.SPAWNS[loc]]
            self.assertNotIn(4245, types)
            self.assertEqual(types.count(story.FROST), 1)

    def _snow_for_exchanges(self):
        import storage
        import ny27_store as ledger
        self.store.set_money(self.cid, self.s.char.afro, self.s.char.gold)
        with storage.atomic(self.store.db):
            aid = ledger.account(self.store.db, self.cid)
            for day in range(25):
                ledger.grant_locked(self.store.db, aid, self.cid, f'yaga_day_{day}', 10)
                ledger.grant_locked(self.store.db, aid, self.cid, f'day_{day}', 10)
        return aid

    def test_snow_supplies_are_personal_and_capped_per_account(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        import ny27_store as ledger
        import storage
        aid = self._snow_for_exchanges()
        peer, _ = self.store.create_character(aid, 'SnowPeer', 0, '1')
        with storage.atomic(self.store.db):
            for i in range(10):
                ledger.grant_locked(self.store.db, aid, peer, f'camp_toys:{i}', 10)
        for q, tid in [(story.TIME_EXCHANGE, 60139), (story.BAG_EXCHANGE, 60119)]:
            for n in range(3):
                self.start(41, story.SNOWMAN, q)
                with patch.object(self.inv, 'carry_limit', return_value=-1):
                    self.finish(41, story.SNOWMAN, q)
                self.assertEqual(self.inv.bag_pieces()[tid], n + 1)
            self.assertFalse(story.available(self.s, self.store, q))
            with self.assertRaises(ValueError), storage.atomic(self.store.db):
                rewards.spend_snow(self.store, peer, 10, story.SNOW_EXCHANGES[q])
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 80)
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, peer)), 20)

    def test_exchange_preload_respects_custom_quest_table(self):
        import ny27_quests as story
        import quests
        self.assertEqual(story.exchange_titles({}), {})
        q = story.TICKET_EXCHANGE
        titles = story.exchange_titles({q: quests.get(q)})
        self.assertEqual(set(titles), {story.exchange_name_id(q, n) for n in range(4)})

    def test_snowman_exchange_titles(self):
        import names
        import quests
        import ny27_quests as story
        self.visit(41, story.SNOWMAN)
        for q, limit in story.EXCHANGE_LIMITS.items():
            label = 'постоянный обмен' if limit is None else f'обмен {limit}/{limit}'
            self.s.cmd_q_status(dict(q_type=q))
            title = self.frames[-1][1]['name']
            self.assertEqual(names.ALL[title], f'{quests.get(q).name} ({label})')
            self.s.cmd_q_si(dict(q_type=q))
            self.assertEqual(self.frames[-1][1]['name'], title)
        aid = self._snow_for_exchanges()
        peer, _ = self.store.create_character(aid, 'SnowPeer', 0, '1')
        q = story.TIME_EXCHANGE
        for left in (2, 1, 0):
            self.start(41, story.SNOWMAN, q)
            self.finish(41, story.SNOWMAN, q)
            self.s.cmd_q_status(dict(q_type=q))
            status = self.frames[-1][1]
            self.assertEqual(status['status'], int(left > 0))
            self.assertTrue(names.ALL[status['name']].endswith(f'(обмен {left}/3)'))
            with patch.object(self.s, 'char_id', peer):
                self.assertEqual(story.quest_name_id(self.s, self.store, quests.get(q)), status['name'])
            if left:
                self.assertEqual(self.s._season_previews[q]['name'], status['name'])

    def test_snowman_zero_balance_offers_and_hand_in(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        for q, kind in story.SNOW_EXCHANGES.items():
            price, limit = rewards.EXCHANGES[kind]
            self.start(41, story.SNOWMAN, q)
            row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
            request = dict(mob=1, q_id=row['q_id'], obj_idx=0)
            before = self.inv.bag_pieces(), self.store.money(self.cid)
            for web in (False, True):
                self.frames.clear()
                with patch.object(self.s, 'via_gateway', web):
                    self.s.cmd_q_co(request)
                acks = [p for c, p in self.frames if c == 'cmdAck']
                self.assertEqual(len(acks), 1)
                self.assertIn(f'Нужно {price}, у тебя 0', str(acks[0].get('loot_error')), q)
                self.s.cmd_q_si(dict(q_type=q))
                self.assertEqual(self.frames[-1][1]['name'], story.exchange_name_id(q, limit))
                self.assertTrue(self.store.has_quest(self.cid, q))
                self.assertEqual((self.inv.bag_pieces(), self.store.money(self.cid)), before)
            self.s.cmd_q_ca(dict(q_id=row['q_id']))

    def test_snowman_exchange_returns_after_next_bunker_win(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        import ny27_store as ledger
        import storage
        self.visit(41, story.SNOWMAN)
        offers = (story.AFRO_EXCHANGE, story.ICE_EXCHANGE, story.FEAST_EXCHANGE)
        for day in (5, 6):
            with storage.atomic(self.store.db):
                ledger.grant(self.store.db, self.cid, f'bunker_snow_{day}', 10)
            rewards.restore_snow(self.store, self.cid)
            self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 2)
            self.assertTrue(all(story.available(self.s, self.store, q) for q in offers))
            self.start(41, story.SNOWMAN, story.FEAST_EXCHANGE)
            with patch.object(rewards, 'spendable_snow', wraps=rewards.spendable_snow) as balance:
                self.finish(41, story.SNOWMAN, story.FEAST_EXCHANGE)
                balance.assert_called_once()
            self.assertNotIn(ny.SNOWFLAKE, self.inv.bag_pieces())
            self.assertTrue(all(story.available(self.s, self.store, q) for q in offers))
            self.start(41, story.SNOWMAN, story.ICE_EXCHANGE)
            row = next(r for r in self.store.quests(self.cid) if r['type'] == story.ICE_EXCHANGE)
            before = self.inv.bag_pieces()
            self.s.cmd_q_co(dict(mob=1, q_id=row['q_id'], obj_idx=0))
            self.assertTrue(self.store.has_quest(self.cid, story.ICE_EXCHANGE))
            self.assertEqual(self.inv.bag_pieces(), before)
            self.assertTrue(any('Нужно 2, у тебя 0' in str(p.get('loot_error')) for c, p in self.frames if c == 'cmdAck'), self.frames[-4:])
            with storage.atomic(self.store.db):
                ledger.grant(self.store.db, self.cid, f'day_{day}', 10)
            rewards.restore_snow(self.store, self.cid)
            self.finish(41, story.SNOWMAN, story.ICE_EXCHANGE)
            self.assertEqual(self.inv.bag_pieces()[60133], (day - 4) * 5)

    def test_repeat_snow_food_above_shop_quota(self):
        import ny27_quests as story
        import ny27_store as ledger
        import time
        aid = self._snow_for_exchanges()
        day = ledger.day_of(time.time())
        for tid in (60133, 60100, 60106):
            dose = ny.DOSES[tid]
            self.store.db.execute('INSERT INTO ny27_sales(account_id,day,stat,type_id,char_id,quantity)'
                                  ' VALUES(?,?,?,?,?,?)', (aid, day, dose.sale_key, tid, self.cid, dose.daily))
        for level, rank in [(8, 0), (9, 1), (13, 2), (17, 3)]:
            with patch.object(self.s, 'skill_level', return_value=level):
                for q in (story.ICE_EXCHANGE, story.FEAST_EXCHANGE):
                    self.start(41, story.SNOWMAN, q)
                    self.finish(41, story.SNOWMAN, q)
            bag = self.inv.bag_pieces()
            self.assertEqual((bag[60100], bag[60106]), (2 * (rank + 1),) * 2)
            self.assertEqual(bag[60133], 5 * (rank + 1))
            self.assertEqual(bag[ny.SNOWFLAKE], 125 - 4 * (rank + 1))

        self.assertEqual(self.store.db.execute('SELECT SUM(quantity) AS total FROM ny27_sales WHERE account_id=?',
                                               (aid,)).fetchone()['total'], 16)

    def test_silver_residence_exchange(self):
        import residence
        import ny27_quests as story
        import ny27_rewards as rewards
        aid = self._snow_for_exchanges()
        before = self.store.money(self.cid)
        q = story.REGISTRATION_EXCHANGE
        self.start(41, story.SNOWMAN, q)
        self.finish(41, story.SNOWMAN, q)
        self.assertEqual(self.store.money(self.cid), before)
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 95)
        ch = self.s.char
        self.assertEqual((ch.premium, ch.premium_until), (residence.REGISTRATION, self.now + 30 * 86400))
        self.assertTrue(rewards.limit_reached(self.store.db, aid, 'winter_registration'))
        self.assertTrue(story.available(self.s, self.store, story.PERMIT_EXCHANGE))
        self.now += 31 * 86400
        self.assertFalse(story.available(self.s, self.store, q))

    def test_old_snow_receipts_keep_their_prices(self):
        import ny27_rewards as rewards
        import ny27_certificate as cert
        import ny27_store as ledger
        import storage
        aid = self._snow_for_exchanges()
        with storage.atomic(self.store.db):
            for key in ('ticket:1:0', 'winter_permit:1:0', cert.LEGACY_FREE):
                ledger.grant_locked(self.store.db, aid, self.cid, key, 0)
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 10)
        self.assertEqual(rewards.remaining_exchanges(self.store.db, aid, 'ticket'), 2)
        self.assertFalse(cert.exchange_open(self.store, self.cid, aid))
        self.assertEqual(cert.pending(self.store, self.cid), 1)

    def test_snow_permit_registration_warning_and_replay(self):
        import residence
        import ny27_quests as story
        import ny27_rewards as rewards
        aid = self._snow_for_exchanges()
        q = story.PERMIT_EXCHANGE
        ch = self.s.char
        ch.premium, ch.premium_until = residence.REGISTRATION, self.now + 86400
        ch.save(self.store)
        before = self.store.money(self.cid)
        self.start(41, story.SNOWMAN, q)
        row, = self.store.quests(self.cid)
        request = dict(q_id=row['q_id'], mob=1, obj_idx=0, residence_from=ch.premium_until)
        with patch('server.time.monotonic', return_value=10) as clock:
            self.s.cmd_q_co(request)
            self.s.cmd_q_co(request)
            self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 125)
            self.assertEqual(ch.premium, residence.REGISTRATION)
            clock.return_value = 72
            self.s.cmd_q_co(request)
            self.assertEqual(ch.premium, residence.REGISTRATION)
            clock.return_value = 74
            self.s.cmd_q_co(request)
            self.s.cmd_q_co(request)
        self.assertEqual(self.store.money(self.cid), before)
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 50)
        self.assertEqual((ch.premium, ch.premium_until), (residence.PERMIT, self.now + 30 * 86400))
        self.assertEqual(self.store.character(self.cid)['premium_until'], ch.premium_until)
        self.assertTrue(rewards.limit_reached(self.store.db, aid, 'winter_permit'))
        self.now += 31 * 86400
        self.assertFalse(story.available(self.s, self.store, q))

    def test_snow_permit_rollback_and_active_permit(self):
        import residence
        import ny27_quests as story
        self._snow_for_exchanges()
        q = story.PERMIT_EXCHANGE
        self.start(41, story.SNOWMAN, q)
        row, = self.store.quests(self.cid)
        request = dict(q_id=row['q_id'], mob=1, obj_idx=0)
        with patch.object(residence, 'grant', side_effect=ValueError('rollback')) as grant:
            self.s.cmd_q_co(request)
            grant.assert_called_once()
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 125)
        self.assertTrue(self.store.has_quest(self.cid, q))
        self.s.char.premium, self.s.char.premium_until = residence.PERMIT, self.now+86400
        self.s.char.save(self.store)
        self.s.cmd_q_co(request)
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 125)
        self.now += 86401
        self.s.cmd_q_co(request)
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 50)

    def test_snow_ticket_exchange(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        import ny27_store as ledger
        import storage
        q = story.TICKET_EXCHANGE
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'TicketPeer', 0, '1')
        self.visit(41, story.SNOWMAN)
        with storage.atomic(self.store.db):
            for day in range(7):
                ledger.grant_locked(self.store.db, aid, self.cid, f'day_{day}', 0)
            ledger.grant_locked(self.store.db, aid, peer, 'day_30', 0)
        self.assertTrue(story.available(self.s, self.store, q))
        with storage.atomic(self.store.db):
            for day in range(7, 21):
                ledger.grant_locked(self.store.db, aid, self.cid, f'day_{day}', 0)
        self.start(41, story.SNOWMAN, q)
        row, = self.store.quests(self.cid)
        req = dict(mob=1, q_id=row['q_id'], obj_idx=0)
        self.s.cmd_q_co(dict(req, obj_idx=1))
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 42})
        with patch.object(self.inv, 'give_pieces', side_effect=RuntimeError('test interrupted exchange')) as issue:
            self.s.cmd_q_co(req)
            issue.assert_called_once_with(2649, 1)
        self.assertTrue(self.store.has_quest(self.cid, q))
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, self.cid)), 42)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 42})
        with patch.object(self.s, 'skill_level', return_value=18), patch.object(self.inv, 'carry_limit', return_value=-1):
            self.s.cmd_q_co(req)
            self.s.cmd_q_co(req)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 22, 3575: 1})
        self.start(185, story.SNOWMAN, q)
        with patch.object(self.s, 'skill_level', return_value=17):
            self.finish(185, story.SNOWMAN, q)
        rewards.restore_snow(self.store, self.cid)
        self.assertEqual(self.inv.bag_pieces(), {3575: 1, 2655: 1, ny.SNOWFLAKE: 2})
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, peer)), 2)
        self.assertTrue(story.available(self.s, self.store, q))

        with storage.atomic(self.store.db):
            for day in range(9):
                ledger.grant_locked(self.store.db, aid, self.cid, f'bunker_snow_{day}', 0)
        self.start(41, story.SNOWMAN, q)
        self.finish(41, story.SNOWMAN, q)
        self.assertNotIn(ny.SNOWFLAKE, self.inv.bag_pieces())
        self.assertFalse(story.available(self.s, self.store, q))
        self.assertEqual(rewards.remaining_exchanges(self.store.db, aid, 'ticket'), 0)

    def test_season_does_not_consume_daily_quota(self):
        import ny27_quests as story
        import ny27_store as ledger
        import quests
        import server
        for tid in story.TYPES:
            self.assertFalse(self.s.counts_daily(quests.get(tid)), tid)
        regular = next(t for t in quests.repeatable_types() if self.s.counts_daily(quests.get(t)))
        import storage
        with storage.atomic(self.store.db):
            ledger.grant(self.store.db, self.cid, 'day_0', 10)
        before = self.s.char.afro
        self.start(41, story.SNOWMAN, story.AFRO_EXCHANGE)
        self.finish(41, story.SNOWMAN, story.AFRO_EXCHANGE)
        self.assertEqual(self.s.daily_available(), server.DAILY_MAX)
        for _ in range(server.DAILY_MAX):
            self.store.finish_quest(0, self.cid, regular, when=self.now)
        self.assertEqual(self.s.daily_available(), 0)
        self.start(41, story.SNOWMAN, story.AFRO_EXCHANGE)
        self.finish(41, story.SNOWMAN, story.AFRO_EXCHANGE)
        self.assertEqual(self.s.char.afro, before + 5000)
        self.assertEqual(self.s.daily_available(), 0)

    def test_snow_afro_repeat_and_shared_balance(self):
        import ny27_quests as story
        import ny27_rewards as rewards
        import ny27_store as ledger
        import storage
        q = story.AFRO_EXCHANGE
        with storage.atomic(self.store.db):
            for day in range(8):
                ledger.grant(self.store.db, self.cid, f'day_{day}', 10)
        before = self.s.char.afro
        self.start(41, story.SNOWMAN, story.TICKET_EXCHANGE)
        ticket, = self.store.quests(self.cid)
        for expected in (15, 14):
            self.start(41, story.SNOWMAN, q)
            row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
            self.finish(41, story.SNOWMAN, q)
            self.s.cmd_q_co(dict(mob=1, q_id=row['q_id'], obj_idx=0))
            self.assertEqual(self.s.char.afro, before + 2500 * (16 - expected))
            self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: expected})
        self.s.cmd_q_co(dict(mob=1, q_id=ticket['q_id'], obj_idx=0))
        rewards.restore_snow(self.store, self.cid)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 14})
        self.assertEqual(self.store.character(self.cid)['afro'], before + 5000)
        self.start(41, story.SNOWMAN, q)
        self.now = ny.CLOSE
        self.assertFalse(story.available(self.s, self.store, q))

    def test_season_uses_injectors_and_plain_chocolate(self):
        import names
        import ny27_quests as story
        import quests
        self.assertEqual(ny.DOSES[60114].stat, 'int')
        self.assertEqual(items.params_of(6075)['use_count'], 1)
        for reward in (quests.get(story.BANANAS).rew_also, story.YAGA_FIFTH):
            self.assertEqual(dict(reward)[6075], 4)
        for q in story.TYPES:
            self.assertNotIn('дракон', ' '.join(quests.get(q).texts).lower())
        for tid in ny.PERSONAL:
            self.assertNotIn('дракон', names.text(items.STRING_ID_OFFSET + tid).lower())

    def test_masquerade_bundle_by_level(self):
        import ny27_quests as story
        fixed = {60112, 60113, 60114, 60118, 60119, 60124, 60125,
                 60130, 60131, 60132, 60133, 60139}
        for level, rank in ((1, 0), (8, 0), (9, 1), (12, 1), (13, 2), (16, 2), (17, 3), (20, 3)):
            prize = story.masquerade_reward(level)
            self.assertEqual(len(prize), 14)
            self.assertEqual(dict(prize), dict.fromkeys(fixed | {60100, 60106}, 1))
            self.assertTrue(set(dict(prize)) <= ny.PERSONAL.intersection(ny.DOSES))

    def test_masquerade_personal_bank_round_trips(self):
        import bank_storage
        import barter
        import gold_trade
        import inventory
        import mail
        import ny27_quests as story
        types = {tid for level in (6, 9, 13, 17) for tid, _ in story.masquerade_reward(level)}
        with patch.object(self.inv, 'npc_reachable', return_value=True):
            for tid in sorted(types):
                with self.subTest(tid=tid):
                    self.assertFalse(barter.tradable(tid))
                    self.assertFalse(mail.postable(tid))
                    self.assertFalse(gold_trade.auctionable(tid))
                    self.assertFalse(gold_trade.transferable(tid))
                    row = self.inv.create(tid, 1)
                    oid = inventory.oid_of(row)
                    for legacy in (False, True):
                        for putting, slot in ((True, inventory.BANK), (False, inventory.BAG)):
                            if legacy:
                                self.inv.bank_legacy_transfer(dict(obj=oid), putting)
                            else:
                                bank_storage.transfer(self.inv, oid, 1, 1, putting)
                            saved = self.store.item(row['uniq'])
                            self.assertEqual((saved['slot'], saved['char_id'], saved['count']),
                                             (slot, self.cid, 1))

    def test_daily_camp_toys(self):
        import ny27_quests as story
        q, npc = story.CAMP_TOYS, story.TOY_CHILD
        self.visit(36, npc)
        self.assertFalse(story.available(self.s, self.store, q))
        self.store.finish_quest(-1, self.cid, 19506)
        self.start(36, npc, q)
        row, = self.store.quests(self.cid)
        req = dict(mob=1, q_id=row['q_id'], obj_idx=0)
        self.inv.give_pieces(3156, 2)
        before = self.s.char.afro
        self.s.cmd_q_co(req)
        self.assertEqual(self.inv.bag_pieces()[3156], 2)
        self.assertEqual(self.s.char.afro, before)
        self.inv.create(3157)
        self.s.cmd_q_ca(req)
        self.assertNotIn(3157, self.inv.bag_pieces())
        self.start(36, npc, q)
        self.inv.create(3156)
        self.inv.create(3157)
        req['q_id'] = self.store.quests(self.cid)[0]['q_id']
        with patch.object(self.store, 'finish_quest', side_effect=RuntimeError('test rollback')):
            self.s.cmd_q_co(req)
        self.assertEqual(self.inv.bag_pieces()[3157], 1)
        self.assertNotIn(ny.SNOWFLAKE, self.inv.bag_pieces())
        self.assertTrue(story.available(self.s, self.store, q))
        with patch.object(self.inv, 'carry_limit', return_value=-1):
            self.s.cmd_q_co(req)
        self.s.cmd_q_co(req)
        self.assertFalse(self.store.has_quest(self.cid, q), self.frames)
        bag = self.inv.bag_pieces()
        self.assertEqual(bag[3156], 1)
        self.assertNotIn(3157, bag)
        self.assertEqual(bag[ny.SNOWFLAKE], 2)
        self.assertEqual(self.s.char.afro, before + 10000)
        self.assertFalse(story.available(self.s, self.store, q))
        from types import SimpleNamespace
        import storage
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'ToyPeer', 0, '1')
        self.store.finish_quest(-1, peer, 19510)
        other = SimpleNamespace(char_id=peer, account={'id': aid}, loc=self.s.loc)
        self.now = ny.OPEN + 86399
        self.assertFalse(story.available(other, self.store, q))
        with self.assertRaises(ValueError), storage.atomic(self.store.db):
            story.finish(self.store, peer, q, 10, [])
        self.now += 1
        self.assertTrue(story.available(other, self.store, q))
        self.assertTrue(story.available(self.s, self.store, q))
        self.inv.create(3157)
        self.start(36, npc, q)
        self.finish(36, npc, q)
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], 4)
        self.assertEqual(self.s.char.afro, before + 20000)
        self.now = ny.CLOSE
        self.assertFalse(story.available(self.s, self.store, q))

    def test_masquerade_requires_all_six(self):
        import ny27_quests as story
        import quests
        import inventory
        q = story.MASQUERADE
        quest = quests.get(q)
        self.visit(41, story.MASK_BOY)
        with patch.dict(ny.os.environ, LAVA_NY27_COSTUMES='0'):
            self.assertFalse(story.available(self.s, self.store, q))
        self.enterContext(patch.dict(ny.os.environ, LAVA_NY27_COSTUMES='1'))
        self.start(41, story.MASK_BOY, q)
        row, = self.store.quests(self.cid)
        req = dict(mob=1, q_id=row['q_id'], obj_idx=0)
        masks = list(range(3085, 3091))
        for missing in masks:
            have = {t: 2 for t in masks if t != missing}
            self.assertFalse(quest.is_complete(quest.bag_progress(have)))
        for tid in masks[:-1] + [3085]:
            self.inv.create(tid, 1)
        sixth = self.inv.create(3090, 1)
        self.store.update_item(sixth['uniq'], slot=inventory.HEAD)
        self.s.cmd_q_co(req)
        self.assertTrue(self.store.has_quest(self.cid, q))
        self.assertEqual(self.inv.bag_pieces()[3085], 2)
        self.store.update_item(sixth['uniq'], slot=inventory.BAG)
        with patch.object(self.inv, 'carry_limit', return_value=-1):
            self.finish(41, story.MASK_BOY, q)
        self.s.cmd_q_co(req)
        before = self.inv.bag_pieces()
        self.assertEqual(before, {3085: 1, ny.FESTIVE_BUNDLE: 1})
        self.assertFalse(story.available(self.s, self.store, q))

    def test_snow_certificate_saved_before_first_specialization(self):
        import ny27_certificate as cert
        import ny27_quests as story
        import ny27_store as ledger
        import storage
        aid = self.store.character(self.cid)['account_id']
        self.assertEqual(self.s.char.specs_learned(), 0)
        self.assertEqual(cert.eligibility(self.store, self.cid, aid, cert.KEY), cert.FIRST)
        with storage.atomic(self.store.db):
            for day in range(25):
                ledger.grant_locked(self.store.db, aid, self.cid, f'yaga_day_{day}', 0)
        self.start(41, story.SNOWMAN, story.CERT_EXCHANGE)
        self.finish(41, story.SNOWMAN, story.CERT_EXCHANGE)
        coupon, = self.store.items_of(self.cid, type_id=ny.CERTIFICATE)
        serial = coupon['uniq']
        self.assertEqual(cert.use(self.s, [], serial=serial), cert.FIRST)
        self.assertIsNotNone(self.store.item(serial))
        self.assertTrue(cert.exchanged(self.store.db, aid))
        self.store.save_spec_slots(self.cid, 4)
        self.now = ny.EXPIRY + 1
        self.assertIn('место №5', cert.use(self.s, [], serial=serial))
        self.assertIsNone(self.store.item(serial))

    def test_snow_certificate_exchange(self):
        import ny27_certificate as cert
        import ny27_quests as story
        import ny27_rewards as rewards
        import ny27_store as ledger
        import storage
        q = story.CERT_EXCHANGE
        self.visit(41, story.SNOWMAN)
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'SnowPeer', 0, '1')
        ch = self.s.char
        ch.spec[:4] = [[0, 0, 1250] for _ in range(4)]
        ch.spec_slots, ch._spec_slots_dirty = 4, True
        ch.save(self.store)
        with storage.atomic(self.store.db):
            for day in range(22):
                ledger.grant_locked(self.store.db, aid, self.cid, f'day_{day}', 0)
            for day in range(2):
                ledger.grant_locked(self.store.db, aid, self.cid, f'bunker_snow_{day}', 0)
            ledger.grant_locked(self.store.db, aid, peer, 'day_22', 0)
        self.assertTrue(story.available(self.s, self.store, q))
        self.assertIn('Нужно 75, у тебя 48', cert.exchange_error(self.store, self.cid, aid))
        with storage.atomic(self.store.db):
            for day in range(9):
                ledger.grant_locked(self.store.db, aid, self.cid, f'yaga_day_{day}', 0)
        self.assertTrue(story.available(self.s, self.store, q))
        import quests
        offers = set(story.SNOW_EXCHANGES) | {story.CERT_EXCHANGE}
        self.assertEqual(len(offers), 9)
        from types import SimpleNamespace
        state = SimpleNamespace()
        with patch.object(rewards, 'keys', wraps=rewards.keys) as reads:
            for offer in story.SNOW_EXCHANGES:
                self.assertTrue(story.available(self.s, self.store, offer, state))
            self.assertTrue(story.available(self.s, self.store, story.AFRO_EXCHANGE))
            reads.assert_not_called()
        self.assertEqual({i for i in quests.given_by(story.SNOWMAN)
                          if i in offers and story.available(self.s, self.store, i)}, offers)
        self.start(41, story.SNOWMAN, q)
        self.visit(41, story.SNOWMAN)
        row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
        request = dict(mob=1, q_id=row['q_id'], obj_idx=0)
        with patch.object(self.store, 'spec_slots', return_value=12):
            self.s.cmd_q_co(request)
            self.assertFalse(any(c == 'medicineNotice' for c, _ in self.frames))
            start = len(self.frames)
            with patch.object(self.s, 'via_gateway', True, create=True):
                self.s.cmd_q_co(request)
            self.assertEqual([p['res'] for c, p in self.frames[start:] if c == 'cmdAck'], [4])
            notices = [p['message'] for c, p in self.frames if c == 'medicineNotice']
            self.assertEqual(notices, [cert.FULL + ' ' + cert.OTHER])
        self.assertTrue(self.store.has_quest(self.cid, q))
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, self.cid)), 75)
        self.assertFalse(ledger.claimed(self.store.db, aid, cert.FREE))
        self.assertTrue(any(cert.OTHER in str(p.get('loot_error', '')) for cmd, p in self.frames if cmd == 'cmdAck'), self.frames[-4:])
        with (patch.object(self.inv, 'carry_limit', return_value=-1),
              patch.object(rewards, 'spendable_snow', wraps=rewards.spendable_snow) as balance):
            self.s.cmd_q_co(request)
            balance.assert_called_once()
        self.assertFalse(self.store.has_quest(self.cid, q))
        self.s.cmd_q_co(request)
        self.assertEqual(len(self.store.items_of(self.cid, type_id=ny.CERTIFICATE)), 1)
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, self.cid)), 0)
        self.assertNotIn(ny.SNOWFLAKE, self.inv.bag_pieces())
        self.assertEqual(self.store.items_of(peer, type_id=ny.SNOWFLAKE)[0]['count'], 2)
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid, peer)), 2)
        self.assertFalse(story.available(self.s, self.store, q))
        self.assertIn('уже обменял', cert.exchange_error(self.store, peer, aid))

    def test_children_before_rescue(self):
        self._complete_both_stories(False)

    def test_rescue_before_children(self):
        self._complete_both_stories(True)

    def _complete_both_stories(self, rescue_first):
        import quests
        def rescue():
            self.start(41, 6538, 19511)
            for _ in range(20):
                self.collect_mandarin()
            self.finish(41, 6538, 19511)

        if rescue_first:
            rescue()
        for q, a, b in [(19500, 6538, 6540), (19502, 6540, 426), (19507, 426, 423),
                        (19508, 423, 6547), (19509, 6547, 425), (19510, 425, 426)]:
            self.start(41 if a in (6538, 6540, 425) else 36, a, q)
            self.finish(41 if b in (6540, 425) else 36, b, q)
        if not rescue_first:
            rescue()
        self.assertTrue(self.store.quest_done(self.cid, 19510))
        self.assertTrue(self.store.quest_done(self.cid, 19511))
        self.assertCountEqual([r['type_id'] for r in self.inv.rows()],
                              [60118, 60124, 60125] * 2 + [items.FROST_HAT, ny.FESTIVE_BUNDLE])

    def test_children_and_rescue_in_parallel(self):
        import quests
        self.start(41, 6538, 19500)
        self.start(41, 6538, 19511)
        for _ in range(7):
            self.collect_mandarin()
        self.finish(41, 6540, 19500)
        self.start(41, 6540, 19501)
        self.finish(36, 1977, 19501)
        self.start(36, 1977, 19503)
        for _ in range(13):
            self.collect_mandarin()
        self.finish(41, 6538, 19511)
        self.assertTrue(self.store.has_quest(self.cid, 19503))
        self.finish(36, 423, 19503)
        for q, a, b in [(19504, 423, 6547), (19505, 6547, 425), (19506, 425, 1977)]:
            self.start(41 if a == 425 else 36, a, q)
            self.finish(41 if b == 425 else 36, b, q)
        self.assertTrue(self.store.quest_done(self.cid, 19506))
        self.assertTrue(self.store.quest_done(self.cid, 19511))
        self.assertCountEqual([r['type_id'] for r in self.inv.rows()],
                              [60118, 60124, 60125] * 2 + [items.FROST_HAT, ny.FESTIVE_BUNDLE])

    def test_named_box_gives_one_bundle_and_unlocks_letters(self):
        import ny27_quests as story
        import quests
        intro = quests.get(story.INTRO)
        self.assertEqual(intro.rew_obj, [ny.FESTIVE_BUNDLE])
        self.assertFalse(intro.has_fee)
        before = self.store.money(self.cid)
        self.start(story.NUBIA_MARKET, story.TREE, story.INTRO)
        self.assertEqual(self.inv.bag_pieces(), {60122: 1})
        self.finish(41, story.SNOWMAN, story.INTRO)
        self.assertTrue(self.store.quest_done(self.cid, story.INTRO))
        self.assertEqual(self.store.money(self.cid), before)
        self.assertEqual(self.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1})
        for letter in story.LETTERS:
            self.start(41, story.SNOWMAN, letter)
            tid = {19501: 60136, 19502: 60137}[letter]
            self.assertEqual(self.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1, tid: 1})
            self.assertEqual([p['status'] for c, p in self.frames if c == 'ss_obj_status'], [1])
            self.assertEqual([p['status'] for c, p in self.frames if c == 'q_status'], [0])
            row, = self.store.quests(self.cid)
            self.frames.clear()
            self.s.cmd_q_ca(dict(q_id=row['q_id']))
            self.assertEqual([p['status'] for c, p in self.frames if c == 'ss_obj_status'], [0])
            self.assertEqual([p['status'] for c, p in self.frames if c == 'q_status'], [1, 1])
            self.assertEqual(self.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1})

    def test_existing_letter_restored_once_and_consumed(self):
        import ny27_quests as story
        self.store.finish_quest(-1, self.cid, story.INTRO)
        self.store.take_quest(self.cid, 19502, {}, True)
        for _ in range(2):
            story.restore_quest_items(self.inv, self.store, self.cid)
            self.assertEqual(self.inv.bag_pieces(), {60137: 1})
        self.finish(36, 426, 19502)
        story.restore_quest_items(self.inv, self.store, self.cid)
        self.assertEqual(self.inv.bag_pieces(), {})

    def test_letter_choice_until_delivery(self):
        import quests
        self.store.finish_quest(-1, self.cid, 19500)
        self.start(41, 6540, 19501)
        self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(6540).index(19502)))
        row, = self.store.quests(self.cid)
        self.assertEqual(row['type'], 19501)
        self.s.cmd_q_ca(dict(q_id=row['q_id']))
        self.start(41, 6540, 19502)
        self.finish(36, 426, 19502)
        self.visit(41, 6540)
        self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(6540).index(19501)))
        self.assertFalse(self.store.quests(self.cid))
        self.assertFalse(self.inv.bag_pieces())

    def test_restore_furthest_children_route(self):
        import ny27_quests as story
        for q in (19500, 19501, 19502, 19507):
            self.store.finish_quest(-1, self.cid, q)
        for q in (19503, 19508):
            self.store.take_quest(self.cid, q, {}, True)
        self.inv.create(60123)
        for _ in range(2):
            story.restore_quest_items(self.inv, self.store, self.cid)
            self.assertEqual(self.inv.bag_pieces(), {60123: 1})
            self.assertEqual([r['type'] for r in self.store.quests(self.cid)], [19508])
            self.assertFalse(story.available(self.s, self.store, 19503))

    def test_festive_status_query_budget(self):
        import ny27_quests as story
        self.s.account = {'id': self.s.active['account_id']}
        db = self.store.db
        for loc, npc, types, budget in (
                (41, story.SNOWMAN, story.EXCHANGE_LIMITS, 2),
                (1450, story.YAGA, story.YAGA_QUESTS, 2),
                (36, 423, (*story.CHILDREN, story.CAMP_TOYS), 1),
                (ny.SNOW_MAIDEN_OASIS, story.SNEGUROCHKA, story.BUNKER_BONUSES, 2),
                (1450, story.YAGA, story.YAGA_QUESTS, 3)):
            if budget == 3:
                for q in story.YAGA_OPEN:
                    self.store.finish_quest(-1, self.cid, q)
            self.visit(loc, npc)
            self.s._quest_status_snapshot = None
            with patch.object(db, 'execute', wraps=db.execute) as calls:
                for limit in (budget, 0):
                    for q in types:
                        self.s.cmd_q_status(dict(q_type=q))
                        if npc == story.SNOWMAN:
                            self.s.cmd_q_si(dict(q_type=q))
                    self.assertLessEqual(calls.call_count, limit, npc)
                    calls.reset_mock()

    def test_children(self):
        for q, a, b in [(19500, 6538, 6540), (19501, 6540, 1977), (19503, 1977, 423),
                        (19504, 423, 6547), (19505, 6547, 425), (19506, 425, 1977)]:
            self.start(41 if a in (6538, 6540, 425) else 36, a, q)
            if q == 19506:
                row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
                request = dict(mob=1, q_id=row['q_id'], obj_idx=0)
            with patch.object(self.inv, 'carry_limit', return_value=-1):
                self.finish(41 if b in (6540, 425) else 36, b, q)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [ny.FESTIVE_BUNDLE, 60118, 60124, 60125, items.FROST_HAT])
        import barter
        import inventory
        import ny27_quests
        import ny27_rewards
        for ending in (19506, 19510):
            self.assertFalse(ny27_quests.available(self.s, self.store, ending))
        self.s.cmd_q_co(request)
        self.assertEqual(len(self.store.items_of(self.cid, type_id=items.FROST_HAT)), 1)
        self.assertFalse(barter.tradable(items.FROST_HAT))
        self.assertTrue(items.npc_buyback_forbidden(items.FROST_HAT))
        for loc, seller in ny27_quests.OUTFIT_SELLERS.items():
            self.assertNotIn(items.FROST_HAT, items.stock_for(seller, loc))
        self.now = ny.EXPIRY + 86400
        hat, = self.store.items_of(self.cid, type_id=items.FROST_HAT)
        self.assertEqual(items.params_of(items.FROST_HAT)['armor_class'], 0)
        self.assertEqual(items.params_of(items.FROST_HAT)['set_type'], 0)
        self.assertFalse(ny27_rewards.style(self.store, self.cid))
        self.inv.trade = None
        self.inv.ss_move({'obj': inventory.oid_of(hat), 'from': inventory.BAG, 'to': inventory.HEAD})
        self.assertEqual(ny27_rewards.style(self.store, self.cid), 'moroz_hat')


    def test_alternative_children(self):
        import ny27_store
        import storage
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'StoryPeer', 0, '1')
        self.store.finish_quest(-1, peer, 19506)
        with storage.atomic(self.store.db):
            ny27_store.grant(self.store.db, peer, 'moroz_hat', 10)
        self.assertTrue(self.store.account_quest_claimed(self.cid, (19506, 19510)))
        for q, a, b in [(19500, 6538, 6540), (19502, 6540, 426), (19507, 426, 423),
                        (19508, 423, 6547), (19509, 6547, 425), (19510, 425, 426)]:
            self.start(41 if a in (6538, 6540, 425) else 36, a, q)
            self.finish(41 if b in (6540, 425) else 36, b, q)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [ny.FESTIVE_BUNDLE, 60118, 60124, 60125, items.FROST_HAT])
        self.assertTrue(self.store.quest_done(self.cid, 19510))
        self.assertFalse(ny27_store.boxes(self.store, self.cid))

    def test_routes_from_entry(self):
        import ny27_quests as story
        import progression
        import rooms
        import world
        locations = rooms.Rooms(world.mob_types())
        for loc_id, expected in ((36, {1977, 423, 426, 6547}), (41, {425, 6538, 6540, 2435, story.MASK_BOY}),
                                 (185, {6538, 6540, 2435}), (1448, {6539})):
            room = locations.get(loc_id)
            loc = room.loc
            positions = [(npc.type_id, npc.cell) for npc in room.npcs.values()]
            positions.extend((t, y * loc.width + x) for x, y, t in story.SPAWNS.get(loc_id, ()))
            blocked = set(loc.obstacles) | {cell for _, cell in positions}
            seen = {loc.entry_cell()}
            stack = list(seen)
            while stack:
                for cell in progression.hex_neighbours(stack.pop(), loc.width, loc.height):
                    if cell not in seen and cell not in blocked:
                        seen.add(cell)
                        stack.append(cell)
            reached = {t for t, pos in positions if t in expected and any(
                n in seen for n in progression.hex_neighbours(pos, loc.width, loc.height))}
            self.assertEqual(reached, expected, loc_id)

    def test_yaga_spawns_and_season_close(self):
        import events
        import combat
        import ny27_quests as story
        import rooms
        import world
        for loc_id, placements in story.YAGA_SPAWNS.items():
            self.now = ny.OPEN
            room = rooms.Rooms(world.mob_types()).get(loc_id)
            rc = combat.room_combat(room, self.store)
            with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
                events.keep(rc)
                events.keep(rc)
                seasonal = {tid for _, _, tid in placements}
                self.assertCountEqual([(n.cell, n.type_id) for n in room.npcs.values() if n.type_id in seasonal],
                                      [(y * room.loc.width + x, tid) for x, y, tid in placements])
                self.now = ny.CLOSE
                events.keep(rc)
                self.assertFalse(any(n.type_id in seasonal for n in room.npcs.values()))

    def test_yaga_preserves_existing_and_full_navigator(self):
        import ny27_quests as story
        import travel
        self.store.insert_mark(self.cid, *story.YAGA_CELL, 'Моя отметка', '')
        story.mark_hut(self.store, self.cid)
        self.assertEqual([m['title'] for m in self.store.marks(self.cid)], ['Моя отметка'])
        self.store.remove_mark(self.cid, 0)
        for i in range(travel.MARKS_MAX):
            self.store.insert_mark(self.cid, 5965, 1700 + i, str(i), '')
        before = self.store.marks(self.cid)
        story.mark_hut(self.store, self.cid)
        self.assertEqual(self.store.marks(self.cid), before)

    def test_yaga_stale_mark_and_personal_marks(self):
        import ny27_quests as story
        self.store.insert_mark(self.cid, *story.YAGA_MARK)
        self.store.insert_mark(self.cid, *story.YAGA_CELL, 'Моя отметка', '')
        self.store.insert_mark(self.cid, 5968, 1726, 'Соседняя', '')
        self.s.gx, self.s.gy = story.YAGA_CELL
        self.s.send_marks()
        self.assertEqual([(m['idx'], m['title']) for m in self.store.marks(self.cid)],
                         [(0, 'Моя отметка'), (1, 'Соседняя')])

    def test_yaga_key_collection_and_expiry(self):
        self.enterContext(patch('ny27_quests.randbelow', return_value=0))
        import bank_storage
        import combat
        import inventory
        import ny27_quests as story
        import ny27_rewards
        from types import SimpleNamespace
        self.enterContext(patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'))
        fighter = SimpleNamespace(sess=self.s, store=self.store, character=self.s.character)
        for q in (story.RESCUE, 19517, story.YAGA_STORY, story.YAGA_TRACK):
            self.store.finish_quest(-1, self.cid, q)
        self.start(185, story.FROST, story.BANANAS)
        self.start(story.YAGA_HUT, story.ANTELOPE, story.YAGA_KEYS)
        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='0'):
            collect_drop(fighter, eligible=True)
        self.assertNotIn(ny.YAGA_KEY, self.inv.bag_pieces())
        for _ in range(6):
            collect_drop(fighter, eligible=True)
        with patch.object(story, 'randbelow') as draw:
            collect_drop(fighter, eligible=True)
            collect_drop(fighter, eligible=True, seasonal=True)
            draw.assert_not_called()
        self.assertEqual(self.inv.bag_pieces(), {ny.BANANA: 9, ny.YAGA_KEY: 6})
        key = next(r for r in self.inv.rows() if r['type_id'] == ny.YAGA_KEY)
        self.assertTrue(items.npc_buyback_forbidden(ny.YAGA_KEY))
        oid = inventory.oid_of(key)
        with self.assertRaises(bank_storage.Refused):
            bank_storage.transfer(self.inv, oid, 1, 1, True)
        with patch.object(self.inv, 'npc_reachable', return_value=True):
            self.inv.bank_legacy_transfer(dict(obj=oid), True)
        self.assertEqual(self.store.item(key['uniq'])['slot'], inventory.BAG)
        self.now = ny.EXPIRY
        ny27_rewards.expire_snow(self.store, SimpleNamespace(by_char={self.cid: self.s}))
        self.assertNotIn(ny.YAGA_KEY, self.inv.bag_pieces())
        collect_drop(fighter, eligible=True)
        self.assertNotIn(ny.YAGA_KEY, self.inv.bag_pieces())

    def test_yaga_account_continuation(self):
        import ny27_quests as story
        import quests
        self.enterContext(patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'))
        self.s.account = {'id': self.store.character(self.cid)['account_id']}
        self.start(41, story.TREE, story.YAGA_STORY)
        self.finish(story.YAGA_HUT, story.YAGA, story.YAGA_STORY)
        peer, _ = self.store.create_character(self.s.account['id'], 'PeerQA', 0, '1')
        self.s.char_id = peer
        self.s.active = self.store.character(peer)
        self.visit(41, story.TREE)
        self.assertFalse(self.s.quest_available(quests.get(story.YAGA_STORY)))
        self.visit(story.YAGA_HUT, story.YAGA)
        self.assertTrue(self.s.quest_available(quests.get(story.YAGA_TRACK)))

    def test_yaga_personal_return_and_daily(self):
        self.enterContext(patch('ny27_quests.randbelow', return_value=0))
        import ny27_quests as story
        import ny27_store as ledger
        import quests
        self.s.account = {'id': self.store.character(self.cid)['account_id']}
        self.visit(41, story.TREE)
        self.enterContext(patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'))
        self.assertFalse(story.available(self.s, self.store, story.YAGA_DAILY))
        for q, giver, receiver in [(19538, story.TREE, story.YAGA), (19539, story.YAGA, story.ANTELOPE),
                                   (19540, story.ANTELOPE, story.YAGA)]:
            self.start(41 if q == 19538 else story.YAGA_HUT, giver, q)
            if q == 19540:
                self.assertFalse(quests.kill_progress(self.store, self.cid, 6545))
                import combat
                from types import SimpleNamespace
                fighter = SimpleNamespace(sess=self.s, store=self.store, character=self.s.character)
                for _ in range(7):
                    collect_drop(fighter, eligible=True)
                self.assertEqual(self.inv.bag_pieces()[ny.YAGA_KEY], 6)
                self.visit(41, receiver)
                self.assertFalse(story.contact(self.s, 1, q))
            self.finish(story.YAGA_HUT, receiver, q)
        self.assertTrue(story.visible(self.s, story.YAGA))
        self.visit(41, story.YAGA)
        self.assertFalse(story.visible(self.s, story.YAGA))
        mark, = self.store.marks(self.cid)
        self.assertEqual((mark['x'], mark['y']), story.YAGA_CELL)
        self.assertFalse(story.available(self.s, self.store, story.YAGA_DAILY))
        first_chest = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_OPEN[0])
        self.store.drop_quest(first_chest['q_id'], self.cid)
        self.store.finish_quest(-1, self.cid, story.YAGA_OPEN[-1])
        milestones = {5: 19550, 10: 19549, 15: 19551, 20: 19552, 25: 19553}
        for day in range(26):
            # Skip a day before the tenth completion.
            self.now = ny.OPEN + (day if day < 9 else day + 1) * 86400
            self.start(story.YAGA_HUT, story.YAGA, story.YAGA_DAILY)
            self.assertEqual(len(self.store.marks(self.cid)), 1)
            for _ in range(6):
                self.assertTrue(quests.kill_progress(self.store, self.cid, 291, mandarin=True))
            row = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_DAILY)
            req = dict(mob=1, q_id=row['q_id'], obj_idx=0)
            with patch.object(self.inv, 'carry_limit', return_value=-1):
                self.finish(story.YAGA_HUT, story.YAGA, story.YAGA_DAILY)
            self.s.cmd_q_co(req)
            self.assertFalse(story.available(self.s, self.store, story.YAGA_DAILY))
            self.assertFalse(self.store.marks(self.cid))
            daily = 3 * min(day + 1, 25) + int(day >= 25)
            self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: daily})
            for slot, q in milestones.items():
                self.assertEqual(story.available(self.s, self.store, q), day + 1 >= slot)
            if day == 9:
                aid = self.s.account['id']
                peer, _ = self.store.create_character(aid, 'YagaOther', 0, '1')
                self.assertFalse(story.yaga_milestone_available(self.store.db, aid, peer, story.YAGA_BUNDLE))
                self.start(story.YAGA_HUT, story.YAGA, story.YAGA_BUNDLE)
                bonus = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_BUNDLE)
                self.s.cmd_q_ca(dict(q_id=bonus['q_id']))
                self.assertFalse(self.store.has_quest(self.cid, story.YAGA_BUNDLE))
        self.start(story.YAGA_HUT, story.YAGA, story.YAGA_BUNDLE)
        bonus = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_BUNDLE)
        with patch.object(self.inv, 'give_pieces', side_effect=RuntimeError('delivery failed')) as give:
            self.s.cmd_q_co(dict(mob=1, q_id=bonus['q_id'], obj_idx=0))
            give.assert_called_once_with(ny.FESTIVE_BUNDLE, 1)
        self.assertTrue(self.store.has_quest(self.cid, story.YAGA_BUNDLE))
        self.assertTrue(story.yaga_milestone_available(self.store.db, aid, self.cid, story.YAGA_BUNDLE))
        with patch.object(self.inv, 'carry_limit', return_value=-1):
            self.finish(story.YAGA_HUT, story.YAGA, story.YAGA_BUNDLE)
        self.s.cmd_q_co(dict(mob=1, q_id=bonus['q_id'], obj_idx=0))
        self.assertFalse(story.available(self.s, self.store, story.YAGA_BUNDLE))
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 76, ny.FESTIVE_BUNDLE: 1})
        for slot, total in ((25, 96), (15, 106), (5, 106), (20, 121)):
            q = milestones[slot]
            self.assertFalse(story.yaga_milestone_available(self.store.db, aid, peer, q))
            self.start(story.YAGA_HUT, story.YAGA, q)
            row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
            with patch.object(self.inv, 'carry_limit', return_value=-1):
                self.finish(story.YAGA_HUT, story.YAGA, q)
            self.s.cmd_q_co(dict(mob=1, q_id=row['q_id'], obj_idx=0))
            self.assertFalse(story.available(self.s, self.store, q))
            self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], total)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 121, ny.FESTIVE_BUNDLE: 1,
                                                6075: 4, ny.FROZEN_TIME: 2, ny.ICE_CREAM: 5})
        self.assertFalse(ledger.calendar_days(self.store.db, self.s.account['id']))

    def test_npc_lifecycle(self):
        import events
        import rooms
        import world
        import ny27_quests
        import names
        for tid, title in ny27_quests.NAMES.items():
            self.assertEqual(names.text(tid), title)
        mob_types = world.mob_types()
        for loc, placements in ny27_quests.SPAWNS.items():
            room = rooms.Rooms(mob_types).get(loc)
            entries = [e for e in events._entries(room) if e.window in (ny27_quests.Window, ny27_quests.ExchangeWindow, ny27_quests.MasqueradeWindow)]
            self.assertEqual(len(entries), len(placements))
            before = dict(room.npcs)
            for e in entries:
                self.assertNotIn(e.cell, room.loc.obstacles)
                self.assertNotIn(e.cell, [npc.cell for npc in before.values()])
                events._keep_npc(room, e, ny.OPEN)
                events._keep_npc(room, e, ny.OPEN)
            self.assertEqual(len(room.npcs), len(before) + len(entries))
            for e in entries:
                events._keep_npc(room, e, None)
            self.assertEqual(room.npcs, before)


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Costumes, Calendar, Doses, Loot, Shop, Story)
