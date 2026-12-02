"""A durable excavation remains visible to nobody after ACK delivery fails."""
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest

import transmutation as tm
from test_transmutation import TransmutationCore
from testkit import run_cases


class AstroPublication(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=TransmutationCore.asyncSetUp
    asyncTearDown=TransmutationCore.asyncTearDown
    at=TransmutationCore.at
    entered=TransmutationCore.entered
    npc=TransmutationCore.npc
    take=TransmutationCore.take
    finish=TransmutationCore.finish
    accept=TransmutationCore.accept
    astro=TransmutationCore.astro

    async def test_committed_claim_is_hidden_for_other_player_after_sender_send_error(self):
        room,eid=self.astro(active=True)
        qid=self.accept(tm.EXCAVATION,tm.ASTROBLEMA)
        frames=[]
        class Viewer:
            pid=12345
            writer=NS(is_closing=lambda:False)
            def send(self,cmd,**params):frames.append((cmd,params))
        viewer=Viewer();room.players[viewer]=True
        try:
            with patch.object(self.s,'send',side_effect=OSError('connection lost after COMMIT')):
                with self.assertRaises(OSError):
                    self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
            self.assertIsNone(self.store.quest(qid))
            self.assertFalse(self.manager.astroblema_available(room))
            self.assertIsNone(room.caravan_astroblema)
            self.assertNotIn(eid,room.npcs)
            self.assertIn(('lch',{'lostUser':eid}),frames)
            self.assertEqual(self.s.inv.bag_pieces().get(tm.EYE),1)
            self.assertIn(self.s.inv.bag_pieces().get(tm.SHARDS),(1,2))
            before=self.s.inv.bag_pieces()
            self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
            self.assertEqual(self.s.inv.bag_pieces(),before)
        finally:
            room.players.pop(viewer,None)


if __name__=='__main__':run_cases(AstroPublication)
