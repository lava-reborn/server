"""Regression tests for batched ss_get_di, clean consolidate, and skill_recount.

Honours LAVA_DB_URL so every assertion runs on both SQLite and PostgreSQL.
Compares batched wire frames byte-for-byte against the single-command oracle.
"""
import asyncio
import json
import logging
import unittest
import uuid
from types import SimpleNamespace as NS
from unittest.mock import patch

logging.disable(logging.CRITICAL)

import accounts
import bank_storage
import inventory
import items
import mobs
import progression
import protocol
import quests
import server
import storage
import trophies
import world
from testkit import run_cases


class BankQueryBatching(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        token = uuid.uuid4().hex[:10]
        self.next_serial = (uuid.uuid4().int & ((1 << 32) - 1)) << 16
        ids = []
        for n in range(2):
            aid, _ = self.store.register('bqb-%s-%s' % (n, token), 'local')
            cid, _ = self.store.create_character(aid, 'Bqb%s%s' % (n, token), 0, '1')
            ids.append(cid)
        self.owner, self.foreign = ids
        patcher = patch.object(server, 'STORE', self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.raw_out = []
        self.writer = NS(
            write=self.raw_out.append,
            get_extra_info=lambda *_: ('127.0.0.1', 12345),
            is_closing=lambda: False,
            transport=NS(get_write_buffer_size=lambda: 0),
        )
        self.s = server.Session(self.writer, ('127.0.0.1', 12345))
        self.s.char_id = self.owner
        self.s.active = self.store.character(self.owner)
        self.s.char = progression.Character.load(self.store, self.owner)
        self.s.loc = NS(id=35, width=20, height=20)
        self.s.on_map = False
        self.s.live_cell = lambda: 0
        self.s.room = NS(
            loc=self.s.loc,
            npc=lambda eid: (0, 729, world.COMMONER) if eid == 1 else None,
            players=[],
            npcs={},
            combat=None,
        )

    def make(self, type_id, count=1, slot=inventory.BANK, owner=None, **extra):
        fields = inventory.new_fields(type_id, count)
        root = fields.pop('root')
        fields.update(slot=slot, count=count)
        fields.update(extra)
        return self.store.create_item(
            self.owner if owner is None else owner, type_id, root, **fields)

    def register_trophy(self, owner=None, type_id=1495, kills=3):
        owner = self.owner if owner is None else owner
        uniq = self.next_serial
        self.next_serial += 1
        rec = (uniq, type_id, owner, 'Hunter|;=Ж', 20, 20001, 'Victim;=Ж',
               18, 'Clan|;Ж', 1700000000, kills, owner, 1700000001)
        self.store.db.execute(
            'INSERT INTO trophies(uniq,type_id,killer_id,killer_name,killer_lvl,'
            'victim_id,victim_name,victim_lvl,victim_clan,killed_at,kills,owner,registered_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', rec)
        self.store.db.commit()
        return dict(uniq=uniq, type_id=type_id, root=items.TROPHY)

    def create_lot(self, row, snapshot=None):
        lot = dict(item_uniq=row['uniq'], type_id=row['type_id'], root=row['root'],
                   item_json=json.dumps(snapshot or row), seller=self.foreign,
                   seller_name='Other', currency=0, start_bid=100, buyout=0,
                   fee=0, hours=24, created_at=100, ends_at=9999999999)
        self.store.db.execute(
            'INSERT INTO auction_lots (%s) VALUES (%s)' % (
                ','.join(lot), ','.join('?' for _ in lot)),
            tuple(lot.values()))
        self.store.db.commit()

    def trace_sql(self, fn):
        sqls = []
        orig = self.store.db.execute

        def traced(sql, args=()):
            sqls.append(sql)
            result = orig(sql, args)
            db = self.store.db
            if storage.using_postgres(db) and 'FOR UPDATE' in sql:
                # psycopg may open this transaction implicitly.
                self.assertGreater(db._atomic_depth, 0)
                self.assertEqual(db.raw.info.transaction_status.name, 'INTRANS')
            return result

        with patch.object(self.store.db, 'execute', side_effect=traced):
            result = fn()
        return result, sqls

    def dispatch_chunks(self, chunks, *, slice_seconds=60.0):
        async def _run():
            loop = asyncio.get_running_loop()
            fr = protocol.FrameReader(policy=True, max_frame_bytes=server.MAX_COMMAND_FRAME_BYTES)
            cur = self.s
            yield_at = loop.time() + slice_seconds
            for chunk in chunks:
                cur, yield_at = await server._dispatch_raw_frames(
                    cur, self.writer, fr.feed(chunk), loop, yield_at)
        asyncio.run(_run())

    def test_ss_get_di_burst_batches_queries_and_matches_single_wire_bytes(self):
        # Mix firearms, heapable ammo, medicine/heal, and wear in the bank.
        mix_types = (inventory.STARTER_PISTOL, 2258, 6072, 25562)
        rows = [self.make(mix_types[i % len(mix_types)],
                          count=3 if mix_types[i % len(mix_types)] == 2258 else 1)
                for i in range(64)]
        oids = [inventory.oid_of(r) for r in rows]

        # Oracle: 64 individual ss_get_di commands.
        self.raw_out.clear()
        _, oracle_sql = self.trace_sql(
            lambda: [self.s.handle('ss_get_di', {'obj': oid}) for oid in oids])
        oracle_wire = b''.join(self.raw_out)
        oracle_selects = sum(s.lstrip().upper().startswith('SELECT') for s in oracle_sql)
        self.assertEqual(oracle_selects, 64)

        # Web client 16-wide window (4 chunks of 16): 4 item SELECTs, identical bytes.
        chunks16 = [
            b''.join(protocol.frame('ss_get_di', obj=inventory.BigUInt(oid))
                     for oid in oids[i:i + 16])
            for i in range(0, 64, 16)
        ]
        self.raw_out.clear()
        _, batch16_sql = self.trace_sql(lambda: self.dispatch_chunks(chunks16))
        self.assertEqual(b''.join(self.raw_out), oracle_wire)
        item_reads16 = [s for s in batch16_sql if 'FROM items WHERE uniq' in s]
        self.assertEqual(len(item_reads16), 4)
        self.assertIsNone(self.s.inv._di_batch)

        # Flash 5-wide window (13 chunks): 13 item SELECTs, identical bytes.
        chunks5 = [
            b''.join(protocol.frame('ss_get_di', obj=inventory.BigUInt(oid))
                     for oid in oids[i:i + 5])
            for i in range(0, 64, 5)
        ]
        self.raw_out.clear()
        _, batch5_sql = self.trace_sql(lambda: self.dispatch_chunks(chunks5))
        self.assertEqual(b''.join(self.raw_out), oracle_wire)
        item_reads5 = [s for s in batch5_sql if 'FROM items WHERE uniq' in s]
        self.assertEqual(len(item_reads5), 13)
        self.assertIsNone(self.s.inv._di_batch)

        # Interleaved ss_get_si + ss_get_s_si + ss_get_di keeps exact order and 1 item SELECT.
        interleaved_cmds = []
        for row in rows[:16]:
            interleaved_cmds.append(('ss_get_si', {'type': row['type_id']}))
            interleaved_cmds.append(('ss_get_di', {'obj': inventory.BigUInt(inventory.oid_of(row))}))
        interleaved_cmds.insert(4, ('ss_get_s_si', {'type': 11002}))
        self.raw_out.clear()
        for cmd, params in interleaved_cmds:
            self.s.handle(cmd, {k: str(v) for k, v in params.items()})
        expected_interleaved = b''.join(self.raw_out)

        chunk_interleaved = b''.join(protocol.frame(cmd, **params) for cmd, params in interleaved_cmds)
        self.raw_out.clear()
        _, mixed_sql = self.trace_sql(lambda: self.dispatch_chunks([chunk_interleaved]))
        self.assertEqual(b''.join(self.raw_out), expected_interleaved)
        item_reads_mixed = [s for s in mixed_sql if 'FROM items WHERE uniq' in s]
        self.assertEqual(len(item_reads_mixed), 1)
        self.assertIsNone(self.s.inv._di_batch)

    def test_ss_get_di_burst_preserves_trophies_lots_ghosts_virtual_and_edge_oids(self):
        # Create auto-increment items before inserting high synthetic serials.
        rec = trophies.record(self.owner, 'Hunter', 20, self.foreign, 'Victim', 18, 1700000000)
        phys_trophy = self.store.create_trophy(self.owner, inventory.BANK, 1494, items.TROPHY, rec)
        blank_trophy = self.store.create_item(self.owner, 1495, items.TROPHY, slot=inventory.BANK, count=1)
        lot_item = self.make(inventory.STARTER_PISTOL, slot=inventory.BAG)
        self.store.delete_item(lot_item['uniq'])
        self.create_lot(lot_item)
        ordinary = self.make(inventory.STARTER_PISTOL)

        reg_trophy = self.register_trophy()
        deleted_trophy = self.register_trophy()
        self.store.delete_trophy(deleted_trophy['uniq'], self.owner)

        # Precedence: physical and auction must beat registered trophy.
        override_phys = self.register_trophy()
        self.store.db.execute(
            'INSERT INTO items(uniq,char_id,type_id,root,slot,count) VALUES (?,?,?,?,?,?)',
            (override_phys['uniq'], self.owner, override_phys['type_id'], items.TROPHY, inventory.BANK, 77))
        override_lot = self.register_trophy()
        self.create_lot(override_lot, dict(override_lot, uniq=override_lot['uniq'] + 999, count=88))

        # Mismatching physical / auction must NOT hide registered trophy or parse malformed JSON.
        mismatch_phys = self.register_trophy()
        self.store.db.execute(
            'INSERT INTO items(uniq,char_id,type_id,root,slot,count) VALUES (?,?,?,?,?,?)',
            (mismatch_phys['uniq'], self.owner, 41, items.TRASH, inventory.BANK, 1))
        mismatch_lot = self.register_trophy()
        self.create_lot(dict(mismatch_lot, type_id=41, root=items.TRASH))
        self.store.db.execute(
            'UPDATE auction_lots SET item_json=? WHERE item_uniq=?',
            ('{malformed', mismatch_lot['uniq']))
        self.store.db.commit()

        virtual_oid = inventory.oid(mobs.VIRTUAL_BASE + 7, inventory.STARTER_PISTOL, items.FIRE_ARM)
        unknown_oid = inventory.oid(987654321, 1495, items.TROPHY)

        raw_oids = [
            inventory.oid_of(ordinary),
            inventory.oid_of(ordinary),  # duplicate in same burst
            inventory.oid_of(phys_trophy),
            inventory.oid_of(blank_trophy),
            inventory.oid_of(reg_trophy),
            inventory.oid_of(deleted_trophy),
            inventory.oid_of(override_phys),
            inventory.oid_of(override_lot),
            inventory.oid_of(mismatch_phys),
            inventory.oid_of(mismatch_lot),
            inventory.oid_of(lot_item),
            virtual_oid,
            unknown_oid,
            '0',
            'not-hex',
        ]

        # Oracle: single commands.
        self.raw_out.clear()
        for oid in raw_oids:
            self.s.handle('ss_get_di', {'obj': oid})
        oracle_wire = b''.join(self.raw_out)

        # Batched burst via _dispatch_raw_frames.
        chunk = b''.join(protocol.frame('ss_get_di', obj=inventory.BigUInt(oid)) for oid in raw_oids)
        self.raw_out.clear()
        _, sqls = self.trace_sql(lambda: self.dispatch_chunks([chunk]))
        self.assertEqual(b''.join(self.raw_out), oracle_wire)
        # 1 items + 1 auction_lots + 1 trophies + 1 fallback trophy(uniq+999) for altered lot snapshot.
        selects = sum(s.lstrip().upper().startswith('SELECT') for s in sqls)
        self.assertLessEqual(selects, 4)
        self.assertIsNone(self.s.inv._di_batch)

        # Overflow (> signed 64-bit) OID must not break valid siblings in the same burst.
        huge_oid = '%x%04x%02x' % (1 << 64, inventory.STARTER_PISTOL, items.FIRE_ARM)
        mixed = [inventory.oid_of(ordinary), huge_oid, inventory.oid_of(phys_trophy)]
        chunk_huge = b''.join(protocol.frame('ss_get_di', obj=inventory.BigUInt(oid)) for oid in mixed)
        self.raw_out.clear()
        self.dispatch_chunks([chunk_huge])
        decoded = [protocol.decode(f[:-1]) for f in self.raw_out]
        self.assertEqual(decoded[0][0], 'ss_di_firearm')
        self.assertEqual(decoded[-1][0], 'ss_di_trophy')
        self.assertIsNone(self.s.inv._di_batch)

    def test_ss_get_di_burst_freshness_across_mutations_yields_and_fallback(self):
        stack = self.make(2258, count=10, slot=inventory.BANK)
        other = self.make(2258, count=5, slot=inventory.BANK)
        oid_stack = inventory.oid_of(stack)
        oid_other = inventory.oid_of(other)

        # 1. Mutation inside the SAME socket read between two DI bursts.
        self.s.inv.bank = 1
        same_chunk = (
            protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_stack))
            + protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_other))
            + protocol.frame('ss_upd', s_status=inventory.BANK_GET,
                             obj=inventory.BigUInt(oid_stack),
                             bank_count=4, bank_expected=10, bank_request=1)
            + protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_stack))
            + protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_other))
        )
        self.raw_out.clear()
        self.dispatch_chunks([same_chunk])
        di_sizes = [
            int(p['size']) for cmd, p in (protocol.decode(f[:-1]) for f in self.raw_out)
            if cmd == 'ss_di_heap' and p.get('obj') == oid_stack
        ]
        self.assertEqual(di_sizes, [10, 6])
        self.assertIsNone(self.s.inv._di_batch)

        # 2. Event-loop yield mid-burst clears prefetch and reads fresh state after yield.
        async def run_with_mid_yield():
            loop = NS(time=lambda: len(self.raw_out))
            fr = protocol.FrameReader(policy=True, max_frame_bytes=server.MAX_COMMAND_FRAME_BYTES)
            chunk = (
                protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_stack))
                + protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_other))
            )
            mutated = False
            orig_sleep = asyncio.sleep

            async def mutate_on_yield(delay):
                nonlocal mutated
                self.assertIsNone(self.s.inv._di_batch)
                self.assertEqual(len(self.raw_out), 1)
                if not mutated:
                    mutated = True
                    self.store.update_item(other['uniq'], count=42)
                await orig_sleep(delay)

            with patch.object(asyncio, 'sleep', side_effect=mutate_on_yield):
                # The first response advances the clock, forcing a yield inside the batch.
                await server._dispatch_raw_frames(
                    self.s, self.writer, fr.feed(chunk), loop, server.COMMAND_TIME_SLICE)
            self.assertTrue(mutated)

        self.raw_out.clear()
        asyncio.run(run_with_mid_yield())
        seen_other = [
            int(p['size']) for cmd, p in (protocol.decode(f[:-1]) for f in self.raw_out)
            if cmd == 'ss_di_heap' and p.get('obj') == oid_other
        ]
        self.assertEqual(seen_other, [42])
        self.assertIsNone(self.s.inv._di_batch)

        # 3. normalize_magazines write mid-burst invalidates prefetch immediately.
        bizon = self.make(26185, slot=inventory.BAG)
        ammo_type = items.params_of(26185)['comp_array'][0]
        self.store.update_item(bizon['uniq'], ammo_count=128, ammo_type=ammo_type)
        bizon = self.store.item(bizon['uniq'])
        oid_bizon = inventory.oid_of(bizon)
        chunk_norm = (
            protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_bizon))
            + protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_bizon))
        )
        self.raw_out.clear()
        self.dispatch_chunks([chunk_norm])
        bizon_di = [
            int(p['ammo_count']) for c, p in (protocol.decode(f[:-1]) for f in self.raw_out)
            if c == 'ss_di_firearm' and p.get('obj') == oid_bizon
        ]
        self.assertEqual(bizon_di, [100, 100])
        self.assertIsNone(self.s.inv._di_batch)

        # 4. Prefetch error falls back cleanly to per-item reads without dropping replies.
        chunk = (
            protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_stack))
            + protocol.frame('ss_get_di', obj=inventory.BigUInt(oid_other))
        )
        self.raw_out.clear()
        with patch.object(self.s.inv, 'prefetch_di', side_effect=RuntimeError('transient db error')):
            self.dispatch_chunks([chunk])
        decoded = [protocol.decode(f[:-1]) for f in self.raw_out]
        self.assertEqual([(c, int(p['size'])) for c, p in decoded],
                         [('ss_di_heap', 6), ('ss_di_heap', 42)])
        self.assertIsNone(self.s.inv._di_batch)

    def test_partial_first_slice_rebatches_remaining_items(self):
        rows = [self.make(2258, count=i + 1) for i in range(16)]
        chunk = b''.join(protocol.frame('ss_get_di', obj=inventory.BigUInt(inventory.oid_of(row)))
                         for row in rows)
        # Earlier commands used most of the slice. Only the first reply crosses its deadline.
        budget = server.COMMAND_TIME_SLICE
        clock = NS(time=lambda: budget / 2 if self.raw_out else 0)
        fr = protocol.FrameReader(policy=True, max_frame_bytes=server.MAX_COMMAND_FRAME_BYTES)
        _, sqls = self.trace_sql(lambda: asyncio.run(server._dispatch_raw_frames(
            self.s, self.writer, fr.feed(chunk), clock, budget / 4)))
        self.assertEqual(sum('FROM items WHERE uniq' in sql for sql in sqls), 2)
        self.assertEqual([int(protocol.decode(f[:-1])[1]['size']) for f in self.raw_out],
                         list(range(1, 17)))
        self.assertIsNone(self.s.inv._di_batch)

    def test_slow_burst_bounds_rereads_and_keeps_wire_order(self):
        rows = [self.make(2258, count=i + 1) for i in range(16)]
        chunk = b''.join(protocol.frame('ss_get_di', obj=inventory.BigUInt(inventory.oid_of(row)))
                         for row in rows)
        for stride in (1, 3, 8):
            self.raw_out.clear()
            # A deterministic clock makes the slice expire every stride commands.
            clock = NS(time=lambda: len(self.raw_out) // stride)
            fr = protocol.FrameReader(policy=True, max_frame_bytes=server.MAX_COMMAND_FRAME_BYTES)
            with patch.object(self.store, 'items_by_uniq', wraps=self.store.items_by_uniq) as reads:
                asyncio.run(server._dispatch_raw_frames(
                    self.s, self.writer, fr.feed(chunk), clock, server.COMMAND_TIME_SLICE))
            sizes = [int(protocol.decode(f[:-1])[1]['size']) for f in self.raw_out]
            self.assertEqual(sizes, list(range(1, 17)))
            self.assertEqual(len(reads.call_args_list[0].args[0]), len(rows))
            self.assertLessEqual(sum(len(call.args[0]) for call in reads.call_args_list), 2 * len(rows))
            self.assertIsNone(self.s.inv._di_batch)

    def test_consolidate_reuses_type_filter_for_locked_read(self):
        self.make(2258, count=7)
        self.make(2258, count=3)
        rows = bank_storage.consolidate(self.store, self.owner, inventory.BANK,
                                        type_ids=iter([2258]))
        self.assertEqual([r['count'] for r in rows], [10])

    def test_consolidate_uses_unlocked_read_when_clean_and_locks_when_merging(self):
        for _ in range(25):
            self.make(inventory.STARTER_PISTOL)
        self.make(2258, count=10)
        self.make(6072, count=1, use_count=4)

        # Clean bank open: 2 plain SELECTs (characters + items), 0 BEGIN, 0 FOR UPDATE.
        self.raw_out.clear()
        _, sqls = self.trace_sql(lambda: self.s.inv.open_bank({'target': 1}))
        upper = [s.lstrip().upper() for s in sqls]
        self.assertEqual(sum(s.startswith('SELECT') for s in upper), 2)
        self.assertFalse(any(s.startswith('BEGIN') for s in upper), sqls)
        self.assertFalse(any('FOR UPDATE' in s for s in upper), sqls)
        self.s.inv.bank_upd({'s_status': inventory.BANK_CLOSE})

        # Add duplicate stacks (e.g. legacy transfer or quest/seasonal reward):
        # open_bank must detect, lock/merge atomically, and compute updated weight.
        self.make(2258, count=7)
        self.make(2258, count=3)
        self.raw_out.clear()
        _, dirty_sqls = self.trace_sql(lambda: self.s.inv.open_bank({'target': 1}))
        dirty_upper = [s.lstrip().upper() for s in dirty_sqls]
        if storage.using_postgres(self.store.db):
            self.assertTrue(any('FOR UPDATE' in s for s in dirty_upper), dirty_sqls)
        else:
            self.assertIn('BEGIN IMMEDIATE', dirty_upper)
        stacks = self.store.items_of(self.owner, type_id=2258, slots=(inventory.BANK,))
        self.assertEqual([r['count'] for r in stacks], [20])
        self.s.inv.bank_upd({'s_status': inventory.BANK_CLOSE})

        # Next open is clean again: back to 2 SELECTs, 0 BEGIN, 0 FOR UPDATE.
        _, clean_again = self.trace_sql(lambda: self.s.inv.open_bank({'target': 1}))
        clean_upper = [s.lstrip().upper() for s in clean_again]
        self.assertEqual(sum(s.startswith('SELECT') for s in clean_upper), 2)
        self.assertFalse(any(s.startswith('BEGIN') for s in clean_upper), clean_again)
        self.s.inv.bank_upd({'s_status': inventory.BANK_CLOSE})

        # Non-mergeable overflow pair stays on unlocked read path.
        for r in stacks:
            self.store.delete_item(r['uniq'])
        self.make(2258, count=bank_storage.MAX_COUNT - 5)
        self.make(2258, count=10)
        _, ovf_sqls = self.trace_sql(
            lambda: bank_storage.consolidate(self.store, self.owner, inventory.BANK))
        self.assertEqual(len(ovf_sqls), 1)
        self.assertFalse(any('FOR UPDATE' in s.upper() for s in ovf_sqls))

        # Missing character still raises Refused.
        with self.assertRaises(bank_storage.Refused):
            bank_storage.consolidate(self.store, 999_999_999, inventory.BANK)

    def test_skill_recount_skips_quest_selects_until_base_skill_crosses_goal(self):
        quest = next(q for q in quests.QUESTS.values() if q.complete_skills)
        q_id = self.store.take_quest(self.owner, quest.type, {}, 1)

        # Register quest via skill_gate (simulating initial q_di_* send).
        gated = self.s.skill_gate({'q_id': q_id, 'q_type': quest.type, 'complete': 1})
        self.assertEqual(gated['complete'], 0)
        self.assertEqual(self.s.skill_shown.get(q_id), False)

        # 11 repeated rp_get_info calls with unchanged skills: 0 DB queries!
        self.raw_out.clear()
        _, sqls = self.trace_sql(lambda: [self.s.cmd_rp_get_info({}) for _ in range(11)])
        self.assertEqual(sqls, [])
        cmds = [protocol.decode(f[:-1])[0] for f in self.raw_out]
        self.assertEqual(cmds, ['rp_info'] * 11)

        # Cross the required base skill goal -> 1 SELECT and journal q_di_* emitted.
        for idx, level in quest.complete_skills:
            self.s.character().set_skill(idx, level)
        self.raw_out.clear()
        _, cross_sqls = self.trace_sql(lambda: self.s.cmd_rp_get_info({}))
        self.assertEqual(len(cross_sqls), 1)
        self.assertEqual(self.s.skill_shown.get(q_id), True)
        decoded = [protocol.decode(f[:-1]) for f in self.raw_out]
        q_frames = [(c, p) for c, p in decoded if c.startswith('q_di_')]
        self.assertEqual(len(q_frames), 1)
        self.assertEqual(int(q_frames[0][1]['complete']), 1)

        # Subsequent 11 calls at the new level: 0 DB queries again!
        _, settled_sqls = self.trace_sql(lambda: [self.s.cmd_rp_get_info({}) for _ in range(11)])
        self.assertEqual(settled_sqls, [])

        # Dropping base skill below goal -> 1 SELECT and q_di_* reverts to complete=0.
        for idx, _ in quest.complete_skills:
            self.s.character().set_skill(idx, 0)
        self.raw_out.clear()
        _, drop_sqls = self.trace_sql(lambda: self.s.cmd_rp_get_info({}))
        self.assertEqual(len(drop_sqls), 1)
        self.assertEqual(self.s.skill_shown.get(q_id), False)
        q_frames = [(c, p) for c, p in (protocol.decode(f[:-1]) for f in self.raw_out)
                    if c.startswith('q_di_')]
        self.assertEqual(len(q_frames), 1)
        self.assertEqual(int(q_frames[0][1]['complete']), 0)

        # quest_write rollback restores both skill_shown and _skill_quest_types.
        self.s.skill_gate({'q_id': q_id, 'q_type': quest.type, 'complete': 1})
        self.assertEqual(self.s._skill_quest_types.get(q_id), quest.type)

        def failing_handler(_p):
            self.s._forget_skill_quest(q_id)
            raise RuntimeError('rollback me')

        self.assertFalse(self.s.quest_write(failing_handler, {}))
        self.assertIn(q_id, self.s.skill_shown)
        self.assertEqual(self.s._skill_quest_types.get(q_id), quest.type)

        # _forget_skill_quest removes both entries cleanly.
        self.s._forget_skill_quest(q_id)
        self.assertNotIn(q_id, self.s.skill_shown)
        self.assertNotIn(q_id, self.s._skill_quest_types)

        # Fallback: direct test mutation of skill_shown without _skill_quest_types still queries.
        self.s.skill_shown[q_id] = False
        _, fallback_sqls = self.trace_sql(lambda: self.s.skill_recount())
        self.assertEqual(len(fallback_sqls), 1)


if __name__ == '__main__':
    run_cases(BankQueryBatching)
