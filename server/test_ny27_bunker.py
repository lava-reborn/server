import unittest

from ny27_bunker import BunkerRun, ENTRY_HINT, ROLE_RESOURCES, WAVES, WaveProgress, wave_positions


class BunkerTest(unittest.TestCase):
    def test_bunker_uses_snowman_lottery_for_personal_entry_level(self):
        from ny27_bunker import BunkerReward
        from ny27_rewards import gold_ticket
        for level in range(6, 19):
            ticket = gold_ticket(level)
            self.assertIsNotNone(ticket)
            for win in range(1, 17):
                with self.subTest(level=level, win=win):
                    supplies = BunkerReward(win, level, 100).supplies
                    self.assertEqual(supplies[2:], ((ticket, 1),) if win in (5, 10, 15) else ())
        self.assertEqual(gold_ticket(12), 2651)
        self.assertEqual(gold_ticket(18), 3575)

    def test_bunker_ammo_for_every_level_and_mixed_party(self):
        import items
        from ny27_bunker import bunker_ammo
        for low, high, tid, qty in ((6, 8, 6156, 15), (9, 12, 6152, 20),
                                    (13, 16, 6158, 20), (17, 17, 6157, 25),
                                    (18, 18, 6155, 25)):
            self.assertTrue(items.catalogue()[tid][1].endswith('_EK_G'))
            for level in range(low, high + 1):
                ammo = bunker_ammo(level)
                self.assertEqual((ammo.type_id, ammo.rounds), (tid, qty))
                for size in (2, 3, 4, 5):
                    run = BunkerRun.from_roster({i: min(18, level + i) for i in range(size)})
                    label = f'«{ammo.name}» — {qty} шт.'
                    self.assertIn(label, run.confirmation(0))
                    self.assertNotIn(label, run.confirmation(0, rewarded=True))
        for level in (5, 19):
            with self.assertRaises(ValueError):
                bunker_ammo(level)

    def test_third_win_totals_for_all_levels_and_group_sizes(self):
        from ny27_bunker import BunkerReward, REWARD_PERCENT
        for level in range(6, 19):
            tid, rounds = ((6156, 65) if level <= 8 else (6152, 70) if level <= 12
                           else (6158, 70) if level <= 16 else (6157, 75) if level == 17 else (6155, 75))
            med = 6074 if level <= 7 else 6075 if level <= 11 else 6076 if level <= 15 else 6077
            for percent in REWARD_PERCENT.values():
                reward = BunkerReward(3, level, percent)
                expected = (rounds - 50) * 70 // 100 + 50 if percent == 70 else rounds
                self.assertEqual(reward.supplies, ((tid, expected), (med, 7 if percent == 70 else 8)))
                self.assertEqual(reward.snowflakes, 2)
                self.assertEqual(reward.afro, BunkerReward(2, level, percent).afro)

    def test_bunker_waves(self):
        from collections import Counter
        self.assertEqual([Counter(wave) for wave in WAVES], [
            Counter(rookie=6),
            Counter(rookie=4, wolf=2),
            Counter(rookie=3, wolf=2, barmaley=1),
        ])
        self.assertEqual([[ROLE_RESOURCES[role] for role in wave] for wave in WAVES], [
            ['mob-m18'] * 6,
            ['mob-m18'] * 4 + ['mob-m20'] * 2,
            ['mob-m18'] * 3 + ['mob-m20'] * 2 + ['band_leader'],
        ])
        self.assertIn('3 волны', ENTRY_HINT)
        self.assertIn('18 противников', ENTRY_HINT)

    def test_wave_delay(self):
        self.assertIn('10 секунд', ENTRY_HINT)
        state = WaveProgress()
        self.assertIsNone(state.advance(99))
        for wave, now in ((1, 100), (2, 150)):
            state.cleared(wave, now)
            state.cleared(wave, now + 5)
            self.assertIsNone(state.advance(now + 9.999))
            self.assertEqual(state.advance(now + 10), WAVES[wave])
            state.cleared(wave, now + 10)
            self.assertIsNone(state.advance(now + 21))
        state.cleared(3, 200)
        self.assertIsNone(state.next_at)
        self.assertIsNone(state.advance(220))

    def test_wave_positions(self):
        from types import SimpleNamespace
        from progression import hex_neighbours
        anchors = [y * 64 + x for x, y in (
            (40, 10), (46, 19), (50, 25), (7, 29), (13, 34), (17, 37),
            (40, 63), (47, 66), (52, 71), (49, 86), (19, 89), (28, 90),
            (32, 91), (56, 92), (62, 99), (26, 112), (33, 114), (38, 118))]
        loc = SimpleNamespace(id=970, width=64, height=128, obstacles=set(),
                              entries=[], spawns=[(c, 0) for c in reversed(anchors)])
        for wave in range(1, 4):
            group = anchors[(wave - 1) * 6:wave * 6]
            self.assertEqual(wave_positions(loc, wave, []), tuple(group))
            players = group[:5]
            cells = wave_positions(loc, wave, players, [group[5]])
            self.assertEqual(len(set(cells)), 6)
            self.assertNotIn(group[5], cells)
            for cell in players:
                self.assertNotIn(cell, cells)
                self.assertTrue(set(cells).isdisjoint(hex_neighbours(cell, 64, 128)))

    def test_all_bunker_routes_and_displaced_guards(self):
        from itertools import combinations
        import progression
        import travel
        import world
        from ny27_bunker import BUNKER_IDS
        for bunker in BUNKER_IDS:
            loc = world.location(bunker)
            queue = [loc.entry_cell()]
            reached = set(queue)
            for cell in queue:
                for other in progression.hex_neighbours(cell, loc.width, loc.height):
                    if other not in reached and other not in loc.obstacles:
                        reached.add(other)
                        queue.append(other)
            exits = travel.exit_sides(loc)
            self.assertEqual(set(exits.values()), {'a', 'b', 'W'})
            self.assertTrue(set(exits) <= reached)
            anchors = sorted(cell for cell, _ in loc.spawns)
            self.assertTrue(set(anchors) <= reached)
            for wave in range(1, 4):
                group = anchors[(wave - 1) * 6:wave * 6]
                for size in range(6):
                    for players in combinations(group, size):
                        positions = wave_positions(loc, wave, players)
                        self.assertEqual(len(set(positions)), 6)
                        self.assertTrue(set(positions) <= reached)
                        for cell in players:
                            self.assertNotIn(cell, positions)
                            self.assertTrue(set(positions).isdisjoint(
                                progression.hex_neighbours(cell, loc.width, loc.height)))

    def test_wave_waits_for_space(self):
        from types import SimpleNamespace
        loc = SimpleNamespace(id=968, width=8, height=12, obstacles=set(),
                              entries=[], spawns=[(n * 8 + x, 0) for n in (1, 5, 9)
                                                  for x in range(6)])
        state = WaveProgress()
        self.assertIn('10 секунд', state.cleared(1, 0))
        self.assertIsNone(state.cleared(1, 1))
        self.assertIsNone(state.spawn_if_ready(9, loc, []))
        self.assertIsNone(state.spawn_if_ready(10, loc, [], range(96)))
        self.assertEqual(state.wave, 1)
        self.assertEqual(len(state.spawn_if_ready(11, loc, [])), 6)
        self.assertIsNone(state.spawn_if_ready(12, loc, []))
        self.assertIn('Бармалей', state.cleared(2, 20))
        self.assertEqual(state.spawn_if_ready(30, loc, [])[-1][0], 'barmaley')
        self.assertIsNone(state.cleared(3, 40))

    def test_levels_and_order(self):
        for low in range(5, 20):
            for high in range(low, 20):
                team = {1: high, 2: low}
                if low < 6 or high > 18 or high - low > 4:
                    with self.assertRaises(ValueError):
                        BunkerRun.from_roster(team)
                else:
                    run = BunkerRun.from_roster(team)
                    self.assertEqual(run.difficulty, (high, 2))
                    self.assertEqual(run, BunkerRun.from_roster({2: low, 1: high}))

    def test_party_size_and_personal_preview(self):
        for size, percent in ((2, 100), (3, 110), (4, 120), (5, 125)):
            team = {i: 14 for i in range(size)}
            team[0] = 18
            run = BunkerRun.from_roster(team)
            team.clear()
            self.assertEqual(run.difficulty, (18, size))
            self.assertEqual(run.reward_percent, percent)
            self.assertIn('за 14-й уровень', run.confirmation(1))
            self.assertIn('за 18-й уровень', run.confirmation(0))
            for cid in range(size):
                self.assertEqual(run.personal_reward(cid), (18 if cid == 0 else 14, percent))
                self.assertIn(f'— {percent}% от базовых', run.confirmation(cid))
                self.assertIn('не делится', run.confirmation(cid))
                self.assertIn(f'Здоровье противников — {size * 50}%', run.confirmation(cid))
            with self.assertRaises(KeyError):
                run.confirmation(99)

    def test_bunker_map_matches_party_prompt(self):
        import world
        from ny27_bunker import BUNKERS
        index = world.overlay_index()
        for _, _, location, title in BUNKERS:
            self.assertEqual(world.location(location).title, title)
            self.assertEqual(index[location]['title'], title)

    def test_bunker_for_highest_member(self):
        for low, high, location, city in ((6, 8, 970, 'Вади-Хальфа'),
                                          (9, 12, 971, 'Абри'),
                                          (13, 16, 969, 'Донгола'),
                                          (17, 18, 968, 'Абу-Хамед')):
            for level in range(low, high + 1):
                team = {1: max(6, level - 4), 2: level}
                run = BunkerRun.from_roster(team)
                self.assertEqual(run.bunker, (location, f'Админпытошная ({city})'))
                for cid in team:
                    self.assertIn(run.bunker[1], run.confirmation(cid))
                team[2] = team[1]
                self.assertEqual(run.bunker[0], location)

    def test_rookie_smg_by_highest_level(self):
        for low, high, gun in ((6, 8, 25341), (9, 12, 25389),
                               (13, 16, 25514), (17, 18, 25540)):
            for level in range(low, high + 1):
                run = BunkerRun.from_roster({1: max(6, level - 4), 2: level})
                self.assertEqual(run.rookie_weapon, {'weapon_class': 'smg', 'weapon_type_id': gun})

    def test_wolf_rifles_and_personal_medkit(self):
        from types import SimpleNamespace
        from ny27_bunker import try_bunker_medkit

        for level, gun in ((6, 4397), (9, 25150), (13, 25185), (17, 25319), (18, 25319)):
            run = BunkerRun.from_roster({1: level, 2: level})
            self.assertEqual(run.wolf_weapon, {'weapon_class': 'assault_rifle', 'weapon_type_id': gun})
        updates = []
        rc = SimpleNamespace(mobs={}, push_vitals=updates.append)
        for eid in (1, 2):
            mob = SimpleNamespace(eid=eid, hp=100, hp_max=200, alive=True, aim=None,
                                  busy_until=0, ap=20, bunker_medkit=True)
            self.assertFalse(try_bunker_medkit(rc, mob, 5))
            rc.mobs[eid] = mob
            for field, value in (('hp', 101), ('ap', 9), ('aim', 1), ('busy_until', 6),
                                 ('alive', False), ('hp', 0)):
                original = getattr(mob, field)
                setattr(mob, field, value)
                self.assertFalse(try_bunker_medkit(rc, mob, 5))
                setattr(mob, field, original)
            self.assertTrue(try_bunker_medkit(rc, mob, 5))
            self.assertEqual((mob.hp, mob.ap, mob.busy_until), (130, 10, 6))
            mob.hp = 50
            self.assertFalse(try_bunker_medkit(rc, mob, 7))
        self.assertEqual(len(updates), 2)

    def test_guard_equipment_does_not_change_shared_stats(self):
        import world
        if not world.RES:
            self.skipTest('Client resources required')
        import mobs
        from types import SimpleNamespace
        from ny27_bunker import prepare_guard

        source = mobs.stats(768)
        original = vars(source).copy()
        for level in (6, 9, 13, 17, 18):
            run = BunkerRun.from_roster({1: level, 2: level})
            for role, weapon in [('rookie', run.rookie_weapon), ('wolf', run.wolf_weapon)]:
                mob = SimpleNamespace(stats=source)
                prepare_guard(run, mob, role)
                self.assertEqual(mob.stats.weapon_type_id, weapon['weapon_type_id'])
                self.assertEqual(mob.stats.weapon_class, weapon['weapon_class'])
                self.assertTrue(mob.stats.ranged and mob.stats.balanced_modes)
                self.assertEqual(mob.bunker_medkit, role == 'wolf')
                self.assertEqual(mob.stats.armor > source.armor, role == 'wolf')
                mob.bunker_medkit = False
                prepare_guard(run, mob, role)
                self.assertFalse(mob.bunker_medkit)
        self.assertEqual(vars(source), original)

    def test_barmaley_machine_gun_by_highest_level(self):
        for level in range(6, 19):
            run = BunkerRun.from_roster({1: max(6, level - 4), 2: level})
            gun = 24989 if level <= 16 else (25022 if level == 17 else 25055)
            self.assertEqual(run.barmaley_weapon,
                             {'weapon_class': 'machine_gun', 'weapon_type_id': gun})

    def test_barmaley_modes_and_damage_scaling(self):
        import world
        if not world.RES:
            self.skipTest('Client resources required')
        import mobs
        from types import SimpleNamespace
        from ny27_bunker import prepare_guard

        source = mobs.stats(4945)
        original = vars(source).copy()
        previous = 0
        for level in range(6, 19):
            run = BunkerRun.from_roster({1: level, 2: level})
            mob = SimpleNamespace(stats=source)
            prepare_guard(run, mob, 'barmaley')
            st = mob.stats
            self.assertEqual(st.weapon_type_id, run.barmaley_weapon['weapon_type_id'])
            self.assertTrue(st.ranged and not st.melee_only)
            self.assertFalse(mob.bunker_medkit)
            self.assertEqual(len(mob.barmaley_medkits), 1 if level <= 12 else 2)
            mob.barmaley_medkits = ()
            prepare_guard(run, mob, 'barmaley')
            self.assertFalse(mob.barmaley_medkits)
            self.assertEqual(st.armor, source.armor)
            self.assertEqual(len(st.balanced_modes), 3)
            for mode in st.balanced_modes:
                self.assertGreater(mode['ap'], 0)
                self.assertGreater(mode['shots'], 0)
                self.assertGreaterEqual(mode['dmax'], mode['dmin'])
            if level <= 16:
                peak = max(mode['dmax'] for mode in st.balanced_modes)
                self.assertGreaterEqual(peak, previous)
                previous = peak
        self.assertEqual(vars(source), original)

    def test_barmaley_heal_limits(self):
        from types import SimpleNamespace
        from ny27_bunker import BARMALEY_MEDKITS, try_bunker_medkit

        for level in range(6, 19):
            run = BunkerRun.from_roster({1: max(6, level - 4), 2: level})
            amount = 10 if level <= 8 or 13 <= level <= 16 else 15
            updates = []
            boss = SimpleNamespace(eid=1, alive=True, aim=None, hp=61, hp_max=100,
                                   busy_until=0, ap=20, barmaley_heal_at=0,
                                   barmaley_medkits=BARMALEY_MEDKITS[run.bunker[0]])
            rc = SimpleNamespace(mobs={1: boss}, push_vitals=updates.append)
            self.assertFalse(try_bunker_medkit(rc, boss, 1))
            boss.hp = 60
            self.assertTrue(try_bunker_medkit(rc, boss, 2))
            self.assertEqual((boss.hp, boss.ap), (60 + amount, 10))
            boss.hp = 20
            self.assertFalse(try_bunker_medkit(rc, boss, 31.999))
            boss.hp = 31
            self.assertFalse(try_bunker_medkit(rc, boss, 32))
            boss.hp = 30
            self.assertEqual(try_bunker_medkit(rc, boss, 32), level >= 13)
            self.assertEqual(boss.hp, 30 + (amount if level >= 13 else 0))
            boss.hp, boss.ap = 1, 100
            self.assertFalse(try_bunker_medkit(rc, boss, 3600))
            self.assertEqual(len(updates), 2 if level >= 13 else 1)

    def test_party_hp_and_damage_apply_once_without_scaling_armor(self):
        import world
        if not world.RES:
            self.skipTest('Client resources required')
        import mobs
        from types import SimpleNamespace
        from ny27_bunker import prepare_guard

        source = mobs.stats(4945)
        original = vars(source).copy()
        for role in ('rookie', 'wolf', 'barmaley'):
            for size, percent in ((2, 100), (3, 150), (4, 200), (5, 250)):
                team = dict.fromkeys(range(size), 14)
                run = BunkerRun.from_roster(team)
                team.clear()
                mob = SimpleNamespace(stats=source, hp=source.hp_max)
                prepare_guard(run, mob, role)
                st = mob.stats
                expected = (source.hp_max * percent + 50) // 100
                self.assertEqual((mob.hp, st.hp_max), (expected, expected))
                multiplier = {2: 100, 3: 110, 4: 120, 5: 125}[size]
                self.assertEqual(run.damage_percent, multiplier)
                self.assertIn(f'Урон — {multiplier}%', run.confirmation(0))
                fixed = (st.armor, st.sp_max, st.ap_max, st.crit)
                if size == 2:
                    baseline = fixed
                    modes = st.balanced_modes
                self.assertEqual(fixed, baseline)
                self.assertEqual(len(st.balanced_modes), len(modes))
                for mode, base in zip(st.balanced_modes, modes):
                    for key in ('shots', 'ap', 'reach', 'time'):
                        self.assertEqual(mode[key], base[key])
                    for key in ('dmin', 'dmax', 'sdmin', 'sdmax'):
                        # Each value is independently rounded from raw item damage.
                        self.assertAlmostEqual(mode[key], base[key] * multiplier / 100, delta=1.13)
                if size > 2:
                    self.assertGreater(sum(m['dmax'] for m in st.balanced_modes),
                                       sum(m['dmax'] for m in modes))
                mob.hp -= 10
                prepare_guard(run, mob, role)
                self.assertIs(mob.stats, st)
                self.assertEqual((mob.hp, mob.stats.hp_max), (expected - 10, expected))
        self.assertEqual(vars(source), original)

    def test_invalid_party(self):
        for size in (0, 6, 10):
            with self.assertRaises(ValueError):
                BunkerRun.from_roster(dict.fromkeys(range(size), 10))
