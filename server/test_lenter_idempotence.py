"""Repeated location-load acceptance must not refill or restart a live body."""
import asyncio
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import combat
import mobs
import rooms
import server
from test_release_battle import BattleFixes
from testkit import run_cases


class LenterIdempotence(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=BattleFixes()
        await self.case.asyncSetUp()
        self.s,self.other,self.viewer=self.case.players
        self.room,self.rc,self.store=self.case.room,self.case.rc,self.case.store
        self.manager=rooms.Rooms(server.MOB_TYPES)
        self.manager.rooms[self.room.loc.id]=self.room
        self.enterContext(patch.object(server,'ROOMS',self.manager))
        self.enterContext(patch.object(server,'ONLINE',rooms.Directory()))
        self.enterContext(patch.object(server,'PARTIES',NS(online=Mock(),party_of=lambda s:None)))
        self.enterContext(patch.object(server,'CLANS',NS(online=Mock(),entered=Mock())))
        self.enterContext(patch.object(server,'broadcast_online_count',Mock()))
        # Membership must be established by the actual enter_room -> Room.enter
        # transitions, rather than a fixture's directly filled players mapping.
        for seat in self.case.players:
            self.room.leave(seat)
            seat.room=None
            seat.training_resume_char=seat.char_id
            seat.enter_room()
        for seat in self.case.players:
            seat.writer.frames.clear()

    async def asyncTearDown(self):
        if self.rc.timer:
            self.rc.timer.cancel()
        await self.case.asyncTearDown()

    def frames(self, kind):
        return [p for cmd,p in self.s.writer.frames if cmd==kind]

    def state(self):
        f=self.s.combat
        return (f.ap,f.regen_at,f.last_hit,f.foes.copy(),self.s.pos,self.s.walk,
                f.aim,f.strike,f.healing,f.reloading,f.action_revision,
                f.dead,self.s.char.hp,self.s.char.sp,self.rc.timer)

    async def test_duplicate_preserves_resources_actions_aggression_and_membership(self):
        f=self.s.combat
        f.ap=3
        f.regen_at=combat.now()+2
        f.last_hit=combat.now()
        f.foes.add(self.other.pid)
        self.other.combat.foes.add(self.s.pid)
        other_foes=self.other.combat.foes.copy()
        self.s.char.hp,self.s.char.sp=23,19
        loop=asyncio.get_running_loop()
        f.aim=loop.call_later(30,lambda:None)
        f.healing=loop.call_later(30,lambda:None)
        mob=mobs.Mob(150,1,100)
        mob.target=f
        self.rc.mobs[mob.eid]=mob
        before=self.state()
        for _ in range(3):
            self.s.cmd_lenter(dict(accept=1))
            self.assertEqual(self.state(),before)
            self.assertIs(mob.target,f)
            self.assertEqual(self.other.combat.foes,other_foes)
            self.assertIn(self.s,self.room.players)
        self.assertEqual(self.frames('lenter'),[])
        self.assertEqual(self.frames('cmdAck'),[])
        self.assertEqual([p['ap'] for p in self.frames('c_ap')],[3,3,3])
        self.assertFalse(any(c=='lch' and 'newUser' in p for c,p in self.other.writer.frames))
        self.assertFalse(f.aim.cancelled())
        self.assertFalse(f.healing.cancelled())

    async def test_duplicate_during_a_walk_does_not_choose_new_cell_or_cancel_route(self):
        with self.case.at(100):
            self.s.move_in_location(dict(path=[0,1,2,22,42]))
            before=self.state()
            reservation=self.case.clock.walks[id(self.s)]
            self.s.writer.frames.clear()
            self.s.cmd_lenter(dict(accept=1))
            self.assertEqual(self.state(),before)
            self.assertIs(self.case.clock.walks[id(self.s)],reservation)
            self.assertEqual(self.frames('lenter'),[])
            self.assertEqual(self.frames('userMove'),[])

    async def test_reconnect_loading_retains_existing_lenter_snapshot_path_without_refill(self):
        f=self.s.combat
        self.s.resume_loading=True
        f.ap=4
        f.last_hit=combat.now()
        f.regen_at=combat.now()+2
        f.foes.add(self.other.pid)
        before=self.state()
        self.s.cmd_lenter(dict(accept=1))
        self.assertEqual(self.state(),before)
        self.assertFalse(self.s.resume_loading)
        self.assertEqual(len(self.frames('lenter')),1)
        self.assertEqual([p['ap'] for p in self.frames('c_ap')],[4])
        self.assertTrue(any(p.get('newUser')==self.other.pid for p in self.frames('lch')))
        self.assertFalse(any(c=='lch' and 'newUser' in p for c,p in self.other.writer.frames))
        self.s.writer.frames.clear()
        self.s.cmd_lenter(dict(accept=1))
        self.assertEqual(self.state(),before)
        self.assertEqual(self.frames('lenter'),[])

    async def test_real_lcall_leaves_membership_then_first_lenter_enters_and_initialises(self):
        self.s.combat.ap=3
        self.s.combat.last_hit=combat.now()
        self.s.enter_location()
        self.assertIsNone(self.s.room)
        self.assertNotIn(self.s,self.room.players)
        self.assertEqual(len(self.frames('lcall')),1)
        self.s.writer.frames.clear()
        self.s.cmd_lenter(dict(accept=1))
        self.assertIs(self.s.room,self.room)
        self.assertIn(self.s,self.room.players)
        self.assertEqual(self.s.combat.ap,self.s.combat.ap_max)
        self.assertEqual(self.s.combat.last_hit,-1e9)
        self.assertEqual(len(self.frames('lenter')),1)
        self.assertTrue(any(c=='lch' and p.get('newUser')==self.s.pid
                            for c,p in self.other.writer.frames))

    async def test_duplicate_cannot_revive_a_dead_character_or_refill_its_ap(self):
        f=self.s.combat
        f.dead=True
        f.ap=1
        self.s.char.hp=0
        self.s.char.sp=7
        before=self.state()
        self.s.cmd_lenter(dict(accept=1))
        self.assertEqual(self.state(),before)
        self.assertTrue(f.dead)
        self.assertEqual(self.frames('lenter'),[])
        self.assertTrue(any(p.get('dead')==0 for p in self.frames('lch')))


if __name__=='__main__':
    run_cases(LenterIdempotence)
