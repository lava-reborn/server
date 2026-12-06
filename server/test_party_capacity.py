"""Ten-member native rosters and competing invitation acceptance."""
from types import SimpleNamespace as NS
import unittest

import party
import rooms
from testkit import run_cases


class PartyCapacity(unittest.TestCase):
    def test_ten_members_and_pending_eleventh_cannot_overfill_the_group(self):
        players = {}
        for cid in range(1, 13):
            frames = []
            players[cid] = NS(char_id=cid, pid=rooms.player_id(cid), nick=str(cid), closed=False,
                              writer=NS(is_closing=lambda: False), frames=frames,
                              send=lambda cmd, _frames=frames, **p: _frames.append((cmd, p)))
        groups = party.Parties(NS(by_pid=lambda pid: players.get(pid - rooms.PLAYER_ID_BASE)))
        lead = players[1]
        for cid in range(2, 10):
            groups.invite(lead, players[cid].pid)
            groups.answer(players[cid], True)
        groups.invite(lead, players[10].pid)
        groups.invite(lead, players[11].pid)
        groups.answer(players[10], True)
        groups.answer(players[11], True)
        group = groups.party_of(lead)
        self.assertEqual(group.members, list(range(1, 11)))
        self.assertIsNone(groups.party_of(players[11]))
        self.assertEqual(players[11].frames[-1], ('cmdAck', {'res': party.RES_REFUSED}))
        groups.invite(lead, players[12].pid)
        self.assertEqual(lead.frames[-1], ('cmdAck', {'res': party.RES_CANT_INVITE}))
        groups.send_list(players[10])
        roster = players[10].frames[-1]
        self.assertEqual(roster[0], 'p_m')
        self.assertEqual(len(roster[1]['list']), 10)
        self.assertEqual(roster[1]['list'][-1], 0)
        groups.leave(players[5])
        groups.invite(lead, players[11].pid)
        groups.answer(players[11], True)
        self.assertEqual(len(group.members), 10)
        self.assertIn(11, group.members)
        self.assertNotIn(5, group.members)


if __name__ == '__main__':
    run_cases(PartyCapacity)
