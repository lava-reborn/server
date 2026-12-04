"""Approved Transmutation core through native quest and shared caravan requests.

Tests include the native passage gated by one-time activation.
Guard profiles and golden khopesh drops are separate pending reconstruction.
"""
import json
import random
import time
import unittest
from unittest.mock import patch
from contextlib import ExitStack

import caravans
import inventory
import items
import combat
import mobs
import progression
import quests
import rooms
import server
import storage
import transmutation as tm
import travel
import world
from test_bar_recovery import BarRecovery
from test_caravans import Session as CaravanVisitor, ClockLoop
from testkit import run_cases


class TransmutationCore(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BarRecovery.asyncSetUp
    asyncTearDown = BarRecovery.asyncTearDown
    def at(self, loc):
        self.s.loc=world.location(loc)
        self.s.room=self.rooms.get(self.s.room_key())
        self.s.pos=59*self.s.loc.width+7
        self.s.gx,self.s.gy=tm.NECROPOLIS_CELL
        if loc==tm.TOMB:
            tm.prepare_visit(self.s,self.store)

    def entered(self, **kwargs):
        self.s.room=self.rooms.get(self.s.room_key())
        tm.prepare_visit(self.s,self.store)
        self.store.save_position(self.s.char_id,self.s.loc.id,self.s.pos,
                                 self.s.gx,self.s.gy,False)
    npc = BarRecovery.npc
    take = BarRecovery.take
    finish = BarRecovery.finish

    def altar(self, loc=716):
        self.at(loc)
        self.s.pos = self.s.room.npc(self.npc(tm.ALTAR))[0]

    def unlocked(self):
        self.store.finish_quest(0, self.s.char_id, tm.ENTRANCE)

    def supply(self, figures=None, shards=10):
        for kind in (tm.FIGURES if figures is None else figures):
            self.s.inv.give_pieces(kind, 1)
        if shards:
            self.s.inv.give_pieces(tm.SHARDS, shards)
        self.s.count_bag()

    def accept(self, kind=tm.TRANSMUTATION, actor=tm.ALTAR):
        qid, acks = self.take(kind, actor)
        self.assertEqual(acks, [0])
        self.assertIsNotNone(qid)
        return qid

    def astro(self, *, active=False, level=14, contributor_level=0):
        # Chief10 remains ordinary loot at14;15 is the first grey cutoff.
        ch = self.s.character()
        for skill in range(len(ch.skill)):
            ch.set_skill(skill, level)
        ch.save(self.store)
        if active:
            self.store.take_quest(self.s.char_id, tm.ENTRANCE, {'obj_num':[0]}, False)
        self.manager = caravans.Caravans(self.rooms, self.store,
            marks={'6001,1707':'maghrib_8'}, placement_rng=random.Random(97))
        visitor = CaravanVisitor(self.manager)
        room = self.manager.start(visitor,(6001,1707))
        self.assertIsNotNone(room)
        self.assertIsNone(room.caravan_astroblema)
        rc = combat.room_combat(room,self.store)
        chief = next(m for m in rc.mobs.values()
                     if m.type_id in caravans.placement.BASHI_TYPES)
        chief.loot_level = contributor_level
        chief.hp = 0  # The lethal damage precedes the native kill handler.
        with patch('asyncio.get_running_loop',return_value=ClockLoop()):
            rc.kill(chief,None)
        eid = room.caravan_astroblema
        self.assertIsNotNone(eid)
        self.s.room, self.s.loc, self.s.on_map = room, room.loc, False
        self.s.pos = room.npc(eid)[0]
        self.s.gx, self.s.gy = 6001, 1707
        return room, eid

    async def test_public_map_activation_gates_entry_and_preserves_native_exit(self):
        self.assertEqual(world.location_at(*tm.NECROPOLIS_CELL),tm.NECROPOLIS)
        self.at(tm.NECROPOLIS)
        self.s.gx,self.s.gy=tm.NECROPOLIS_CELL
        self.s.pos=self.s.room.npc(self.npc(tm.PRIEST))[0]
        ch=self.s.character()
        for skill in range(len(ch.skill)):
            ch.set_skill(skill,1)
        ch.save(self.store)
        before=self.store.money(self.s.char_id)
        entry=quests.get(tm.REENTRY)
        self.assertFalse(self.s.quest_available(entry))
        self.assertNotEqual(self.take(tm.REENTRY,tm.PRIEST)[1],[0])
        # A saved passage taken before this gate cannot bypass activation.
        old_entry=self.store.take_quest(self.s.char_id,tm.REENTRY,entry.fresh_progress(),True)
        self.assertNotEqual(self.finish(old_entry,tm.PRIEST),[0])
        self.assertEqual(self.s.loc.id,tm.NECROPOLIS)
        self.assertEqual(self.store.money(self.s.char_id),before)
        qid=self.accept(tm.ENTRANCE,tm.PRIEST)
        self.assertNotEqual(self.finish(qid,tm.PRIEST),[0])
        self.s.inv.give_pieces(tm.EYE,1)
        self.assertEqual(self.finish(qid,tm.PRIEST),[0])
        self.assertNotIn(tm.EYE,self.s.inv.bag_pieces())
        self.assertTrue(self.store.quest_done(self.s.char_id,tm.ENTRANCE))
        self.assertNotEqual(self.take(tm.ENTRANCE,tm.PRIEST)[1],[0])
        self.assertTrue(self.s.quest_available(entry))
        self.assertEqual(self.finish(old_entry,tm.PRIEST),[0])
        self.assertEqual(self.s.loc.id,tm.TOMB)
        self.assertEqual(self.store.money(self.s.char_id),before)
        self.assertFalse(any(n.root==world.MOB for n in self.s.room.npcs.values()))
        self.assertIn(tm.ALTAR,{n.type_id for n in self.s.room.npcs.values()})
        self.assertTrue(travel.no_map(tm.TOMB))
        rec=travel.door(tm.TOMB,'a')
        self.assertEqual(rec['target_loc_id'],tm.NECROPOLIS)
        self.assertNotIn(self.s.pos,self.s.loc.obstacles)
        self.at(tm.NECROPOLIS)
        self.s.pos=self.s.room.npc(self.npc(tm.PRIEST))[0]
        qid=self.accept(tm.REENTRY,tm.PRIEST)
        self.assertEqual(self.finish(qid,tm.PRIEST),[0])
        self.altar()
        self.assertFalse(self.s.quest_available(quests.get(tm.TRANSMUTATION)))
        ch.set_skill(progression.SHOOTING,15)
        ch.save(self.store)
        self.assertTrue(self.s.quest_available(quests.get(tm.TRANSMUTATION)))

    async def test_inactive_astro_gives_fragments_without_eye(self):
        room,eid=self.astro()
        qid=self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertIn(self.s.inv.bag_pieces().get(tm.SHARDS),(1,2))
        self.assertNotIn(tm.EYE,self.s.inv.bag_pieces())

    async def test_grey_collector_without_eye_does_not_consume_shared_site(self):
        room,eid=self.astro(level=15)
        qid=self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        self.assertNotEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertTrue(self.manager.astroblema_available(room,eid))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertNotIn(tm.SHARDS,self.s.inv.bag_pieces())
        # The exact boundary below the cutoff still receives the normal1–2.
        ch=self.s.character()
        for skill in range(len(ch.skill)):
            ch.set_skill(skill,14)
        ch.save(self.store)
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertIn(self.s.inv.bag_pieces().get(tm.SHARDS),(1,2))

    async def test_grey_collector_can_receive_quest_eye_without_shards(self):
        room,eid=self.astro(level=17,active=True)
        qid=self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(tm.EYE),1)
        self.assertNotIn(tm.SHARDS,self.s.inv.bag_pieces())
        self.assertFalse(self.manager.astroblema_available(room))
        entrance=next(r['q_id'] for r in self.store.quests(self.s.char_id)
                      if r['type']==tm.ENTRANCE)
        self.at(tm.NECROPOLIS)
        self.s.pos=self.s.room.npc(self.npc(tm.PRIEST))[0]
        self.assertEqual(self.finish(entrance,tm.PRIEST),[0])
        self.assertTrue(self.store.quest_done(self.s.char_id,tm.ENTRANCE))

    async def test_low_collector_cannot_launder_high_contributor_but_can_take_eye(self):
        room,eid=self.astro(level=14,contributor_level=17)
        state=json.loads(self.manager._read('6001,1707')['state_json'])
        self.assertIs(state['astroblema']['shards_allowed'],False)
        qid=self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        self.assertNotEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertTrue(self.manager.astroblema_available(room,eid))
        self.store.take_quest(self.s.char_id,tm.ENTRANCE,{'obj_num':[0]},False)
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(tm.EYE),1)
        self.assertNotIn(tm.SHARDS,self.s.inv.bag_pieces())

    async def test_grey_owned_bank_eye_and_weight_refusal_preserve_site(self):
        room,eid=self.astro(level=17,active=True)
        qid=self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        # Check the final Eye-only reward before CAS under normal weight policy.
        with patch.object(server,'QUEST_ITEMS_PAST_WEIGHT',False), \
                patch.object(self.s,'over_weight',return_value=True) as weight:
            self.assertNotEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertEqual(weight.call_args.args[0],((tm.EYE,1),))
        self.assertTrue(self.manager.astroblema_available(room,eid))
        self.s.inv.create(tm.EYE,1,slot=inventory.BANK)
        self.assertNotEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertTrue(self.manager.astroblema_available(room,eid))
        self.assertEqual(quests.recovery_owned_counts(self.store,self.s.char_id,(tm.EYE,))[tm.EYE],1)

    async def test_active_fifteen_plus_recipe_activates_native_pack_without_kill_requirement(self):
        self.unlocked()
        self.altar()
        self.assertFalse(self.s.room.combat.mobs)
        qid=self.accept()
        rc=self.s.room.combat
        guards=[m for m in rc.mobs.values() if tm.is_guard(self.s.room,m)]
        self.assertEqual(len(guards),12)
        self.assertTrue(all(m.stats.level==18 and not m.stats.ranged for m in guards))
        self.assertEqual(sum(m.type_id==2039 and m.stats.role=='boss' for m in guards),1)
        self.assertEqual({(m.home,m.type_id) for m in guards},
                         {(c,t) for c,t in self.s.loc.spawns if t in tm.GUARDS})
        self.assertFalse(rc.bosses)  # Primarch has no invented clock window.
        self.supply()
        self.assertEqual(self.finish(qid,tm.ALTAR),[0])
        self.assertTrue(all(m.alive for m in guards))
        # Hand-in/cancel cannot remove current pursuers; a physical return is empty.
        tm.prepare_visit(self.s,self.store)
        self.assertFalse(rc.mobs)

    async def test_guard_spawn_precedes_authoritative_lenter_position(self):
        self.unlocked();self.altar();self.accept()
        guard=next(iter(self.s.room.combat.mobs.values()))
        self.s.pos=guard.home
        self.s.room=None
        self.rooms=rooms.Rooms(world.mob_types())
        self.s.resume_loading=False
        self.frames.clear()
        with patch.object(server,'ROOMS',self.rooms), \
                patch.object(self.s,'enter_room'),patch.object(server.CLANS,'entered'):
            self.s.cmd_lenter(dict(accept=1))
        room=self.rooms.get(tm.room_key(self.s))
        self.assertEqual(len(room.combat.mobs),12)
        self.assertNotEqual(self.s.pos,guard.home)
        self.assertNotIn(self.s.pos,{m.cell for m in room.combat.mobs.values()})
        frame=next(p for cmd,p in self.frames if cmd=='lenter')
        self.assertEqual(frame['pos'],self.s.pos)

    def native_scene_hooks(self):
        stack=ExitStack()
        stack.enter_context(patch.object(server,'ROOMS',self.rooms))
        stack.enter_context(patch.dict(server.ONLINE.by_char,{self.s.char_id:self.s}))
        stack.enter_context(patch.object(server.ONLINE,'add'))
        stack.enter_context(patch.object(server.PARTIES,'online'))
        stack.enter_context(patch.object(server.CLANS,'online'))
        stack.enter_context(patch.object(server.CLANS,'entered'))
        stack.enter_context(patch.object(self.s,'enter_location',
            server.Session.enter_location.__get__(self.s)))
        self.s.training_resume_char=self.s.char_id
        return stack

    async def test_real_membership_native_enter_location_and_lenter_activate_pack(self):
        self.unlocked();self.altar()
        old=self.s.room
        old.enter(self.s)
        self.assertIn(self.s,old.players)
        with self.native_scene_hooks():
            self.accept()
            self.assertNotIn(self.s,old.players)
            self.assertIsNone(self.s.room)
            self.s.cmd_lenter(dict(accept=1))
            self.assertIn(self.s,self.s.room.players)
            self.assertEqual(len(self.s.room.combat.mobs),12)
            self.assertTrue(self.s.room.combat.transmutation_visible)

    async def test_accepted_quest_lost_ack_still_leaves_membership_and_activates(self):
        self.unlocked();self.altar()
        old=self.s.room;old.enter(self.s)
        send=self.s.send
        broken=False
        def fail_ack(command,**params):
            nonlocal broken
            if command=='cmdAck' and not broken:
                broken=True
                raise OSError('socket failed after committed take')
            return send(command,**params)
        with self.native_scene_hooks(),patch.object(self.s,'send',side_effect=fail_ack):
            with self.assertRaises(OSError):
                self.s.cmd_q_st(dict(mob=self.npc(tm.ALTAR),
                    q_idx=quests.given_by(tm.ALTAR).index(tm.TRANSMUTATION)))
            self.assertTrue(self.store.has_quest(self.s.char_id,tm.TRANSMUTATION))
            self.assertNotIn(self.s,old.players)
            self.assertIsNone(self.s.room)
            self.s.cmd_lenter(dict(accept=1))
            self.assertEqual(len(self.s.room.combat.mobs),12)

    async def test_cancel_retake_reconnect_restart_keep_daily_guard_deaths(self):
        self.unlocked()
        self.altar()
        qid=self.accept()
        room=self.s.room;rc=room.combat
        victim=next(m for m in rc.mobs.values() if m.type_id==2038)
        rc.kill(victim,None)
        spot=tm.guard_spot(room,victim);cycle=victim.transmutation_cycle
        self.assertEqual(self.store.boss_kills([spot])[spot],cycle)
        room.players[self.s]=True
        self.frames.clear();self.s.cmd_q_ca(dict(q_id=qid))
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(len([m for m in rc.mobs.values() if m.alive]),11)
        # Replayed lenter cannot turn cancellation into an escape.
        tm.prepare_visit(self.s,self.store)
        self.assertEqual(len([m for m in rc.mobs.values() if m.alive]),11)
        self.s.combat.ap=17
        self.s.combat.last_hit=12345
        with patch.object(self.s,'enter_location',wraps=self.s.enter_location) as reload_scene:
            retaken=self.accept()
            reload_scene.assert_not_called()
        self.assertEqual(self.s.combat.ap,17)
        self.assertEqual(self.s.combat.last_hit,12345)
        self.s.cmd_q_ca(dict(q_id=retaken))
        room.leave(self.s)
        tm.prepare_visit(self.s,self.store)
        self.assertFalse(rc.mobs)
        self.accept()
        self.assertEqual(len(rc.mobs),11)
        # A rebuilt Rooms/RoomCombat is a restart's own authoritative read.
        self.rooms=rooms.Rooms(world.mob_types())
        self.entered()
        restored=self.s.room.combat
        self.assertEqual(len(restored.mobs),11)
        self.assertNotIn((victim.home,victim.type_id),
                         {(m.home,m.type_id) for m in restored.mobs.values()})
        self.assertEqual(self.store.boss_kills([spot])[spot],cycle)

    async def test_guard_claim_item_ground_rollback_and_stale_second_copy(self):
        rc,victim,ch=self.guard_reward()
        room=self.s.room
        spot=tm.guard_spot(room,victim)
        before=self.store.db.execute('SELECT COUNT(*) AS n FROM items').fetchone()['n']
        def fail(mob):
            self.store.create_item(combat.LOOT_OWNER,41,items.root_of(41))
            raise RuntimeError('loot insert fails after durable guard CAS')
        clock=ClockLoop()
        with patch('asyncio.get_running_loop',return_value=clock), patch.object(rc,'drop_loot',side_effect=fail):
            rc.kill(victim,None)
        pending=victim._corpse_timer
        self.assertIsNotNone(pending)
        self.assertFalse(pending.cancelled)
        self.assertFalse(getattr(victim,'_loot_materialized',False))
        self.assertFalse(self.store.boss_kills([spot]))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM items').fetchone()['n'],before)
        self.assertFalse(self.store.on_ground(combat.LOOT_OWNER))
        self.assertTrue(victim.xp_ledger)
        self.assertEqual(ch.skill[progression.SHOOTING][1],0)
        def recovered_drop(mob):
            return [self.store.create_item(combat.LOOT_OWNER,41,items.root_of(41))]
        with patch('asyncio.get_running_loop',return_value=clock), patch.object(rc,'drop_loot',side_effect=recovered_drop) as drop:
            clock.fire(pending)
        self.assertTrue(victim._corpse_done)
        self.assertIsNone(victim._corpse_timer)
        self.assertFalse(victim.xp_ledger)
        self.assertEqual(ch.skill[progression.SHOOTING][1],10)
        self.assertEqual(drop.call_count,1)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM items').fetchone()['n'],before+1)
        room.leave(self.s)
        tm.prepare_visit(self.s,self.store)  # Return keeps the successfully retried daily death.
        self.assertIn(spot,self.store.boss_kills([spot]))
        rows=self.store.on_ground(combat.LOOT_OWNER)
        self.assertTrue(rows)
        self.assertTrue(all((r['loc'],r['gx'],r['gy'])==room.key for r in rows))
        # A second stale in-memory actor cannot create another row or reroll.
        stale=mobs.Mob(999999,victim.type_id,victim.home)
        stale.transmutation_cycle=victim.transmutation_cycle
        stale.xp_ledger={'obsolete':[1]}
        with patch.object(rc,'drop_loot',side_effect=AssertionError('duplicate roll')):
            rc.materialize_loot(stale)
        self.assertEqual(self.store.on_ground(combat.LOOT_OWNER),rows)
        self.assertFalse(stale.xp_ledger)

    def guard_reward(self):
        self.unlocked();self.altar();self.accept()
        room=self.s.room;rc=room.combat
        room.players[self.s]=True
        ch=self.s.character()
        ch.set_skill(progression.SHOOTING,15)
        ch.save(self.store)
        victim=next(iter(rc.mobs.values()))
        victim.hp=0
        # A deterministic already-earned damage-time reward; settlement stays native.
        victim.xp_ledger={self.s.char_id:[1,0,progression.SHOOTING,None,
            {(progression.SHOOTING,None):[1,10]},self.s.char_id]}
        return rc,victim,ch

    def lost_guard_commit(self, *, committed=True):
        db,raw=self.store.db,self.store.db._db
        class LostCommit:
            failed=False
            def __getattr__(proxy,name):
                return getattr(raw,name)
            def commit(proxy):
                if getattr(db,'_atomic_depth',0) and not proxy.failed:
                    proxy.failed=True
                    if committed:
                        raw.commit()
                    else:
                        raw.rollback()
                    raise OSError('guard commit ACK lost')
                raw.commit()
        return patch.object(db,'_db',LostCommit())

    async def test_guard_own_lost_commit_recovers_ground_and_pays_xp_once(self):
        rc,victim,ch=self.guard_reward()
        clock=ClockLoop()
        def drop(mob):
            return [self.store.create_item(combat.LOOT_OWNER,41,items.root_of(41))]
        with patch('asyncio.get_running_loop',return_value=clock), \
                patch.object(rc,'drop_loot',side_effect=drop) as drops:
            with self.lost_guard_commit():
                rc.kill(victim,None)
            self.assertTrue(victim._loot_guard_commit_uncertain)
            self.assertTrue(victim.xp_ledger)
            self.assertEqual(ch.skill[progression.SHOOTING][1],0)
            self.assertTrue(tm.checkpoint_committed(rc,victim))
            original=[dict(r) for r in self.store.on_ground(combat.LOOT_OWNER)]
            self.assertEqual(len(original),1)
            pending=victim._corpse_timer
            with patch.object(rc,'recover_ground',wraps=rc.recover_ground) as recover:
                clock.fire(pending)
            self.assertEqual(recover.call_count,1)
            self.assertEqual(drops.call_count,1)
            self.assertEqual([dict(r) for r in self.store.on_ground(combat.LOOT_OWNER)],original)
            self.assertFalse(victim.xp_ledger)
            self.assertFalse(victim._loot_guard_commit_uncertain)
            self.assertEqual(ch.skill[progression.SHOOTING][1],10)
            self.assertEqual(progression.Character.load(self.store,self.s.char_id)
                             .skill[progression.SHOOTING][1],10)
            pending.callback(*pending.args)
            rc.kill(victim,None)
            self.assertEqual(ch.skill[progression.SHOOTING][1],10)
            self.assertEqual(drops.call_count,1)

    async def test_guard_rollback_then_other_marker_winner_cannot_pay_old_xp(self):
        rc,victim,ch=self.guard_reward()
        clock=ClockLoop()
        with patch('asyncio.get_running_loop',return_value=clock), \
                patch.object(rc,'drop_loot',return_value=[]), \
                patch.object(tm.secrets,'randbits',side_effect=[101,202]):
            with self.lost_guard_commit(committed=False):
                rc.kill(victim,None)
            self.assertTrue(victim._loot_guard_commit_uncertain)
            self.assertFalse(self.store.boss_kills([tm.guard_spot(self.s.room,victim)]))
            other=mobs.Mob(victim.eid+100000,victim.type_id,victim.home)
            other.transmutation_cycle=victim.transmutation_cycle
            with storage.atomic(self.store.db):
                self.assertTrue(tm.checkpoint(rc,other))
            self.assertTrue(tm.checkpoint_committed(rc,other))
            self.assertFalse(tm.checkpoint_committed(rc,victim))
            with patch.object(rc,'drop_loot',side_effect=AssertionError('already paid guard')):
                clock.fire(victim._corpse_timer)
            self.assertTrue(victim._corpse_done)
            self.assertFalse(victim.xp_ledger)
            self.assertEqual(ch.skill[progression.SHOOTING][1],0)
            self.assertEqual(self.store.on_ground(combat.LOOT_OWNER),[])

    async def test_guard_refused_checkpoint_lost_empty_commit_never_preserves_xp(self):
        rc,victim,ch=self.guard_reward()
        other=mobs.Mob(victim.eid+100000,victim.type_id,victim.home)
        other.transmutation_cycle=victim.transmutation_cycle
        with storage.atomic(self.store.db):
            self.assertTrue(tm.checkpoint(rc,other))
        clock=ClockLoop()
        with patch('asyncio.get_running_loop',return_value=clock), \
                patch.object(rc,'drop_loot',side_effect=AssertionError('duplicate roll')):
            with self.lost_guard_commit():
                rc.kill(victim,None)
            self.assertFalse(getattr(victim,'_loot_guard_commit_uncertain',False))
            self.assertIsNone(getattr(victim,'transmutation_loot_attempt',None))
            clock.fire(victim._corpse_timer)
            self.assertFalse(victim.xp_ledger)
            self.assertEqual(ch.skill[progression.SHOOTING][1],0)
            self.assertEqual(self.store.on_ground(combat.LOOT_OWNER),[])
            self.assertTrue(tm.checkpoint_committed(rc,other))

    async def test_guard_marker_read_failure_retries_without_losing_empty_loot_xp(self):
        rc,victim,ch=self.guard_reward()
        clock=ClockLoop()
        with patch('asyncio.get_running_loop',return_value=clock), \
                patch.object(rc,'drop_loot',return_value=[]) as drops:
            with self.lost_guard_commit():
                rc.kill(victim,None)
            first=victim._corpse_timer
            with patch.object(self.store,'boss_kills',side_effect=OSError('read unavailable')):
                clock.fire(first)
            self.assertTrue(victim._loot_guard_commit_uncertain)
            self.assertTrue(victim.xp_ledger)
            self.assertFalse(getattr(victim,'_loot_materialized',False))
            self.assertEqual(ch.skill[progression.SHOOTING][1],0)
            clock.fire(victim._corpse_timer)
            self.assertFalse(victim._loot_guard_commit_uncertain)
            self.assertFalse(victim.xp_ledger)
            self.assertEqual(ch.skill[progression.SHOOTING][1],10)
            self.assertEqual(drops.call_count,1)
            self.assertEqual(self.store.on_ground(combat.LOOT_OWNER),[])

    async def test_death_ground_survives_resurrection_reentry_restart_and_daily_boundary(self):
        self.unlocked();self.altar();self.accept()
        room=self.s.room;rc=room.combat
        oldkey=room.key
        old_cycle=int(self.s.day_start())
        thing=self.s.inv.create(41)
        # The real death/drop/resurrection path, with deterministic choice of loss.
        with patch('time.time',return_value=old_cycle+86398), \
                patch('combat.death_losses',return_value=[(thing,1)]):
            self.s.combat.die(None)
        row=self.store.item(thing['uniq'])
        self.assertEqual(row['char_id'],combat.LOOT_OWNER)
        rows=self.store.on_ground(combat.LOOT_OWNER)
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['loc'],rows[0]['gx'],rows[0]['gy']),oldkey)
        with patch('time.time',return_value=old_cycle+86402):
            self.s.combat.resurrect(dict(res_type=0))
            self.assertFalse(self.s.combat.dead)
            self.at(tm.TOMB)
            self.assertEqual(self.s.room.key,oldkey)
            self.assertEqual(len(self.s.room.combat.mobs),12)
            other=self.case.players[1]
            other.loc=self.s.loc
            self.assertNotEqual(tm.room_key(other),oldkey)
            reopened=rooms.Rooms(world.mob_types())
            _,count=combat.restore_ground(reopened,self.store)
            self.assertEqual(count,1)
            private=reopened.get(oldkey)
            self.assertTrue(private.combat.loot)
            self.assertFalse(reopened.get(tm.room_key(other)).combat)

    async def test_legacy_recipe_below_level_or_without_activation_cannot_hand_in(self):
        self.unlocked();self.altar();self.supply();qid=self.accept()
        ch=self.s.character()
        for skill in range(len(ch.skill)):
            ch.set_skill(skill,1)
        ch.save(self.store)
        before=self.s.inv.bag_pieces();purse=self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid,tm.ALTAR),[0])
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.assertEqual(self.store.money(self.s.char_id),purse)
        ch.set_skill(progression.SHOOTING,15);ch.save(self.store)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=? AND type=?',
                              (self.s.char_id,tm.ENTRANCE));self.store.db.commit()
        self.assertNotEqual(self.finish(qid,tm.ALTAR),[0])
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.assertEqual(self.store.money(self.s.char_id),purse)

    async def test_complete_recipe_pays_exactly_three_gold_and_replay_does_not_pay(self):
        self.unlocked()
        self.altar()
        self.supply()
        voucher = self.s.inv.create(2186)
        before_voucher = dict(self.store.item(voucher['uniq']))
        before = self.store.money(self.s.char_id)
        qid = self.accept()
        self.assertEqual(self.finish(qid, tm.ALTAR), [0])
        self.assertEqual(self.store.money(self.s.char_id), (before[0], before[1]+300))
        for kind in (*tm.FIGURES, tm.SHARDS):
            self.assertNotIn(kind, self.s.inv.bag_pieces())
        self.assertEqual(dict(self.store.item(voucher['uniq'])), before_voucher)
        self.assertNotEqual(self.finish(qid, tm.ALTAR), [0])
        self.assertEqual(self.store.money(self.s.char_id), (before[0], before[1]+300))

    async def test_needs_five_different_figures_not_five_copies_and_ten_shards(self):
        self.unlocked()
        self.altar()
        self.supply(figures=(*tm.FIGURES[:-1],tm.FIGURES[0]))
        qid = self.accept()
        before, purse = self.s.inv.bag_pieces(), self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid,tm.ALTAR),[0])
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.assertEqual(self.store.money(self.s.char_id),purse)
        self.s.inv.give_pieces(tm.FIGURES[-1],1)
        self.s.inv.take_pieces(tm.SHARDS,1)
        before = self.s.inv.bag_pieces()
        self.assertNotEqual(self.finish(qid,tm.ALTAR),[0])
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.s.inv.give_pieces(tm.SHARDS,1)
        self.assertEqual(self.finish(qid,tm.ALTAR),[0])

    async def test_daily_limit_rechecks_stale_journal_and_next_reset(self):
        self.unlocked()
        self.altar()
        self.supply()
        qid = self.accept()
        quest = quests.get(tm.TRANSMUTATION)
        # A legacy/admin duplicate is not another daily entitlement.
        duplicate = self.store.take_quest(self.s.char_id,tm.TRANSMUTATION,quest.fresh_progress(),False)
        before = self.store.money(self.s.char_id)
        self.assertEqual(self.finish(qid,tm.ALTAR),[0])
        self.supply()
        pieces = self.s.inv.bag_pieces()
        for loc in (716,716):
            self.altar(loc)
            self.assertNotEqual(self.finish(duplicate,tm.ALTAR),[0])
            self.assertEqual(self.s.inv.bag_pieces(),pieces)
            self.assertEqual(self.store.money(self.s.char_id),(before[0],before[1]+300))
        after_reset = self.s.day_start()+86400+1
        with patch('time.time',return_value=after_reset):
            self.assertEqual(self.finish(duplicate,tm.ALTAR),[0])
        self.assertEqual(self.store.money(self.s.char_id),(before[0],before[1]+600))

    async def test_money_publication_failure_rolls_back_six_inputs_history_and_purse(self):
        self.unlocked()
        self.altar()
        self.supply()
        qid = self.accept()
        before, purse = self.s.inv.bag_pieces(), self.store.money(self.s.char_id)
        with patch.object(self.s,'push_money',side_effect=RuntimeError('after currency save')):
            self.assertNotEqual(self.finish(qid,tm.ALTAR),[0])
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.assertEqual(self.store.money(self.s.char_id),purse)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(self.s.char_id,tm.TRANSMUTATION))
        self.assertEqual(self.finish(qid,tm.ALTAR),[0])

    async def test_shared_astro_native_q_co_gives_one_claim_and_personal_eye(self):
        room,eid = self.astro(active=True)
        qid = self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        counts = self.s.inv.bag_pieces()
        self.assertIn(counts.get(tm.SHARDS),(1,2))
        self.assertEqual(counts.get(tm.EYE),1)
        self.assertIsNone(room.caravan_astroblema)
        before = self.s.inv.bag_pieces()
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.assertFalse(self.manager.astroblema_available(room))
        raw = self.manager._read('6001,1707')
        self.assertTrue(json.loads(raw['state_json'])['astroblema']['claimed'])

    async def test_astro_reward_failure_rolls_back_shared_cas_eye_and_journal(self):
        room,eid = self.astro(active=True)
        qid = self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        raw = self.manager._read('6001,1707')['state_json']
        give = self.s.inv.give_pieces
        def fail_shards(kind,count):
            if kind==tm.SHARDS:
                raise RuntimeError('shard insertion failed after personal Eye')
            return give(kind,count)
        with patch.object(self.s.inv,'give_pieces',side_effect=fail_shards):
            self.assertNotEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertEqual(self.manager._read('6001,1707')['state_json'],raw)
        self.assertEqual(room.caravan_astroblema,eid)
        self.assertFalse(set((tm.EYE,tm.SHARDS)) & self.s.inv.bag_pieces().keys())
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])

    async def test_astro_with_owned_bank_eye_does_not_copy_eye(self):
        room,eid = self.astro()
        self.s.inv.create(tm.EYE,1,slot=inventory.BANK)
        self.store.take_quest(self.s.char_id,tm.ENTRANCE,{'obj_num':[0]},False)
        qid = self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        self.assertEqual(self.finish(qid,tm.ASTROBLEMA),[0])
        self.assertNotIn(tm.EYE,self.s.inv.bag_pieces())
        self.assertEqual(quests.recovery_owned_counts(self.store,self.s.char_id,(tm.EYE,))[tm.EYE],1)

    async def test_chief_chance_scanner_cap_and_no_ordinary_or_level_multiplier(self):
        class Dice:
            def __init__(self,value,index=0):self.value,self.index,self.rolls=value,index,0
            def random(self):self.rolls+=1;return self.value
            def choice(self,values):return values[self.index]
        for chief in tm.CHIEFS:
            for scanner,chance in ((1,.5),(2,1.0),(3,1.0),(20,1.0)):
                for index,figure in enumerate(tm.FIGURES):
                    self.assertEqual(tm.loot(chief,Dice(chance-0.00001,index),scanner_multiplier=scanner),[(figure,1)])
                self.assertEqual(tm.loot(chief,Dice(chance),scanner_multiplier=scanner),[])
        for kind in (1949,1930,2041,2457):
            dice=Dice(0)
            self.assertEqual(tm.loot(kind,dice,scanner_multiplier=3),[])
            self.assertEqual(dice.rolls,0)


if __name__=='__main__':
    run_cases(TransmutationCore)
