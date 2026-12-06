"""Dead-login protocol reads without Flash, sockets, timers or a database."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Function
import combat
from dead_loading_client import patches
from testkit import run_cases
import widescreen as w


class DeadLoadingClient(unittest.TestCase):
    def setUp(self):
        self.flags = {}
        self.manager = dict(__deadLoadingFilterOrig=self.native_filter)
        self.feature = patches(w.Asm, w.UNDEF)
        _path, _method, _keep, args, body = self.feature['wraps'][0]
        self.patched_filter = Function(args, body.assemble(), {})

    def native_filter(self):
        self.flags.clear()
        self.flags['resurrect'] = True
        self.manager['deadFilter'] = dict(setFlag=self.flags.__setitem__)

    def install(self):
        self.patched_filter.invoke(self.manager, [])

    def test_native_dead_filter_blocks_initial_load_but_patch_allows_all_reads(self):
        initial = ('getInfo', 'rp_get_info', 'ss_get', 'q_list', 'ss_get_si',
                   'ss_get_di', 'e_get_si', 'e_get_di', 'gg_info')
        self.native_filter()
        self.assertFalse(any(self.flags.get(cmd, False) for cmd in initial))
        self.install()
        self.assertTrue(all(self.flags.get(cmd, False) for cmd in initial))
        self.assertTrue(self.flags['resurrect'])

    def test_no_dead_state_actions_are_enabled_and_server_already_accepts_every_read(self):
        self.install()
        self.assertLessEqual(set(self.flags), combat.DEAD_PASSES)
        for action in ('ss_move', 'ss_use', 'ss_upd', 'ss_create', 'ss_heap_c',
                       'moveTo', 'chWorld', 'p_op', 'q_st', 'q_co', 'q_ca',
                       'sndml', 'uldml', 'ah_create', 'ah_op', 'c_ga', 'on_conv'):
            with self.subTest(action=action):
                self.assertFalse(self.flags.get(action, False))

    def test_one_time_native_load_attempts_reach_server_before_resurrection(self):
        self.install()
        sent, fifo = [], []
        first = dict(equipment=False, attributes=False)
        # Native Master.lenter calls Resurrector before requestInfo. These
        # first-load guards are then consumed even if Send returns false.
        def request_info():
            if self.flags.get('getInfo', False):
                sent.append('getInfo')
            for kind, cmd in (('equipment', 'ss_get'), ('attributes', 'rp_get_info')):
                if not first[kind]:
                    first[kind] = True
                    if self.flags.get(cmd, False):
                        sent.append(cmd)
                        if kind == 'equipment':
                            fifo.append(('ss_ack', 11, 0))
        request_info()
        self.assertEqual(sent, ['getInfo', 'ss_get', 'rp_get_info'])
        self.assertEqual(fifo, [('ss_ack', 11, 0)])
        request_info()
        self.assertEqual(sent, ['getInfo', 'ss_get', 'rp_get_info', 'getInfo'])
        self.assertEqual(fifo, [('ss_ack', 11, 0)])

    def test_filter_rebuild_is_idempotent_and_does_not_change_other_states(self):
        other = {name: object() for name in ('locFilter', 'gmapFilter', 'cwFilter', 'enterFilter')}
        self.manager.update(other)
        self.install()
        expected = dict(self.flags)
        self.install()
        self.assertEqual(self.flags, expected)
        for name, value in other.items():
            self.assertIs(self.manager[name], value)

    def test_build_installs_only_dead_filter_creation_and_contains_the_fix(self):
        self.assertEqual([(path, method, keep) for path, method, keep, *_ in self.feature['wraps']],
                         [(('server', 'filters', 'FilterManager'), 'createDSFilter',
                           '__deadLoadingFilterOrig')])
        self.assertIn(b'__deadLoadingFilterOrig', w.injected())


if __name__ == '__main__':
    run_cases(DeadLoadingClient)
