"""All bags expire after fifteen minutes without an actual nearby open."""
import logging
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

logging.disable(logging.CRITICAL)
import combat
import inventory
from test_ground_transfer_atomic import GroundTransfers as Fixture
from testkit import run_cases


class CaravanGroundLifetime(unittest.TestCase):
    caravan_room = True
    setUp = Fixture.setUp
    make_room_combat = Fixture.make_room_combat
    give = Fixture.give
    ground = Fixture.ground

    def prepare(self):
        if self.caravan_room:
            self.room.caravans = NS()
        self.room.loc.title = 'Caravan field' if self.caravan_room else 'Ordinary location'
        self.now = 2000000.
        self.enterContext(patch.object(combat.time, 'time', side_effect=lambda:self.now))
        return self.ground()

    def open(self, cell=0):
        self.frames.clear()
        combat.Fighter.open_loot(self.fighter, {'target':cell})
        return [p['res'] for c,p in self.frames if c == 'cmdAck']

    def test_unopened_bag_expires_at_original_deadline(self):
        row = self.prepare()
        self.now += 899.999
        self.rc.expire_bag(0)
        self.assertIn(0, self.rc.loot)
        self.now += .001
        self.rc.expire_bag(0)
        self.assertNotIn(0, self.rc.loot)
        self.assertIsNone(self.store.item(row['uniq']))

    def test_open_refreshes_durable_deadline_and_idle_open_window_is_not_immortal(self):
        row = self.prepare()
        self.now += 800
        self.assertEqual(self.open(), [0])
        deadline = self.now + 900
        self.assertEqual(self.rc.loot[0].until[row['uniq']], deadline)
        self.assertEqual(self.store.on_ground(0)[0]['expires_at'], deadline)
        self.now += 899.999
        self.rc.expire_bag(0)
        self.assertIn(0, self.rc.loot)
        self.now += .001
        self.rc.expire_bag(0)
        self.assertNotIn(0, self.rc.loot)

    def test_each_new_open_refreshes_and_recovered_bag_keeps_remaining_time(self):
        row = self.prepare()
        for _ in range(3):
            self.now += 800
            self.assertEqual(self.open(), [0])
        deadline = self.now + 900
        recovered = self.make_room_combat(self.room)
        recovered.recover_ground(0)
        self.assertEqual(recovered.loot[0].until[row['uniq']], deadline)
        self.now = deadline - .001
        recovered.expire_bag(0)
        self.assertIn(0, recovered.loot)
        self.now = deadline
        recovered.expire_bag(0)
        self.assertNotIn(0, recovered.loot)

    def test_open_cancels_previous_expiry_callback_before_rearming(self):
        self.prepare()
        previous = Mock()
        self.rc.loot[0].expiry = previous
        self.now += 800
        self.assertEqual(self.open(), [0])
        previous.cancel.assert_called_once_with()

    def test_open_cannot_revive_expired_bag(self):
        row = self.prepare()
        self.now += 900
        self.open()
        self.assertNotIn(0, self.rc.loot)
        self.assertIsNone(self.store.item(row['uniq']))

    def test_open_refreshes_remaining_contents_without_reviving_expired_item(self):
        expired = self.prepare()
        self.now += 800
        fresh = self.ground()
        self.now += 100
        self.assertEqual(self.open(), [0])
        self.assertIsNone(self.store.item(expired['uniq']))
        self.assertEqual(self.rc.loot[0].uniqs, [fresh['uniq']])
        self.assertEqual(self.rc.loot[0].until[fresh['uniq']], self.now + 900)

    def test_far_open_does_not_extend_but_successful_nearby_open_does(self):
        row = self.prepare()
        deadline = self.rc.loot[0].until[row['uniq']]
        self.now += 800
        self.fighter.cell = 399
        self.assertEqual(self.open(), [combat.RES_TOO_FAR])
        self.assertEqual(self.rc.loot[0].until[row['uniq']], deadline)
        self.fighter.cell = 0
        self.assertEqual(self.open(), [0])
        self.assertEqual(self.rc.loot[0].until[row['uniq']], self.now + 900)

    def test_failed_open_refresh_keeps_deadline_and_item_and_refuses_once(self):
        row = self.prepare()
        before = self.store.on_ground(0)
        self.now += 800
        original = self.store.extend_ground
        def fail(*args):
            # Failure inside the actual outer transaction must not publish
            # a refreshed cache or silently renew a failed open.
            import storage
            with storage.atomic(self.store.db):
                original(*args)
                raise RuntimeError('ground refresh fault')
        with patch.object(self.store, 'extend_ground', side_effect=fail):
            self.assertEqual(self.open(), [inventory.RES_REFUSED])
        self.assertEqual(self.store.on_ground(0), before)
        self.assertEqual(self.rc.loot[0].until[row['uniq']], before[0]['expires_at'])


class OrdinaryGroundLifetime(CaravanGroundLifetime):
    caravan_room = False


if __name__ == '__main__':
    run_cases(CaravanGroundLifetime, OrdinaryGroundLifetime)
