"""Real death/item transactions: a mob's level never protects possessions.

No battle simulation or server process: fixed successful loss rolls exercise
RoomCombat.kill -> Fighter.die -> drop_on_death against an isolated SQLite DB.
The separate PvP four-level exclusion must not leak into ordinary PvE deaths.
"""
from contextlib import contextmanager
import logging
import os
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

os.environ.pop('LAVA_DB_URL', None)
os.environ.setdefault('LAVA_DB', ':memory:')
logging.disable(logging.CRITICAL)

import accounts
import combat
import inventory
import items
import progression
import sets
from testkit import run_cases


class AllLosses:
    def randint(self, low, high):
        return low


class DeathLootLevelGate(unittest.TestCase):
    def test_equal_kit_instances_roll_independently_and_protected_kits_do_not_roll(self):
        class Alternating:
            calls = 0
            def randint(self, low, high):
                self.calls += 1
                return low if self.calls % 2 else high
        rng = Alternating()
        rows = [dict(uniq=i+1, type_id=6049, root=items.HEAL,
                     slot=inventory.BAG, count=1, use_count=1) for i in range(10)]
        dropped = combat.death_losses(rows, rng=rng)
        self.assertEqual(rng.calls, 10)
        self.assertEqual([r['uniq'] for r, n in dropped], [1, 3, 5, 7, 9])
        self.assertTrue(all(n == 1 for r, n in dropped))
        protected = [dict(row, type_id=6067) for row in rows]
        self.assertEqual(combat.death_losses(protected, rng=rng), [])
        self.assertEqual(rng.calls, 10)

    def test_many_equal_instances_keep_order_state_and_use_bounded_sql_reads(self):
        with self.victim() as (fighter, _):
            store, cid = fighter.store, fighter.sess.char_id
            rows = []
            for i in range(401):
                fields = inventory.new_fields(6067)
                root = fields.pop('root')
                fields['use_count'] = 1 + i % 5
                rows.append(store.create_item(cid, 6067, root, **fields))
            plan = [(row, None) for row in reversed(rows)]
            original = store.db.execute
            reads = []
            def execute(sql, args=()):
                if sql.lstrip().upper().startswith('SELECT'):
                    reads.append((sql, args))
                return original(sql, args)
            with patch.object(store.db, 'execute', side_effect=execute):
                moved = store.drop_items(cid, plan, combat.LOOT_OWNER, inventory.BAG)
            self.assertEqual(len(reads), 3)
            self.assertTrue(all('WHERE uniq IN' in sql for sql, _ in reads))
            self.assertEqual([r['uniq'] for r in moved], [r['uniq'] for r in reversed(rows)])
            self.assertEqual([r['use_count'] for r in moved], [r['use_count'] for r in reversed(rows)])
            self.assertTrue(all(r['char_id'] == combat.LOOT_OWNER and r['count'] == 1 for r in moved))

    @contextmanager
    def victim(self, level=16):
        store = accounts.Store(':memory:')
        try:
            account_id, _ = store.register('death-level-gate', 'local-test')
            char_id, _ = store.create_character(account_id, 'DeathGate', 0, '1')
            character = progression.Character.load(store, char_id)
            character.set_skill(progression.SHOOTING, level)
            character.save(store)
            rows = {}

            def make(name, type_id, slot, count=1):
                fields = inventory.new_fields(type_id, count)
                fields['slot'] = slot
                rows[name] = store.create_item(char_id, type_id, fields.pop('root'), **fields)

            afro = sets.SETS[11167]['members']
            gold = sets.SETS[11169]['members']
            make('helm', afro['helm'], inventory.HEAD)
            make('boots', afro['boots'], inventory.BOOTS)
            make('pouch', 3577, inventory.BELT)
            make('ammo', inventory.STARTER_AMMO, inventory.BAG, 20)
            make('ingot', next(iter(items.GOLD_INGOTS)), inventory.BAG)
            make('gold', gold['armor'], inventory.ARMOR)
            make('quest', 260, inventory.BAG)
            make('hand', inventory.STARTER_PISTOL, inventory.PRIMARY)
            make('bank', inventory.STARTER_AMMO, inventory.BANK, 20)
            inv = NS(rows=lambda *, slots=None: store.items_of(char_id, slots=slots), locked=set(),
                     forget_reload=Mock(), push_status=Mock(), push_di=Mock(), refresh_gear=Mock())
            room = NS(broadcast=Mock())
            rc = NS(room=room, mobs={}, add_to_bag=Mock(), calm=Mock())
            seat = NS(char_id=char_id, nick='DeathGate', walk=None, room=room,
                      inv=inv, pos=123, say=Mock())
            fighter = NS(is_player=True, dead=False, immobile_until=0.0, cryo_until=0.0,
                         level=level, sess=seat, rc=rc, store=store,
                         eid='p1', cell=123, character=lambda: character,
                         end_duels=Mock(), cancel_timers=Mock())
            fighter.drop_on_death = lambda killer=None: combat.Fighter.drop_on_death(fighter, killer)
            fighter.die = lambda killer: combat.Fighter.die(fighter, killer)
            yield fighter, rows
        finally:
            store.close()

    def kill(self, victim, killer):
        with patch.object(combat, 'RNG', AllLosses()), \
                patch.object(combat.eden_harvest, 'native_kill', return_value=False):
            combat.RoomCombat.kill(victim.rc, victim, killer)

    def assert_ordinary_losses(self, victim, rows):
        ground = list(victim.store.items_of(combat.LOOT_OWNER))
        self.assertEqual({r['type_id']: r['count'] for r in ground}, {
            rows['helm']['type_id']: 1, rows['pouch']['type_id']: 1,
            rows['ammo']['type_id']: 7, rows['ingot']['type_id']: 1})
        self.assertEqual(victim.store.item(rows['ammo']['uniq'])['count'], 13)
        for kept in ('boots', 'gold', 'quest', 'hand', 'bank'):
            self.assertEqual(victim.store.item(rows[kept]['uniq'])['char_id'], victim.sess.char_id)
        victim.rc.add_to_bag.assert_called_once()
        self.assertEqual(victim.rc.add_to_bag.call_args.args[0], victim.sess.pos)
        self.assertEqual({r['uniq'] for r in victim.rc.add_to_bag.call_args.args[1]},
                         {r['uniq'] for r in ground})
        victim.sess.inv.refresh_gear.assert_called_once()
        self.assertEqual(victim.store.character(victim.sess.char_id)['death'], 1)

    def test_mob_deaths_keep_normal_losses_at_every_level_gap(self):
        for mob_level in (1, 12, 15, 16, 17, 19, 20, 21, 40):
            with self.subTest(mob_level=mob_level), self.victim() as (victim, rows):
                self.kill(victim, NS(is_player=False, level=mob_level, eid='m1'))
                self.assert_ordinary_losses(victim, rows)
                self.assertIsNone(victim.rc.add_to_bag.call_args.kwargs['dropped_by'])

    def test_mob_death_does_not_even_need_a_killer_level(self):
        with self.victim() as (victim, rows):
            self.kill(victim, NS(is_player=False, eid='m1'))
            self.assert_ordinary_losses(victim, rows)

    def test_environmental_deaths_keep_the_same_losses(self):
        with self.victim() as (victim, rows):
            self.kill(victim, None)
            self.assert_ordinary_losses(victim, rows)

    def test_large_bank_is_not_loaded_or_evaluated_when_the_owner_dies(self):
        with self.victim() as (victim, rows):
            bank = [rows['bank']]
            for _ in range(25):
                bank.append(victim.store.create_item(victim.sess.char_id, 2258,
                            items.TRASH, slot=inventory.BANK))
            original = victim.store.items_of
            loaded = []
            def items_of(char_id, *, slots=None):
                found = original(char_id, slots=slots)
                if char_id == victim.sess.char_id:
                    loaded.extend(found)
                return found
            with patch.object(victim.store, 'items_of', side_effect=items_of):
                self.kill(victim, None)
            self.assertTrue(loaded)
            self.assertFalse(any(row['slot'] == inventory.BANK for row in loaded))
            self.assertEqual([victim.store.item(row['uniq']) for row in bank], bank)
            self.assert_ordinary_losses(victim, rows)

    def test_death_rules_do_not_read_static_cards_for_storage_or_hands(self):
        rows = [dict(uniq=i+1, type_id=-1, slot=slot) for i, slot in
                enumerate((inventory.BANK, *inventory.HAND_SLOTS))]
        with patch.object(combat, 'drops_on_death', side_effect=AssertionError('irrelevant card')):
            self.assertEqual(combat.death_losses(rows), [])

    def test_pvp_excludes_only_victims_four_or_more_levels_below_the_killer(self):
        for killer_level in (1, 12, 13, 16, 19, 20, 21):
            with self.subTest(killer_level=killer_level), self.victim() as (victim, rows):
                before = {r['uniq']: dict(r) for r in victim.store.items_of(victim.sess.char_id)}
                killer = NS(is_player=True, level=killer_level, eid='p2', pvp_kill=Mock(),
                            sess=NS(char_id=1234))
                self.kill(victim, killer)
                if killer_level < victim.level + 4:
                    self.assert_ordinary_losses(victim, rows)
                    self.assertEqual(victim.rc.add_to_bag.call_args.kwargs['dropped_by'],1234)
                else:
                    self.assertEqual(list(victim.store.items_of(combat.LOOT_OWNER)), [])
                    self.assertEqual({r['uniq']: dict(r) for r in victim.store.items_of(victim.sess.char_id)},
                                     before)
                    victim.rc.add_to_bag.assert_not_called()
                killer.pvp_kill.assert_called_once_with(victim)


if __name__ == '__main__':
    run_cases(DeathLootLevelGate)
