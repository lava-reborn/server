"""Execute the standalone SWF's clan repair across repeated disconnects."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Function
from testkit import run_cases
import widescreen as w


class ClanReconnect(unittest.TestCase):
    def test_repeated_reconnects_keep_one_live_inspector_in_either_close_order(self):
        for master_first in (False, True):
            with self.subTest(master_first=master_first):
                inspectors, listeners, scene = [], [], {}
                cls = {}
                master = {}
                env = dict(lol=dict(core=dict(clans=dict(ClanInspector=cls),
                                             Master=dict(getInstance=lambda: master))))
                repair = Function((), w.fn_clan_disconnect().assemble(), env)

                def init():
                    if not cls.get('sInstance'):
                        current = dict(infoReceived=False, inClan=False, clanArray={})
                        def kill():
                            listeners.remove(current)
                        current['rebornKill'] = kill
                        cls['sInstance'] = current
                        inspectors.append(current)
                        listeners.append(current)
                    scene['inspector'] = cls['sInstance']

                master['initClanInspector'] = init
                init()
                for _ in range(100):
                    old = cls['sInstance']
                    old.update(infoReceived=True, inClan=True, clanArray={123: 'old clan'})
                    if master_first:
                        init()  # Master.start can still see the dying singleton.
                    repair.invoke(old, ())
                    if not master_first:
                        init()
                    self.assertIsNot(cls['sInstance'], old)
                    self.assertEqual(listeners, [cls['sInstance']])
                    self.assertIs(scene['inspector'], cls['sInstance'])
                    self.assertFalse(cls['sInstance']['infoReceived'])
                    self.assertFalse(cls['sInstance']['inClan'])
                    self.assertEqual(cls['sInstance']['clanArray'], {})
                self.assertEqual(len(inspectors), 101)

    def test_main_and_optional_wrapper_share_the_installation_guard(self):
        from make_wrapper import SAVED_KILL
        self.assertEqual(SAVED_KILL, 'rebornKill')
        injected = w.injected(training=False)
        self.assertIn(b'ClanInspector', injected)
        self.assertIn(b'rebornKill', injected)
        self.assertIn(w.fn_clan_disconnect().assemble(), injected)


if __name__ == '__main__':
    run_cases(ClanReconnect)
