"""Bounded headless caravan lifecycle tests: native scenes and real SQLite."""
import json
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import accounts
import caravans
import combat
import mobs
import rooms
import storage
import world

MARKS = {'6001,1707':'maghrib_8', '5903,1830':'slavers_12',
         '5887,1975':'military_16', '6146,1953':'special_18'}
CELL = (6001,1707)


class Session:
    def __init__(self, manager, cell=CELL, char_id=1):
        self.manager, self.char_id = manager, char_id
        self.closed, self.on_map = False, True
        self.leg = None
        self.position = (cell[0]+.2,cell[1]+.5)
        self.met = []

    def current_pos(self):
        return self.position

    def live_cell(self):
        return self.pos

    def meet(self, loc_id, pos, gx, gy):
        self.manager.disarm(self)
        self.on_map = False
        self.pos = pos
        self.met.append((loc_id,pos,gx,gy))


class Handle:
    def __init__(self, when, callback, args):
        self.when_value, self.callback, self.args = when, callback, args
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class ClockLoop:
    def __init__(self):
        self.now, self.handles = 0., []

    def time(self):
        return self.now

    def call_later(self, delay, callback, *args):
        handle = Handle(self.now+delay, callback, args)
        self.handles.append(handle)
        return handle

    def fire(self, handle):
        self.now = max(self.now,handle.when_value)
        if not handle.cancelled:
            handle.callback(*handle.args)


class Rolls:
    def __init__(self, values):
        self.values, self.calls = iter(values), 0

    def random(self):
        self.calls += 1
        return next(self.values)


class CountRandom(random.Random):
    def __init__(self, count):
        super().__init__(97)
        self.count = count

    def choice(self, values):
        return self.count


