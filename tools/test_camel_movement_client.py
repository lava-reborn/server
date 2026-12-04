"""Execute native camel stop and target-specific cold-weapon AP patches."""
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


    def strike_fixture(self, *, free=True, mob=True, root=5, ap=0):
        item = NS(rootID=root, **{'__className': 'MeleeWeapon'},
                  getAP=lambda *_: 5 if root == -1 else 12)
        target = NS(isMob=mob, freeMeleeTarget=free, playerInfo=NS(persType=4088))
        master = NS(getPlayer=lambda _id: target, currentLocation=NS(warStatus=True))
        kinds = NS(COLD_ARM=5, FIRE=4, HEAL_ITEM=2, USE_IDLE=1, USE_TARGET=2)
        glob = NS(lol=NS(core=NS(Master=NS(getInstance=lambda: master), objects=NS(Item=kinds))))
        activator = NS(gamer=NS(equipment=NS(primaryItem=item), apManager=NS(ap=ap)),
                       coolDownBlock=False, penaltyAP=1, useType=4, **{'__usedItem': item})
        sent, charged = [], []
        def run(fn, **params):
            return execute(fn().assemble(), dict(this=activator, _global=glob, **params))
        setattr(activator, '__medicineCanUseOrig',
                lambda: activator.gamer.apManager.ap >= item.getAP(4))
        def native_strike(kind, ident):
            activator.useType = 4
            setattr(activator, '__usedItem', activator.gamer.equipment.primaryItem)
            if run(w.fn_medicine_can_use) and not activator.coolDownBlock:
                activator.coolDownBlock = True
                sent.append((kind, ident))
        def native_release():
            value = getattr(activator, '__usedItem').getAP(activator.useType) * activator.penaltyAP
            activator.gamer.apManager.ap -= value
            activator.penaltyAP = 1
            charged.append(value)
        setattr(activator, '__camelStrikeOrig', native_strike)
        setattr(activator, '__camelReleaseAPOrig', native_release)
        setattr(activator, '__actionAckOrig', lambda obj: None)
        return NS(activator=activator, target=target, sent=sent, charged=charged, run=run)

    def test_free_accepted_swing_does_not_create_ap_debt_or_free_the_next_ordinary_swing(self):
        f = self.strike_fixture()
        f.run(w.fn_camel_strike, targetType=1, target=77)
        self.assertEqual(f.sent, [(1, 77)])
        f.run(w.fn_action_use_ack, obj=NS(param=dict(res=0)))
        self.assertTrue(getattr(f.activator, '__camelAPFree'))
        f.run(w.fn_camel_release_ap)
        self.assertEqual((f.activator.gamer.apManager.ap, f.charged), (0, []))
        self.assertFalse(getattr(f.activator, '__camelAPFree'))
        self.assertIsNone(getattr(f.activator, '__camelAPItem'))
        f.target.freeMeleeTarget = False
        f.activator.gamer.apManager.ap = 12
        f.run(w.fn_camel_strike, targetType=1, target=77)
        f.run(w.fn_camel_release_ap)
        self.assertEqual((f.activator.gamer.apManager.ap, f.charged), (0, [12]))

    def test_artwork_pvp_bare_fist_and_hex_are_not_free_target_permissions(self):
        for options, kind in ((dict(free=False), 1), (dict(mob=False), 1),
                              (dict(root=-1), 1), (dict(root=0), 1), ({}, 0)):
            with self.subTest(options=options, kind=kind):
                f = self.strike_fixture(**options)
                f.run(w.fn_camel_strike, targetType=kind, target=77)
                self.assertEqual(f.sent, [])
                self.assertFalse(getattr(f.activator, '__camelStrikeFree'))

    def test_native_mob_info_refreshes_explicit_permission_and_clears_stale_flag(self):
        calls = []
        mob = NS(isMob=True, freeMeleeTarget=True)
        setattr(mob, '__camelMobInfoOrig', lambda obj: calls.append(obj.param.copy()))
        for params, wanted in ((dict(res=4088), False),
                               (dict(res=1444, free_melee=1), True),
                               (dict(res=4088, free_melee=0), False)):
            with self.subTest(params=params):
                execute(w.fn_camel_mob_info().assemble(), dict(this=mob, obj=NS(param=params)))
                self.assertIs(mob.freeMeleeTarget, wanted)
        self.assertEqual(len(calls), 3)


if __name__=='__main__':
    run_cases(CamelMovementClient)
