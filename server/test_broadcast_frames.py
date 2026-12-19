"""One fanout shares immutable wire bytes without sharing recipient permissions."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import protocol
import server
from test_release_battle import BattleFixes
from testkit import run_cases


class FrameBatches(unittest.TestCase):
    def test_move_cache_tracks_path_content_phase_and_wire_types(self):
        batch = protocol.FrameBatch()
        fields = dict(id=14, path=[5, 6], step_ms=17)
        first = batch.frame('userMove', fields)
        self.assertIs(first, batch.frame('userMove', dict(fields, path=[5, 6])))
        fields['path'][1] = 7
        for variant in (fields, dict(fields, step_ms=18), dict(fields, id=0),
                        dict(fields, path=[5, protocol.Hex(7)]), dict(fields, path=[5, True]),
                        dict(fields, path=list(range(65))), dict(fields, ap=12),
                        dict(step_ms=17, path=[5, 6], id=14)):
            self.assertEqual(batch.frame('userMove', variant), protocol.frame('userMove', **variant))
        self.assertEqual(len(batch.frames), 4)

    def test_move_viewers_get_independent_paths_and_keep_step_phase(self):
        import rooms
        path = [4, 5, 6]
        render = rooms.viewer_frame('userMove', dict(id=17, path=path, step_ms=17))
        mine = render(NS(pid=17))[1]
        self.assertEqual(mine, dict(id=0, path=path, step_ms=17))
        mine['path'].clear()
        self.assertEqual(path, [4, 5, 6])
        self.assertEqual(render(NS(pid=18))[1], dict(id=17, path=path, step_ms=17))

    def test_integer_key_tracks_field_names_and_updated_values(self):
        batch = protocol.FrameBatch()
        params = dict(target=42, dmg=17)
        first = batch.frame('faHit', params)
        params['dmg'] = 0
        for fields in (params, dict(target=42, sdmg=17), dict(target=42, dmg=False)):
            self.assertEqual(batch.frame('faHit', fields), protocol.frame('faHit', **fields))
        self.assertIs(batch.frame('faHit', dict(target=42, dmg=17)), first)

    def test_viewer_replacements_do_not_leak_between_recipients(self):
        import rooms
        source = dict(id=protocol.Hex(42), target=42, other=43, flag=True, recovery_ms=42)
        shape = rooms.viewer_frame('event', source)
        first = shape(NS(pid=42))[1]
        self.assertEqual(first, dict(id=0, target=0, other=43, flag=True, recovery_ms=42))
        first['other'] = -1
        second = shape(NS(pid=43))[1]
        self.assertEqual(second, dict(source, other=0))
        self.assertIs(type(second['id']), protocol.Hex)
        self.assertIs(shape(NS(pid=1))[1]['flag'], True)
        self.assertEqual(rooms.viewer_frame('message', dict(text='hello'))(NS())[1], dict(text='hello'))

    def test_exact_wire_types_order_negative_zero_and_mutable_fallback(self):
        batch = protocol.FrameBatch()
        values = (0,1,True,False,0.,-0.,float('inf'),float('nan'),
                  '1',protocol.Str('1'),protocol.Hex(1),protocol.BigUInt('1'),
                  ['a','b'],[1,2],None)
        for value in values:
            for params in (dict(id=value,pos=1),dict(pos=1,id=value)):
                self.assertEqual(batch.frame('sample',params),protocol.frame('sample',**params))
        changed = dict(path=[1,2])
        first = batch.frame('userMove',changed)
        changed['path'].append(3)
        self.assertNotEqual(batch.frame('userMove',changed),first)
        self.assertEqual(batch.frame('userMove',changed),protocol.frame('userMove',**changed))

    def test_cache_is_local_bounded_and_does_not_change_returned_bytes(self):
        batch = protocol.FrameBatch()
        saved = batch.frame('faHit',dict(id=1,dmg=10))
        self.assertIs(batch.frame('faHit',dict(id=1,dmg=10)),saved)
        for i in range(1000):
            params = dict(id=i,dmg=i)
            self.assertEqual(batch.frame('faHit',params),protocol.frame('faHit',**params))
        self.assertEqual(len(batch.frames),64)
        budget = protocol.FrameBatch()
        for i in range(100):
            budget.frame('userMsg',dict(id=i,entry=protocol.Str('x'*4096)))
        self.assertLessEqual(budget.bytes,256*1024)
        self.assertEqual(saved,protocol.frame('faHit',id=1,dmg=10))
        self.assertEqual(protocol.FrameBatch().frames,{})
        batch.frame('userMsg',dict(entry='x'*5000))
        batch.frame('large',{str(i):i for i in range(33)})
        self.assertEqual(len(batch.frames),64)


class BroadcastFrames(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BattleFixes.asyncSetUp
    asyncTearDown = BattleFixes.asyncTearDown

    async def test_mob_route_shared_only_after_recipient_filters(self):
        a, b, c = self.players
        a.training_ground = object()
        self.addCleanup(setattr, a, 'training_ground', None)
        for peer in self.players:
            peer.writer.frames.clear()
        def filter_move(owner, command, fields):
            fields['path'].pop()
            return fields
        route = dict(id=101, path=[20, 21, 22], step_ms=0)
        with patch.object(server.training_ground, 'outgoing', side_effect=filter_move), \
                patch.object(protocol, 'frame', wraps=protocol.frame) as encode:
            self.room.broadcast(('userMove', route))
        self.assertEqual(encode.call_count, 2)
        self.assertEqual(a.writer.frames, [('userMove', dict(route, path=[20, 21]))])
        self.assertEqual(route['path'], [20, 21, 22])
        for peer in (b, c):
            self.assertEqual(peer.writer.frames, [('userMove', route)])

    async def test_shot_and_hit_keep_each_viewers_ids_and_event_order(self):
        shooter, target, observer = self.players
        for peer in self.players:
            peer.writer.frames.clear()
        self.room.broadcast(('faShot', dict(id=shooter.pid, status=1, recovery_ms=225)))
        self.room.broadcast(('faHit', dict(target=target.pid, dmg=17, sdmg=3, crit=0)))
        self.room.broadcast(('faShot', dict(id=shooter.pid, status=0)))
        for peer, actor_id, target_id in ((shooter, 0, target.pid), (target, shooter.pid, 0),
                                          (observer, shooter.pid, target.pid)):
            self.assertEqual(peer.writer.frames, [
                ('faShot', dict(id=actor_id, status=1, recovery_ms=225)),
                ('faHit', dict(target=target_id, dmg=17, sdmg=3, crit=0)),
                ('faShot', dict(id=actor_id, status=0)),
            ])

    async def test_list_payload_skips_batch_and_still_uses_viewer_ids(self):
        a, b, c = self.players
        for peer in self.players:
            peer.writer.frames.clear()
        with patch.object(protocol.FrameBatch, 'frame', side_effect=AssertionError('mutable frame')):
            self.room.broadcast(('userMove', dict(id=a.pid, path=[1, 2])), exclude=c)
        self.assertEqual(a.writer.frames, [('userMove', dict(id=0, path=[1, 2]))])
        self.assertEqual(b.writer.frames, [('userMove', dict(id=a.pid, path=[1, 2]))])
        self.assertFalse(c.writer.frames)

    async def test_native_fanout_encodes_only_self_and_remote_variants(self):
        actor = self.players[0]
        for peer in self.players:
            peer.writer.frames.clear()
        with patch.object(protocol,'frame',wraps=protocol.frame) as encode:
            self.room.broadcast(('faShot',dict(id=actor.pid,status=1)))
        self.assertEqual(encode.call_count,2)
        for peer in self.players:
            self.assertEqual(peer.writer.frames,[('faShot',dict(id=0 if peer is actor else actor.pid,status=1))])

    async def test_blacklist_and_private_filters_are_checked_for_each_recipient(self):
        a,b,c = self.players
        b.chat_blacklist = NS(blocks_frame=lambda params:True)
        for peer in self.players:
            peer.writer.frames.clear()
        self.room.broadcast(('userMsg',dict(group=0,entry=protocol.Str('hello'))))
        self.assertEqual(b.writer.frames,[])
        self.assertEqual(len(a.writer.frames),1)
        self.assertEqual(len(c.writer.frames),1)
        for peer in self.players:
            peer.writer.frames.clear()
        self.room.broadcast(lambda viewer: ('faShot',dict(id=1)) if viewer is c else None)
        self.assertEqual(a.writer.frames,[])
        self.assertEqual(b.writer.frames,[])
        self.assertEqual(c.writer.frames,[('faShot',dict(id=1))])

    async def test_training_transform_and_overridden_send_do_not_bypass_their_policy(self):
        a,b,c = self.players
        a.training_ground = object()
        self.addCleanup(setattr,a,'training_ground',None)
        b.send = lambda command,**params: b.writer.frames.append(('custom',params))
        for peer in self.players:
            peer.writer.frames.clear()
        with patch.object(server.training_ground,'outgoing',return_value=dict(id=42,status=9)):
            self.room.broadcast(('faShot',dict(id=c.pid,status=1)))
        self.assertEqual(a.writer.frames,[('faShot',dict(id=42,status=9))])
        self.assertEqual(b.writer.frames,[('custom',dict(id=c.pid,status=1))])
        self.assertEqual(c.writer.frames,[('faShot',dict(id=0,status=1))])


if __name__ == '__main__':
    run_cases(FrameBatches,BroadcastFrames)