class Caravans(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = accounts.Store.temporary()
        self.now = 1234567.
        self.rooms = rooms.Rooms(world.mob_types())
        self.manager = caravans.Caravans(self.rooms,self.store,marks=MARKS,
            clock=lambda:self.now,placement_rng=CountRandom(2))

    async def asyncTearDown(self):
        for sess in list(self.manager.armed):
            self.manager.disarm(sess)
        for _generation, handle in self.manager.expiry.values():
            handle.cancel()
        self.store.db.close()

    def start(self, cell=CELL, char_id=1):
        sess = Session(self.manager,cell,char_id)
        room = self.manager.start(sess,cell)
        self.assertIsNotNone(room)
        rc = combat.room_combat(room,self.store)
        rc.published = []
        rc.add_to_bag = lambda *args:rc.published.append(args)
        return sess,room,rc

    def row(self, cell=CELL):
        return self.manager._read('%d,%d'%cell)

    def kill(self, rc, mob):
        mob.alive, mob.hp = False, 0
        return combat.RoomCombat.materialize_loot(rc,mob)

    def fixed_loot(self, rc):
        def drop(mob):
            return [self.store.create_item(0,4881,3,count=1)]
        rc.drop_loot = drop

    def death_payee(self, sess, room, mob):
        # Observe the real settle_xp ledger consumption without manufacturing
        # a persisted character or invoking an unrelated level-up policy.
        awards = []
        class Payee:
            is_player, level = True, 8
            dead, aim, strike, duels = False, None, None, {}
            def credit_xp(self, skill, spec, fraction, victim, *, reward):
                awards.append((skill, spec, fraction, victim.eid, reward))
            def character(self):
                return NS(char_id=None)
        sess.combat = Payee()
        sess.combat.sess = sess
        sess.inv = NS(bag_pieces=lambda: {})
        sess.pid, sess.writer, sess.frames = 12345, object(), []
        sess.send = lambda cmd, **params: sess.frames.append((cmd, params))
        sess.send_npc_info = lambda eid: None
        room.players[sess] = True
        mob.xp_ledger = {sess.char_id: [1, 0, 0, None,
                            {(0, None): [1, 10]}, sess.char_id]}
        mob.hp = 0  # The native lethal impact precedes rc.kill, alive is still True.
        return awards

    async def test_secondary_counter_failure_does_not_skip_native_death(self):
        sess, room, rc = self.start()
        mob = next(m for m in rc.mobs.values() if self.manager.is_guard(m)
                   and m.type_id not in caravans.placement.BASHI_TYPES)
        awards = self.death_payee(sess, room, mob)
        self.fixed_loot(rc)
        clock, counted = ClockLoop(), []
        killer = sess.combat
        killer.eid, killer.release_stats = 12345, lambda: None
        def failed_counter(kind, *, mandarin=False):
            self.assertIsNotNone(mob._corpse_timer)
            self.assertFalse(mob._corpse_timer.cancelled)
            counted.append(kind)
            raise RuntimeError('counter database failure')
        killer.count_kill = failed_counter
        with patch('asyncio.get_running_loop', return_value=clock), \
                patch.object(combat.production, 'mined_by', side_effect=RuntimeError('mining callback failure')), \
                patch.object(combat.holdings, 'snapshot', wraps=combat.holdings.snapshot) as snapshot:
            rc.kill(mob, killer)
            self.assertEqual(len(self.store.on_ground(0)), 1)
            self.assertEqual(len(awards), 1)
            self.assertNotIn(mob.eid, room.npcs)
            self.assertEqual(snapshot.call_count, 1)
            clock.fire(mob._corpse_timer)
            rc.kill(mob, killer)
            self.assertTrue(mob._corpse_done)
            self.assertIsNone(mob._corpse_timer)
            self.assertEqual(counted, [mob.type_id])
            self.assertEqual(len(self.store.on_ground(0)), 1)
            self.assertEqual(len(awards), 1)
            self.assertEqual(snapshot.call_count, 1)

    async def test_failed_quest_loot_read_retries_without_empty_reward_fallback(self):
        sess, room, rc = self.start()
        mob = next(m for m in rc.mobs.values() if self.manager.is_guard(m)
                   and m.type_id not in caravans.placement.BASHI_TYPES)
        awards = self.death_payee(sess, room, mob)
        self.fixed_loot(rc)
        # A contributor levelled up after the hit. Freeze the live level at
        # death, even if the quest lookup fails and their level changes.
        sess.combat.level = mob.stats.level + 4
        mob.loot_level = mob.stats.level
        clock, reads = ClockLoop(), []
        def wants(victim, killer):
            reads.append((victim, killer))
            if len(reads) == 1:
                raise RuntimeError('quest wish-list query failed')
            return frozenset((4881,))
        with patch('asyncio.get_running_loop', return_value=clock), \
                patch.object(rc, 'quest_wants', side_effect=wants):
            rc.kill(mob, None)
            self.assertEqual(self.store.on_ground(0), [])
            self.assertEqual(awards, [])
            self.assertTrue(hasattr(mob, '_loot_quest_killer'))
            self.assertTrue(mob._loot_factors_ready)
            self.assertEqual(mob.loot_level, mob.stats.level + 4)
            self.assertEqual(mob.loot_multiplier, .25)
            sess.combat.level = mob.stats.level
            clock.fire(mob._corpse_timer)
            self.assertEqual(mob.loot_level, mob.stats.level + 4)
            self.assertEqual(mob.loot_multiplier, .25)
            self.assertFalse(hasattr(mob, '_loot_quest_killer'))
            self.assertEqual(mob.quest_wants, frozenset((4881,)))
            self.assertEqual(len(reads), 2)
            self.assertEqual(len(self.store.on_ground(0)), 1)
            self.assertEqual(len(awards), 1)
            self.assertTrue(mob._corpse_done)

    async def test_counter_save_failure_rolls_back_progress_before_publication(self):
        qid = self.store.take_quest(1, 1234567, {'kill_num': [0]}, False)
        before = dict(self.store.quest(qid))
        frames = []
        def progress(store, cid, kind, *, mandarin=False):
            self.assertFalse(mandarin)
            store.update_quest(qid, {'kill_num': [1]}, True)
            return [('q_di_kill_mobs', dict(q_id=qid, kill_num=[1], complete=1))]
        def fail_save(store):
            raise RuntimeError('counter character save failed')
        fighter = NS(store=self.store, sess=NS(char_id=1,
            send=lambda cmd, **params: frames.append((cmd, params))),
            character=lambda: NS(save=fail_save))
        with patch.object(combat.quests, 'kill_progress', side_effect=progress):
            with self.assertRaisesRegex(RuntimeError, 'counter character save failed'):
                combat.Fighter.count_kill(fighter, 123)
        self.assertEqual(dict(self.store.quest(qid)), before)
        self.assertEqual(frames, [])

    async def test_native_kill_retries_rolled_back_ground_with_one_reward_and_xp(self):
        sess, room, rc = self.start()
        mob = next(m for m in rc.mobs.values() if self.manager.is_guard(m)
                   and m.type_id not in caravans.placement.BASHI_TYPES)
        awards = self.death_payee(sess, room, mob)
        self.fixed_loot(rc)
        clock, writes = ClockLoop(), []
        before, lay_down = self.row()['state_json'], self.store.lay_down
        def faulty_ground(*args):
            lay_down(*args)
            writes.append(args)
            if len(writes) <= 3:
                raise RuntimeError('transient ground rollback')
        with patch('asyncio.get_running_loop', return_value=clock), \
                patch.object(self.store, 'lay_down', side_effect=faulty_ground), \
                patch.object(combat.holdings, 'snapshot', wraps=combat.holdings.snapshot) as snapshot:
            rc.kill(mob, None)
            self.assertEqual(self.row()['state_json'], before)
            self.assertEqual(self.store.on_ground(0), [])
            self.assertEqual(self.store.items_of(0), [])
            self.assertEqual(awards, [])
            self.assertTrue(mob.xp_ledger)
            first = mob._corpse_timer
            clock.fire(first)
            one = mob._corpse_timer
            self.assertAlmostEqual(one.when_value - clock.now, 1.)
            self.assertEqual(sum(not h.cancelled for h in clock.handles), 1)
            clock.fire(one)
            two = mob._corpse_timer
            self.assertAlmostEqual(two.when_value - clock.now, 2.)
            self.assertEqual(self.store.on_ground(0), [])
            self.assertEqual(awards, [])
            clock.fire(two)
            self.assertIsNone(mob._corpse_timer)
            self.assertTrue(mob._corpse_done)
            self.assertNotIn(mob.eid, room.npcs)
            self.assertEqual(awards, [(0, None, 1., mob.eid, 10.)])
            self.assertEqual(mob.xp_ledger, {})
            self.assertEqual(len(self.store.on_ground(0)), 1)
            self.assertEqual(len(self.store.items_of(0)), 1)
            self.assertEqual(len(rc.published), 1)
            # A queued old callback and another lethal report cannot pay again.
            two.callback(*two.args)
            rc.kill(mob, None)
            self.assertEqual(len(writes), 4)
            self.assertEqual(len(awards), 1)
            self.assertEqual(len(rc.published), 1)
            self.assertEqual(snapshot.call_count, 1)

    async def test_native_death_retries_committed_but_unpublished_bag_without_reroll(self):
        sess, room, rc = self.start()
        mob = next(m for m in rc.mobs.values() if self.manager.is_guard(m)
                   and m.type_id not in caravans.placement.BASHI_TYPES)
        awards = self.death_payee(sess, room, mob)
        self.fixed_loot(rc)
        rc.add_to_bag = combat.RoomCombat.add_to_bag.__get__(rc)
        clock = ClockLoop()
        with patch('asyncio.get_running_loop', return_value=clock), \
                patch.object(rc, 'drop_loot', wraps=rc.drop_loot) as drops, \
                patch.object(rc, 'recover_ground', wraps=rc.recover_ground) as recover:
            # The bag already exists when publication fails. Its marker must
            # still be sent on recovery, despite created=False on add_to_bag.
            with patch.object(rc, 'arm_bag', side_effect=RuntimeError('publish failed')):
                rc.kill(mob, None)
            self.assertTrue(mob._loot_materialized)
            self.assertTrue(mob._loot_publish_pending)
            self.assertFalse(rc.loot[mob.cell].published)
            self.assertEqual(awards, [])
            original = self.store.on_ground(0)[0]
            clock.fire(mob._corpse_timer)
            self.assertEqual(recover.call_count, 1)
            self.assertEqual(drops.call_count, 1)
            self.assertFalse(mob._loot_publish_pending)
            self.assertTrue(rc.loot[mob.cell].published)
            self.assertEqual(rc.loot[mob.cell].uniqs, [original['uniq']])
            restored = self.store.on_ground(0)[0]
            self.assertEqual((restored['uniq'], restored['expires_at']),
                             (original['uniq'], original['expires_at']))
            self.assertEqual(len(self.store.items_of(0)), 1)
            self.assertEqual(len(awards), 1)
            markers = [p for c, p in sess.frames if c == 'ss_loot' and p.get('s_status') == 1]
            self.assertEqual(markers, [dict(s_status=1, hex=[mob.cell])])
            rc.kill(mob, None)
            self.assertEqual(drops.call_count, 1)
            self.assertEqual(len(awards), 1)

    async def test_pending_dead_actor_callback_cannot_touch_replacement_actor(self):
        _sess, _room, rc = self.start()
        mob = next(iter(rc.mobs.values()))
        mob.hp = 0
        self.fixed_loot(rc)
        clock = ClockLoop()
        with patch('asyncio.get_running_loop', return_value=clock), \
                patch.object(self.store, 'lay_down', side_effect=RuntimeError('rollback')):
            rc.kill(mob, None)
        pending = mob._corpse_timer
        replacement = mobs.Mob(mob.eid, mob.type_id, mob.home)
        rc.mobs[mob.eid] = replacement
        with patch('asyncio.get_running_loop', return_value=clock):
            clock.fire(pending)
        self.assertTrue(replacement.alive)
        self.assertEqual(self.store.on_ground(0), [])
        self.assertEqual(self.store.items_of(0), [])
        self.assertEqual(len(clock.handles), 1)

    async def test_one_shared_research_site_claim_is_atomic_and_survives_reopen(self):
        sess, room, rc = self.start()
        self.fixed_loot(rc)
        chief = next(m for m in rc.mobs.values() if m.type_id in caravans.placement.BASHI_TYPES)
        self.kill(rc, chief)
        eid = room.caravan_astroblema
        self.assertEqual(sum(n.type_id == caravans.ASTROBLEMA for n in room.npcs.values()), 1)
        self.assertNotIn(eid, rc.mobs)
        site = room.npcs[eid]
        self.assertNotIn(site.cell, room.loc.obstacles)
        self.assertNotIn(site.cell, {m.cell for m in rc.mobs.values()})
        self.assertFalse(self.manager.astroblema_available(room, eid+1))
        with self.assertRaises(RuntimeError):
            self.manager.claim_astroblema(room, eid)
        with self.assertRaisesRegex(ValueError, 'quest rollback'):
            with storage.atomic(self.store.db):
                self.assertTrue(self.manager.claim_astroblema(room, eid))
                raise ValueError('quest rollback')
        self.assertTrue(self.manager.astroblema_available(room, eid))
        with storage.atomic(self.store.db):
            self.assertTrue(self.manager.claim_astroblema(room, eid))
            self.assertFalse(self.manager.claim_astroblema(room, eid))
        self.assertEqual(self.row()['ready_at'], 0)
        self.manager.restore_room(room)
        self.assertNotIn(eid, room.npcs)
        reopened = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(reopened, self.store, marks=MARKS, clock=lambda:self.now)
        restored = reopened.get(room.key)
        self.assertFalse(manager.astroblema_available(restored))
        self.assertFalse(any(n.type_id == caravans.ASTROBLEMA for n in restored.npcs.values()))

    async def test_astroblema_needs_committed_chief_death_not_guard_or_cached_hp(self):
        sess, room, rc = self.start()
        self.fixed_loot(rc)
        chief = next(m for m in rc.mobs.values() if m.type_id in caravans.placement.BASHI_TYPES)
        guard = next(m for m in rc.mobs.values()
                     if self.manager.is_guard(m) and m is not chief)
        self.assertIsNone(room.caravan_astroblema)
        self.assertFalse(self.manager.astroblema_available(room))
        with storage.atomic(self.store.db):
            self.assertFalse(self.manager.claim_astroblema(room, 999999))
        self.kill(rc, guard)
        self.assertIsNone(room.caravan_astroblema)
        chief.alive, chief.hp = False, 0
        self.assertFalse(self.manager.astroblema_available(room))
        # A guessed/stale actor may not bypass the persisted death check.
        stale = 999999
        room.caravan_astroblema = stale
        room.npcs[stale] = rooms.NPC(chief.home, caravans.ASTROBLEMA, world.COMMONER)
        self.assertFalse(self.manager.astroblema_available(room, stale))
        with storage.atomic(self.store.db):
            self.assertFalse(self.manager.claim_astroblema(room, stale))
        self.manager.restore_room(room)
        self.assertNotIn(stale, room.npcs)
        self.assertIsNone(room.caravan_astroblema)
        raw = self.row()['state_json']
        with patch.object(self.store, 'lay_down', side_effect=RuntimeError('ground rollback')):
            with self.assertRaisesRegex(RuntimeError, 'ground rollback'):
                self.kill(rc, chief)
        self.assertEqual(self.row()['state_json'], raw)
        self.assertIsNone(room.caravan_astroblema)
        self.kill(rc, chief)
        self.assertTrue(self.manager.astroblema_available(room))
        self.assertTrue(any(m.alive for m in rc.mobs.values() if m is not chief))
        reopened = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(reopened, self.store, marks=MARKS, clock=lambda:self.now)
        restored = reopened.get(room.key)
        self.assertTrue(manager.astroblema_available(restored))
        self.assertEqual(sum(n.type_id == caravans.ASTROBLEMA for n in restored.npcs.values()), 1)

    async def test_no_permanent_spawn_on_mark_or_private_room(self):
        room = self.rooms.get(world.pack(*CELL))
        self.assertFalse(any(n.type_id in caravans.placement.CAMEL_TYPES for n in room.npcs.values()))
        self.assertIsNone(self.row())
        self.start()
        private = self.rooms.get((world.pack(*CELL),'encounter',1))
        self.assertFalse(hasattr(private,'caravans'))
        self.assertFalse(any(n.type_id in caravans.placement.CAMEL_TYPES for n in private.npcs.values()))

    async def test_each_kind_one_or_two_camels_and_one_chief_total(self):
        for cell_text, kind in MARKS.items():
            cell = tuple(map(int,cell_text.split(',')))
            for count in (1,2):
                with self.subTest(kind=kind,camels=count):
                    self.manager.placement_rng = CountRandom(count)
                    sess, room, rc = self.start(cell)
                    actors = [m for m in rc.mobs.values() if self.manager.is_actor(m)]
                    camel, guards, chief = caravans.KINDS[kind]
                    self.assertEqual(sum(m.type_id == camel for m in actors),count)
                    self.assertEqual(sum(m.type_id == chief for m in actors),1)
                    self.assertEqual(sum(self.manager.is_guard(m) for m in actors),len(guards)*count+1)
                    self.assertEqual(len(actors),(1+len(guards))*count+1)
                    level = {'maghrib_8':8,'slavers_12':12,'military_16':16,'special_18':18}[kind]
                    for mob in actors:
                        self.assertEqual(mob.level,level+2 if mob.type_id == chief else level)
                        self.assertEqual((mob.hp,mob.sp,mob.ap),
                            (mobs.stats(mob.type_id).hp_max,mobs.stats(mob.type_id).sp_max,mobs.stats(mob.type_id).ap_max))
                    self.assertIsNone(room.caravan_astroblema)
                    self.fixed_loot(rc)
                    self.kill(rc, next(m for m in actors if m.type_id == chief))
                    self.assertTrue(self.manager.astroblema_available(room))
                    # Delete only this isolated test row to exercise the other size.
                    self.store.db.execute('DELETE FROM caravan_encounters WHERE cell=?',(cell_text,))
                    self.store.db.commit()

    async def test_two_players_share_normal_room_and_existing_actor_ids(self):
        first, room, rc = self.start()
        room.players[first] = True
        ids = set(room.npcs)
        raw = self.row()['state_json']
        second = Session(self.manager,char_id=2)
        shared = self.manager.start(second,CELL)
        self.assertIs(shared,room)
        self.assertEqual(set(room.npcs),ids)
        self.assertEqual(self.row()['state_json'],raw)
        self.assertNotEqual(first.pos,second.pos)
        self.assertIs(room.caravans,self.manager)
        self.assertIs(self.rooms.caravans,self.manager)
        self.assertFalse(getattr(room,'ambush',None))

    async def test_live_vitals_and_confirmed_death_survive_reopen(self):
        sess, room, rc = self.start()
        first, other = list(rc.mobs.values())[:2]
        other.hp -= 17
        other.sp -= 11
        other.ap = 4
        self.fixed_loot(rc)
        self.kill(rc,first)
        self.assertTrue(self.manager.save_room(rc))
        reopened = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(reopened,self.store,marks=MARKS,clock=lambda:self.now)
        restored = reopened.get(room.key)
        manager.restore_room(restored)
        new_rc = combat.room_combat(restored,self.store)
        manager.bind_combat(new_rc)
        self.assertFalse(any(m.caravan_slot == first.caravan_slot for m in new_rc.mobs.values()))
        survivor = next(m for m in new_rc.mobs.values() if m.caravan_slot == other.caravan_slot)
        self.assertEqual((survivor.hp,survivor.sp,survivor.ap),(other.hp,other.sp,4))
        self.assertEqual(len(self.store.on_ground(0)),1)
        manager.restore_room(restored)
        self.assertEqual((survivor.hp,survivor.sp,survivor.ap),(other.hp,other.sp,4))

    async def test_claim_item_and_ground_rollback_together_then_exactly_one_retry(self):
        sess, room, rc = self.start()
        mob = next(iter(rc.mobs.values()))
        before = self.row()['state_json']
        self.fixed_loot(rc)
        original = self.store.lay_down
        def failed(*args):
            original(*args)
            raise RuntimeError('ground write fault')
        with patch.object(self.store,'lay_down',failed):
            with self.assertRaisesRegex(RuntimeError,'ground write fault'):
                self.kill(rc,mob)
        self.assertEqual(self.row()['state_json'],before)
        self.assertEqual(self.store.on_ground(0),[])
        self.assertEqual(self.store.items_of(0),[])
        self.assertFalse(getattr(mob,'_loot_materialized',False))
        self.kill(rc,mob)
        self.kill(rc,mob)
        self.assertEqual(len(self.store.on_ground(0)),1)
        self.assertTrue(json.loads(self.row()['state_json'])['slots'][mob.caravan_slot]['dead'])

    async def test_unknown_durable_commit_retry_does_not_duplicate_loot(self):
        sess, room, rc = self.start()
        mob = next(iter(rc.mobs.values()))
        self.fixed_loot(rc)
        db, raw = self.store.db, self.store.db._db
        class CommitLost:
            def __getattr__(self, name):
                return getattr(raw,name)
            def commit(proxy):
                raw.commit()
                if getattr(db,'_atomic_depth',0):
                    raise OSError('commit ACK lost')
        with patch.object(db,'_db',CommitLost()):
            with self.assertRaises(storage.CommitError):
                self.kill(rc,mob)
        self.assertEqual(len(self.store.on_ground(0)),1)
        self.assertFalse(getattr(mob,'_loot_materialized',False))
        self.kill(rc,mob)
        self.assertEqual(len(self.store.on_ground(0)),1)
        self.assertTrue(getattr(mob,'_loot_materialized',False))
        visible = [r for cell, rows, until in rc.published for r in rows]
        self.assertEqual(len(visible), 1)
        self.assertEqual(visible[0]['uniq'], self.store.on_ground(0)[0]['uniq'])

    async def test_duplicate_slot_and_stale_generation_cannot_claim(self):
        sess, room, rc = self.start()
        mob = next(iter(rc.mobs.values()))
        self.fixed_loot(rc)
        self.kill(rc,mob)
        with storage.atomic(self.store.db):
            self.assertFalse(self.manager.checkpoint(rc,mob))
        mob.caravan_generation = 'stale'
        with storage.atomic(self.store.db):
            self.assertFalse(self.manager.checkpoint(rc,mob))
        self.assertEqual(len(self.store.on_ground(0)),1)
        with self.assertRaisesRegex(RuntimeError,'caller transaction'):
            self.manager.checkpoint(rc,mob)
        self.assertTrue(self.manager.checkpoint(NS(),NS()))

    async def test_cooldown_only_after_last_death_other_cells_independent_exact_boundary(self):
        sess, room, rc = self.start()
        self.fixed_loot(rc)
        actors = list(rc.mobs.values())
        self.kill(rc,actors[0])
        self.assertEqual(self.row()['ready_at'],0)
        for mob in actors[1:]:
            self.kill(rc,mob)
        first_generation = self.row()['generation']
        deadline = self.now+1800
        self.assertEqual(self.row()['ready_at'],deadline)
        self.kill(rc,actors[-1])
        self.manager.disarm(sess)
        self.assertEqual(self.row()['ready_at'],deadline)
        self.now = deadline-.001
        self.assertIsNone(self.manager.start(Session(self.manager),CELL))
        self.start((5903,1830))
        # Preserve unrelated players and ground cache in the existing room.
        marker = object()
        rc.loot['sentinel'] = marker
        room.players[sess] = True
        self.now = deadline
        self.assertIsNone(self.manager.start(Session(self.manager),CELL))
        self.assertEqual(self.row()['generation'],first_generation)
        room.players.clear()
        next_room = self.manager.start(Session(self.manager),CELL)
        self.assertIs(next_room,room)
        self.assertIs(rc.loot['sentinel'],marker)
        self.assertEqual(room.players,{})
        self.assertNotEqual(self.row()['generation'],first_generation)
        self.assertTrue(all(m.alive for m in rc.mobs.values()))
        self.assertEqual(len(self.store.on_ground(0)),len(actors))

    async def test_unoccupied_mark_does_not_spawn_under_player_already_in_scene(self):
        room = self.rooms.get(world.pack(*CELL))
        occupant = Session(self.manager)
        occupant.pos = room.loc.entry_cell()
        room.players[occupant] = True
        self.assertIsNone(self.manager.start(Session(self.manager),CELL))
        self.assertIsNone(self.row())
        self.assertFalse(hasattr(room,'caravans'))

    async def test_restart_does_not_reset_finished_cell_cooldown(self):
        sess, room, rc = self.start()
        rc.drop_loot = lambda mob:[]
        for mob in list(rc.mobs.values()):
            self.kill(rc,mob)
        generation, deadline = self.row()['generation'],self.row()['ready_at']
        reopened = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(reopened,self.store,marks=MARKS,
                                    clock=lambda:self.now,placement_rng=CountRandom(1))
        empty = reopened.get(room.key)
        manager.restore_room(empty)
        self.assertEqual([n for n in empty.npcs.values() if n.root == world.MOB], [])
        self.assertIsNone(manager.start(Session(manager),CELL))
        self.assertEqual(self.row()['generation'],generation)
        self.assertEqual(self.row()['ready_at'],deadline)
        self.now = deadline
        self.assertIsNotNone(manager.start(Session(manager),CELL))
        self.assertNotEqual(self.row()['generation'],generation)
        self.assertEqual(self.row()['ready_at'],0)

    async def test_creation_unknown_commit_publishes_no_actors_before_recovery(self):
        db, raw = self.store.db,self.store.db._db
        class CommitLost:
            def __getattr__(self, name):
                return getattr(raw,name)
            def commit(proxy):
                raw.commit()
                if getattr(db,'_atomic_depth',0):
                    raise OSError('creation ACK lost')
        with patch.object(db,'_db',CommitLost()):
            with self.assertRaises(storage.CommitError):
                self.manager.start(Session(self.manager),CELL)
        room = self.rooms.rooms[world.pack(*CELL)]
        self.assertFalse(hasattr(room,'caravans'))
        self.assertEqual(room.npcs,{})
        generation = self.row()['generation']
        self.manager.restore_room(room)
        self.assertTrue(room.npcs)
        self.assertIsNotNone(self.manager.start(Session(self.manager),CELL))
        self.assertEqual(self.row()['generation'],generation)

    async def test_save_refuses_unsettled_death_or_stale_snapshot(self):
        sess, room, rc = self.start()
        mob = next(iter(rc.mobs.values()))
        raw = self.row()['state_json']
        mob.alive,mob.hp = False,0
        self.assertFalse(self.manager.save_room(rc))
        self.assertEqual(self.row()['state_json'],raw)
        mob.alive,mob.hp = True,1
        room.caravan_snapshot = 'stale snapshot'
        self.assertFalse(self.manager.save_room(rc))
        self.assertEqual(self.row()['state_json'],raw)

    async def test_three_percent_roll_cache_cancel_and_new_visit(self):
        loop, rng = ClockLoop(),Rolls([.029999,.03,.5,.5])
        marks = {'6001,1707':'maghrib_8','6002,1707':'maghrib_8'}
        manager = caravans.Caravans(self.rooms,self.store,marks=marks,loop=loop,rng=rng)
        sess = Session(manager)
        sess.leg = (0.,6000.5,1707.5,1.,0.)
        manager.arm(sess,6000.5,1707.5,6003.5,1707.5,1.)
        self.assertEqual(rng.calls,2)
        first = loop.handles[-1]
        manager.disarm(sess)
        manager.arm(sess,6000.5,1707.5,6003.5,1707.5,1.)
        self.assertEqual(rng.calls,2)
        self.assertTrue(first.cancelled)
        self.assertEqual(manager.rolled[sess],{(6001,1707):True,(6002,1707):False})
        manager.begin_visit(sess)
        manager.arm(sess,6000.5,1707.5,6003.5,1707.5,1.)
        self.assertEqual(rng.calls,4)
        self.assertNotIn(sess,manager.armed)

    async def test_delayed_callback_never_drags_back_and_later_candidate_can_fire(self):
        loop = ClockLoop()
        manager = caravans.Caravans(self.rooms,self.store,
            marks={'6001,1707':'maghrib_8','6002,1707':'maghrib_8'},
            loop=loop,rng=Rolls([0.,0.]))
        sess = Session(manager)
        sess.leg = (0.,6000.5,1707.5,1.,0.)
        manager.arm(sess,6000.5,1707.5,6003.5,1707.5,1.)
        calls = []
        def started(s,cell,leg):
            calls.append(cell)
            s.meet(world.pack(*cell),1,*cell)
            return object()
        manager.start = started
        sess.position = (6002.2,1707.5)
        loop.fire(loop.handles[0])
        self.assertEqual(calls,[])
        loop.fire(loop.handles[1])
        self.assertEqual(calls,[(6002,1707)])
        self.assertNotIn(sess,manager.armed)

    async def test_first_other_interception_or_changed_leg_cancels_stale_timer(self):
        loop = ClockLoop()
        manager = caravans.Caravans(self.rooms,self.store,marks=MARKS,loop=loop,rng=Rolls([0.]))
        sess = Session(manager)
        sess.leg = (0.,6000.5,1707.5,1.,0.)
        manager.arm(sess,6000.5,1707.5,6001.5,1707.5,1.)
        calls = []
        manager.start = lambda *args:calls.append(args)
        sess.on_map = False
        loop.fire(loop.handles[-1])
        self.assertEqual(calls,[])
        self.assertNotIn(sess,manager.armed)

    async def test_exact_marked_boundary_endpoint_roll_survives_arrival_callback_order(self):
        loop = ClockLoop()
        manager = caravans.Caravans(self.rooms,self.store,marks=MARKS,loop=loop,rng=Rolls([0.]))
        sess = Session(manager)
        sess.leg = (0.,6000.5,1707.5,1.,0.)
        manager.arm(sess,6000.5,1707.5,6001.,1707.5,1.)
        self.assertIn(sess,manager.armed)
        # The real Session queued arrival before the interception timer.
        sess.leg, sess.arrival = None,None
        sess.position = (6001.,1707.5)
        calls = []
        def started(s,cell,leg):
            self.assertTrue(manager._valid_leg(s,leg))
            calls.append(cell)
            s.meet(world.pack(*cell),1,*cell)
            return object()
        manager.start = started
        loop.fire(loop.handles[-1])
        self.assertEqual(calls,[CELL])


    async def test_creation_keeps_locked_postcommit_reads_and_join_uses_one_fresh_snapshot(self):
        for joining in (False, True):
            with self.subTest(joining=joining):
                statements = []
                self.store.db.raw.set_trace_callback(statements.append)
                try:
                    with patch.object(self.manager, '_read', wraps=self.manager._read) as reads, \
                            patch.object(caravans, '_state', wraps=caravans._state) as decodes, \
                            patch.object(caravans.placement, '_terrain', wraps=caravans.placement._terrain) as builds:
                        room = self.manager.start(Session(self.manager), CELL)
                    self.assertIsNotNone(room)
                    self.assertEqual(reads.call_count, 1 if joining else 3)
                    self.assertEqual([call.kwargs.get('lock', False) for call in reads.call_args_list],
                                     [False] if joining else [False, True, False])
                    self.assertEqual(decodes.call_count, 1)
                    self.assertEqual(builds.call_count, 1)
                    self.assertEqual(sum('SELECT * FROM caravan_encounters' in sql for sql in statements),
                                     1 if joining else 3)
                finally:
                    self.store.db.raw.set_trace_callback(None)
        # A later operation must still read durable changes; no rights/state TTL cache.
        row = self.row()
        state = json.loads(row['state_json'])
        chief = next(slot for slot in state['slots'] if slot['type_id'] in caravans.placement.BASHI_TYPES)
        chief.update(dead=True, hp=0)
        self.store.db.execute('UPDATE caravan_encounters SET state_json=? WHERE cell=?',
                              (caravans._dump(state), row['cell']))
        self.store.db.commit()
        self.assertIsNotNone(self.manager.start(Session(self.manager), CELL))
        self.assertTrue(room.caravan_state['slots'][chief['slot']]['dead'])
        self.assertIsNotNone(room.caravan_astroblema)

    async def test_stale_camel_death_allows_only_one_grey_pack(self):
        _, room, rc = self.start()
        camel = next(m for m in rc.mobs.values() if m.type_id == 1949)
        other = caravans.Caravans(rooms.Rooms(world.mob_types()), self.store,
                                  marks=MARKS, clock=lambda: self.now)
        stale_rc = combat.room_combat(other.start(Session(other), CELL), self.store)
        stale = next(m for m in stale_rc.mobs.values() if m.type_id == camel.type_id)
        camel.loot_level = camel.stats.level + 6
        camel.hp -= 1
        self.assertTrue(self.manager.save_room(rc))
        stale.loot_level = stale.stats.level
        stale.quest_wants = frozenset()
        with patch.object(combat, 'RNG', random.Random(1)):
            self.kill(stale_rc, stale)
            self.kill(stale_rc, stale)
        self.assertEqual(stale.loot_level, camel.loot_level)
        self.assertEqual([(r['type_id'], r['count']) for r in self.store.items_of(0)], [(4881, 1)])

    async def test_contributor_cutoff_survives_restart_and_stale_chief_death(self):
        sess,room,rc=self.start()
        chief=next(m for m in rc.mobs.values() if m.type_id in caravans.placement.BASHI_TYPES)
        other_rooms=rooms.Rooms(world.mob_types())
        other=caravans.Caravans(other_rooms,self.store,marks=MARKS,clock=lambda:self.now)
        stale_room=other.start(Session(other),CELL)
        stale_rc=combat.room_combat(stale_room,self.store)
        stale=next(m for m in stale_rc.mobs.values() if m.type_id==chief.type_id)
        self.assertEqual(stale.loot_level,0)
        chief.loot_level=17
        chief.hp-=1
        self.assertTrue(self.manager.save_room(rc))
        fresh_rooms=rooms.Rooms(world.mob_types())
        fresh=caravans.Caravans(fresh_rooms,self.store,marks=MARKS,clock=lambda:self.now)
        fresh_room=fresh.start(Session(fresh),CELL)
        fresh_rc=combat.room_combat(fresh_room,self.store)
        restored=next(m for m in fresh_rc.mobs.values() if m.type_id==chief.type_id)
        self.assertEqual(restored.loot_level,17)
        # A stale lower-level actor must merge the locked DB contributor level.
        self.fixed_loot(stale_rc)
        self.kill(stale_rc,stale)
        state=json.loads(self.row()['state_json'])
        self.assertIs(state['astroblema']['shards_allowed'],False)
        self.assertEqual(state['slots'][stale.caravan_slot]['loot_level'],17)
        with storage.atomic(self.store.db):
            self.assertIs(other.astroblema_shards_allowed(
                stale_room,stale_room.caravan_astroblema,14),False)

    async def test_stale_save_retains_contributor_without_overwriting_vitals(self):
        sess,room,rc=self.start()
        chief=next(m for m in rc.mobs.values() if m.type_id in caravans.placement.BASHI_TYPES)
        other_rooms=rooms.Rooms(world.mob_types())
        other=caravans.Caravans(other_rooms,self.store,marks=MARKS,clock=lambda:self.now)
        other_room=other.start(Session(other),CELL)
        other_rc=combat.room_combat(other_room,self.store)
        other_chief=next(m for m in other_rc.mobs.values() if m.type_id==chief.type_id)
        other_chief.hp-=7
        self.assertTrue(other.save_room(other_rc))
        before=json.loads(self.row()['state_json'])
        chief.hp-=3
        chief.loot_level=17
        self.assertFalse(self.manager.save_room(rc))
        after=json.loads(self.row()['state_json'])
        expected=json.loads(caravans._dump(before))
        expected['slots'][chief.caravan_slot]['loot_level']=17
        self.assertEqual(after,expected)  # Neither stale HP nor other state won.
        self.fixed_loot(other_rc)
        self.kill(other_rc,other_chief)
        self.assertIs(json.loads(self.row()['state_json'])['astroblema']['shards_allowed'],False)

    async def test_legacy_absence_is_distinct_from_false_and_invalid_eligibility(self):
        sess,room,rc=self.start()
        self.fixed_loot(rc)
        chief=next(m for m in rc.mobs.values() if m.type_id in caravans.placement.BASHI_TYPES)
        self.kill(rc,chief)
        eid=room.caravan_astroblema
        for value,expected in ((False,False),('legacy',True),(None,None)):
            with storage.atomic(self.store.db):
                state=json.loads(self.row()['state_json'])
                if value=='legacy':
                    state['astroblema'].pop('shards_allowed',None)
                else:
                    state['astroblema']['shards_allowed']=value
                self.store.db.execute('UPDATE caravan_encounters SET state_json=? WHERE cell=?',
                    (caravans._dump(state),'6001,1707'))
                if value is None:
                    with self.assertRaisesRegex(ValueError,'eligibility'):
                        self.manager.astroblema_shards_allowed(room,eid,14)
                else:
                    self.assertIs(self.manager.astroblema_shards_allowed(room,eid,14),expected)
                    self.assertIs(self.manager.astroblema_shards_allowed(room,eid,15),False)

    async def test_creation_uses_competing_locked_generation_and_fresh_postcommit_row(self):
        room = self.rooms.get(world.pack(*CELL), restore_caravan=False)
        winning = self.manager._new_state(room, 'maghrib_8', caravans.travel.W)
        original_read = self.manager._read
        competing = ['locked-winner', 'postcommit-winner']
        def read(key, *, lock=False):
            if lock and competing[0] == 'locked-winner':
                self.store.db.execute('INSERT INTO caravan_encounters(cell,generation,kind,state_json,ready_at) '
                                      'VALUES(?,?,?,?,0)',
                                      (key, competing.pop(0), 'maghrib_8', caravans._dump(winning)))
            elif not lock and competing == ['postcommit-winner']:
                self.assertEqual(self.store.db._atomic_depth, 0)
                self.store.db.execute('UPDATE caravan_encounters SET generation=? WHERE cell=?',
                                      (competing.pop(0), key))
                self.store.db.commit()
            return original_read(key, lock=lock)
        with patch.object(self.manager, '_read', side_effect=read):
            self.assertIs(self.manager.start(Session(self.manager), CELL), room)
        self.assertEqual(competing, [])
        self.assertEqual(room.caravan_generation, 'postcommit-winner')
        self.assertEqual(room.caravan_state, winning)
        self.assertEqual(self.row()['generation'], 'postcommit-winner')

if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Caravans)
