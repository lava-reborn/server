"""Execute the existing owner stop packet used by camel immobilisation."""
import os
import sys
import unittest
from types import SimpleNamespace as NS
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'server'))
import widescreen as w
from avm_test import execute
from testkit import run_cases


class CamelMovementClient(unittest.TestCase):
    def test_owner_position_only_stop_preserves_bar_latch_and_command_fifo(self):
        events, calls = [], []
        cells = {101: NS(busy=True), 121: NS(busy=False)}
        walker = NS(prevNumPos=101, numPos=101, finishPos=161)
        walker.breakMove = lambda pos: (calls.append(('stop',pos)),setattr(walker,'numPos',pos))
        item = NS(active=True, healing=True, coolDownBlock=True, useFireArm=True)
        item.breakAction = lambda: self.fail('immobilisation must not release an accepted action')
        loc = NS(getWalker=lambda ident: walker if not ident else None,
                 getCellFromNumber=cells.get, dispatchEvent=events.append,
                 master=NS(gamer=NS(itemActivator=item)))
        loc.skipCall = lambda *a: self.fail('unsolicited stop must not consume cmdAck FIFO')
        execute(w.fn_action_cancel().assemble(),dict(this=loc,
                obj=NS(param=dict(pos=121,moving=1))))
        self.assertEqual(calls,[('stop',121)])
        self.assertEqual((walker.numPos,walker.finishPos),(121,121))
        self.assertFalse(cells[101].busy)
        self.assertTrue(cells[121].busy)
        self.assertEqual(events,[])
        self.assertTrue(item.active and item.healing and item.coolDownBlock and item.useFireArm)


if __name__=='__main__':
    run_cases(CamelMovementClient)
