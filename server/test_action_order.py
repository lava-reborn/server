"""Action replacement invariants with real callbacks and isolated inventories.

PROTOCOL.md's action sequence and ItemActivator/Location.as define ordering.
Replaying a saved callback catches effects after cancellation or replacement;
this does not exercise Flash rendering or operating-system focus.
"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace as NS
os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
sys.path.insert(0, os.path.dirname(__file__))
import combat  # noqa: E402
import inventory  # noqa: E402
import items  # noqa: E402
import progression  # noqa: E402
from testkit import run_cases, healing_fixture, attack_fixture  # noqa: E402

class ActionOrder(unittest.IsolatedAsyncioTestCase):

    def fixture(self, type_id=6055):
        f, ch, room, used = healing_fixture(type_id)
        events = []
        f.sess.send = lambda cmd, **p: events.append((cmd, p))
        f.c_ap = lambda: events.append(('c_ap', dict(ap=f.ap)))
        f.aim = f.strike = None
        f.sess.walk = None
        return (f, ch, room, used, events)

    def start(self, f):
        combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
        self.assertIsNotNone(f.healing)
        return (f.healing._callback, f.healing._args)

    def invoke(self, saved):
        saved[0](*saved[1])

    def attack_fixture(self, type_id=25566):
        return attack_fixture(type_id)

    async def test_valid_attack_replaces_heal(self):
        for type_id, kind in ((25566, 'aim'), (6241, 'strike')):
            f, ch, room, used, events, row = self.attack_fixture(type_id)
            old = self.start(f)
            combat.Fighter.use_fire(f, dict(obj='weapon', target='000000001'))
            self.assertIsNone(f.healing)
            self.assertIsNotNone(getattr(f, kind))
            self.invoke(old)
            self.assertEqual(used, [])
            self.assertEqual((row['ammo_count'], row['brk'], f.ap), (10, 100, 100))
            combat.Fighter.cancel_pending(f)

    async def test_target_change_preserves_the_already_accepted_attack(self):
        f, ch, room, used, events, row = self.attack_fixture()
        combat.Fighter.use_fire(f, dict(obj='weapon', target='000000001'))
        old = (f.aim._callback, f.aim._args)
        combat.Fighter.use_fire(f, dict(obj='weapon', target='000000002'))
        new = (f.aim._callback, f.aim._args)
        self.invoke(old)
        self.invoke(new)
        self.invoke(new)
        hits = [e for e in events if e[0] == 'resolved_fire']
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][1][2], 1)

    async def test_rejected_attack_keeps_heal(self):
        f, ch, room, used, events, row = self.attack_fixture()
        old = self.start(f)
        row['ammo_count'] = 0
        combat.Fighter.use_fire(f, dict(obj='weapon', target='000000001'))
        self.assertIsNotNone(f.healing)
        self.invoke(old)
        self.assertEqual(used, [1])

    async def test_melee_spam_preserves_original_swing(self):
        f, ch, room, used, events, row = self.attack_fixture(6241)
        combat.Fighter.use_fire(f, dict(obj='weapon', target='000000001'))
        timer = f.strike
        revision = f.action_revision
        saved = (timer._callback, timer._args)
        for i in range(20):
            # Even a different target or bare fist must not replace this swing.
            combat.Fighter.use_fire(f, dict(obj='weapon' if i % 2 else '0', target='000000002'))
            self.assertIs(f.strike, timer)
            self.assertEqual(f.action_revision, revision)
            self.assertFalse(timer.cancelled())
        self.assertNotIn('actionCancel', [e[0] for e in events if isinstance(e, tuple)])
        self.assertEqual((row['brk'], f.ap), (100, 100))
        self.invoke(saved)
        self.invoke(saved)
        hits = [e for e in events if isinstance(e, tuple) and e[0] == 'resolved_strike']
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][1][1], 1)
        # Subsequent presses start the next swing after the previous one landed.
        combat.Fighter.use_fire(f, dict(obj='weapon', target='000000002'))
        self.assertIsNotNone(f.strike)
        self.assertIsNot(f.strike, timer)
        self.invoke((f.strike._callback, f.strike._args))
        hits = [e for e in events if isinstance(e, tuple) and e[0] == 'resolved_strike']
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[1][1][1], 2)
        timer.cancel()

    async def test_move_cancels_heal_and_stale_callback(self):
        f, ch, room, used, events = self.fixture()
        saved = self.start(f)
        combat.Fighter.moved(f, [0, 1])
        self.invoke(saved)
        self.assertEqual((ch.hp, used, f.ap), (30, [], 100))
        self.assertIsNone(f.healing)
        self.assertEqual(sum((e[0] == 'actionCancel' for e in events)), 1)

    async def test_repeated_heal_preserves_first_timer_and_applies_once(self):
        f, ch, room, used, events = self.fixture()
        room.ws = True
        old = self.start(f)
        timer, revision = f.healing, f.action_revision
        deadline = timer.when()
        cost = items.params_of(6055)['heal_cost']
        for _ in range(1000):
            new = self.start(f)
            self.assertIs(f.healing, timer)
            self.assertEqual((timer.when(), f.action_revision), (deadline, revision))
        self.assertEqual((ch.hp, used, f.ap), (30, [], 100))
        self.assertEqual(sum(e[0] == 'actionStart' for e in events if isinstance(e, tuple)), 1)
        self.assertFalse(any(e[0] == 'actionCancel' for e in events if isinstance(e, tuple)))
        self.invoke(old)
        self.invoke(new)
        self.invoke(new)
        timer.cancel()
        self.assertEqual(used, [1])
        self.assertEqual(f.ap, 100-cost)
        self.assertGreater(ch.hp, 30)

    async def test_repeated_heal_ack_corrects_native_client_ap_without_another_dose(self):
        # ItemActivator.useAck/releaseAPCost: each successful non-FIRE ACK
        # predicts a debit. Run that contract through the emitted ACK wrapper.
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'tools'))
        import widescreen
        from avm_codegen import Compiler
        from avm_test import Function, execute
        functions = Compiler(widescreen.Asm, widescreen.UNDEF).functions("""
