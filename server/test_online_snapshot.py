"""Presence stays authoritative across quiet ticks, membership changes and rollback."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('LAVA_DB',':memory:')
import accounts
import storage
from testkit import run_cases


class OnlineSnapshot(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        self.rows = [dict(char_id=i,nick='Player%d'%i,login='user%d'%i,loc=128,
                          title='Абу-Хамед',gx=6183,gy=1976,since=1) for i in (1,2)]

    def test_quiet_tick_preserves_seen_at_and_heartbeat_without_reinsertion(self):
        with patch.object(accounts.time,'time',return_value=10):
            self.store.set_online(self.rows)
        with patch.object(self.store.db,'execute',wraps=self.store.db.execute) as execute, \
                patch.object(self.store.db,'executemany',wraps=self.store.db.executemany) as insert, \
                patch.object(accounts.time,'time',return_value=11):
            self.store.set_online(list(reversed(self.rows)))
        statements = [call.args[0] for call in execute.call_args_list]
        insert.assert_not_called()
        actual, at = self.store.online()
        self.assertEqual(at,11)
        self.assertEqual([r['seen_at'] for r in actual],[11,11])
        self.assertEqual([r['since'] for r in actual],[1,1])
        self.assertFalse(any('DELETE FROM online' in s or 'INSERT INTO online' in s for s in statements))

    def test_membership_location_and_identity_changes_replace_the_snapshot(self):
        self.store.set_online(self.rows)
        changed = dict(self.rows[0],nick='Renamed',loc=126,title='Вокзал',gx=1)
        self.store.set_online([changed])
        rows, _ = self.store.online()
        self.assertEqual(len(rows),1)
        for key,value in changed.items():
            self.assertEqual(rows[0][key],value)
        self.store.set_online([])
        self.assertEqual(self.store.online()[0],[])

    def test_first_publication_clears_a_previous_servers_presence(self):
        self.store.set_online(self.rows)
        del self.store._online_snapshot
        self.store.set_online([self.rows[1]])
        self.assertEqual([r['char_id'] for r in self.store.online()[0]],[2])

    def test_failed_or_rolled_back_publication_cannot_prime_the_cache(self):
        self.store.set_online(self.rows)
        with self.assertRaises(RuntimeError):
            with storage.atomic(self.store.db):
                self.store.set_online([self.rows[0]])
                raise RuntimeError('synthetic rollback')
        self.store.set_online([self.rows[0]])
        self.assertEqual([r['char_id'] for r in self.store.online()[0]],[1])
        with patch.object(self.store.db,'executemany',side_effect=RuntimeError('synthetic write failure')):
            with self.assertRaises(RuntimeError):
                self.store.set_online(self.rows)
        self.store.set_online(self.rows)
        self.assertEqual([r['char_id'] for r in self.store.online()[0]],[1,2])

    def test_unknown_commit_then_reverted_input_rebuilds_the_complete_presence(self):
        self.store.set_online(self.rows)
        original = self.store.db.execute
        def uncertain(sql,args=()):
            result = original(sql,args)
            if 'INSERT INTO heartbeat' in sql:
                self.store.db.raw.commit()
                raise storage.CommitError('synthetic lost COMMIT acknowledgement')
            return result
        with patch.object(self.store.db,'execute',side_effect=uncertain):
            with self.assertRaises(storage.CommitError):
                self.store.set_online([self.rows[0]])
        self.store.set_online(self.rows)
        self.assertEqual([r['char_id'] for r in self.store.online()[0]],[1,2])


if __name__ == '__main__':
    run_cases(OnlineSnapshot)