def native_ack(obj):
    result=obj.param.res
    if result == 0:
        if this.useType != 16:
            this.breakAction()
            this.releaseAPCost()
    else:
        this.breakAction()
    this.gamer.dispatchAck(result)
def native_release():
    cost=this.__usedItem.getAP(this.useType)
    this.gamer.apManager.ap=this.gamer.apManager.ap-cost*this.penaltyAP
    this.penaltyAP=1
""")
        f, ch, room, used, events = self.fixture()
        room.ws = True
        f.ack = lambda res: f.sess.send('cmdAck', res=res)
        cost = items.params_of(6055)['heal_cost']
        activator = NS(useType=1, penaltyAP=1, coolDownBlock=False,
                       gamer=NS(apManager=NS(ap=f.ap), dispatchAck=lambda _res: None),
                       breakAction=lambda: None)
        setattr(activator, '__usedItem', NS(getAP=lambda _kind: cost))
        release = Function(list(functions[1][1]), functions[1][2].assemble(), {})
        activator.releaseAPCost = lambda: release.invoke(activator, [])
        ack = Function(list(functions[0][1]), functions[0][2].assemble(), {})
        setattr(activator, '__actionAckOrig', lambda obj: ack.invoke(activator, [obj]))
        def receive():
            for command, params in events:
                if command == 'cmdAck':
                    execute(widescreen.fn_action_use_ack().assemble(),
                            dict(this=activator, obj=NS(param=NS(**params))))
                elif command == 'c_ap':
                    activator.gamer.apManager.ap = params['ap']
            events.clear()
        saved = self.start(f)
        timer, revision = f.healing, f.action_revision
        receive()
        self.assertEqual(activator.gamer.apManager.ap, 100-cost)
        try:
            for _ in range(10):
                self.start(f)
                self.assertEqual(events, [('cmdAck', dict(res=0)), ('c_ap', dict(ap=100))])
                receive()
                self.assertEqual(activator.gamer.apManager.ap, f.ap)
                self.assertIs(f.healing, timer)
                self.assertEqual(f.action_revision, revision)
            self.invoke(saved)
            self.invoke(saved)
            receive()
            self.assertEqual((f.ap, activator.gamer.apManager.ap), (100-cost, 100-cost))
            self.assertEqual(used, [1])
        finally:
            timer.cancel()

    async def test_different_medicine_or_patient_does_not_replace_pending_heal(self):
        f, ch, room, used, events = self.fixture()
        saved = self.start(f)
        timer, revision = f.healing, f.action_revision
        original = f.sess.inv.find
        f.sess.inv.find = lambda obj: dict(original(obj), uniq=2, type_id=6043)
        combat.Fighter.use_heal(f, dict(obj='2', target='000000002'), inventory.USE_TARGET)
        self.assertIs(f.healing, timer)
        self.assertEqual(f.action_revision, revision)
        self.invoke(saved)
        timer.cancel()
        self.assertEqual(used, [1])

    async def test_next_heal_is_allowed_after_completion(self):
        f, ch, room, used, events = self.fixture()
        saved = self.start(f)
        first = f.healing
        self.invoke(saved)
        first.cancel()
        self.start(f)
        self.assertIsNot(f.healing, first)
        combat.Fighter.cancel_timers(f)

    async def test_rejected_replacement_keeps_previous(self):
        f, ch, room, used, events = self.fixture()
        saved = self.start(f)
        f.sess.inv.find = lambda _: None
        combat.Fighter.use_heal(f, dict(obj='bad'), inventory.USE_IDLE)
        self.assertIsNotNone(f.healing)
        self.invoke(saved)
        self.assertEqual(used, [1])

    async def test_combat_ap_paid_once_at_completion(self):
        f, ch, room, used, events = self.fixture()
        room.ws = True
        old_ap = f.ap
        cost = items.params_of(6055)['heal_cost']
        saved = self.start(f)
        self.assertEqual(f.ap, old_ap)
        self.invoke(saved)
        self.invoke(saved)
        self.assertEqual(f.ap, old_ap - cost)
        self.assertEqual(used, [1])

    async def test_death_before_heal_preserves_ap(self):
        f, ch, room, used, events = self.fixture()
        room.ws = True
        saved = self.start(f)
        f.dead = True
        ch.hp = 0
        self.invoke(saved)
        self.assertEqual((f.ap, ch.hp, used), (100, 0, []))

    async def test_ap_lost_before_completion_preserves_items(self):
        f, ch, room, used, events = self.fixture()
        room.ws = True
        saved = self.start(f)
        f.ap = 0
        self.invoke(saved)
        self.assertEqual((ch.hp, used, f.ap), (30, [], 0))
        combat.Fighter.fire_now(f, 2, None, 1, NS(num_shots=1), 8)
        combat.Fighter.strike_now(f, None, 1, (10, 20), 1, 8, 2)
        self.assertEqual((ch.hp, used, f.ap), (30, [], 0))

    async def test_pending_attack_replaced_by_healing(self):
        for kind in ('aim', 'strike'):
            f, ch, room, used, events = self.fixture()
            effects = []
            rev = combat.Fighter.begin_action(f)
            combat.Fighter.schedule_action(f, rev, kind, 60, lambda: effects.append('hit'))
            old = getattr(f, kind)
            saved = (old._callback, old._args)
            self.start(f)
            self.invoke(saved)
            self.assertEqual(effects, [])
            self.assertTrue(old.cancelled())
            combat.Fighter.cancel_pending(f)

    async def test_chat_inventory_reads_leave_timer_alone(self):
        f, ch, room, used, events = self.fixture()
        saved = self.start(f)
        # These operations do not call begin_action or cancel_pending.
        f.sess.send('userMsg', entry='hello')
        f.sess.inv.find('1')
        self.invoke(saved)
        self.assertEqual(used, [1])

    async def test_new_action_stops_walk_at_live_cell(self):
        f, ch, room, used, events = self.fixture()
        f.sess.walk = ([1, 2, 3], 0)
        f.sess.live_cell = lambda: 2
        f.sess.cancel_passage = lambda: events.append(('passage', {}))
        room.broadcast = lambda frame, **kw: None
        combat.Fighter.begin_action(f)
        self.assertEqual(f.sess.pos, 2)
        self.assertIn(('actionCancel', dict(pos=2)), events)

    async def test_cancel_timers_prevents_all_old_callbacks(self):
        for kind in ('aim', 'strike', 'healing'):
            f, ch, room, used, events = self.fixture()
            effects = []
            rev = combat.Fighter.begin_action(f)
            combat.Fighter.schedule_action(f, rev, kind, 60, lambda: effects.append(1))
            old = getattr(f, kind)
            saved = (old._callback, old._args)
            combat.Fighter.cancel_timers(f)
            self.invoke(saved)
            self.assertEqual(effects, [])
if __name__ == '__main__':
    run_cases(ActionOrder)
